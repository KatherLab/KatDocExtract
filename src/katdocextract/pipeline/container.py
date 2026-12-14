"""Documents that contain documents: e-mails with attachments and (optionally) ZIP archives.

Every part is identified by its magic bytes and sent through the normal pipeline, down to a
configured depth. A part that cannot be processed is marked in place; it never fails the whole
document and is never dropped silently.
"""

from __future__ import annotations

import asyncio
import email
import email.policy
import io
import re
import zipfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from email.message import MIMEPart
from typing import Any, cast

from PIL import Image

from katdocextract.detect import Detected, DocType, detect
from katdocextract.errors import ApiError, too_large, unprocessable
from katdocextract.logging import log
from katdocextract.pipeline.base import Method, PageResult
from katdocextract.pipeline.office import may_hold_text
from katdocextract.pipeline.text import decode
from katdocextract.services import Services

PART_FAILED = "[Anhang konnte nicht verarbeitet werden]"
PART_UNSUPPORTED = "[Anhang nicht unterstützt]"
PART_TOO_DEEP = "[Anhang nicht verarbeitet: Verschachtelung zu tief]"
PART_ENCRYPTED = "[Anhang nicht verarbeitet: verschlüsselt]"
PARTS_OMITTED = "> **Hinweis:** {} weitere Anhänge wurden nicht verarbeitet (Limit {})."

_TAG = re.compile(r"<(script|style)\b.*?</\1>|<[^>]+>", re.DOTALL | re.IGNORECASE)
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")

# (data, detected type, nesting depth) -> pages
Nested = Callable[[bytes, Detected, int], Awaitable[list[PageResult]]]
# HTML bytes -> markdown
HtmlToMarkdown = Callable[[bytes], Awaitable[str]]


@dataclass
class Part:
    name: str
    data: bytes
    mime: str = ""
    inline: bool = False
    problem: str = ""  # set when the part could not even be read (e.g. encrypted ZIP entry)


@dataclass
class Mail:
    headers: list[tuple[str, str]]
    text: str = ""
    html: bytes = b""
    parts: list[Part] = field(default_factory=list)


def _alnum(text: str) -> int:
    return sum(1 for c in text if c.isalnum())


def _one_line(value: object) -> str:
    return _CONTROL.sub(" ", str(value or "")).strip()


def _leaves(message: MIMEPart) -> list[MIMEPart]:
    """All leaf parts in order. An attached message counts as one leaf, not as its own parts."""
    if message.get_content_type() == "message/rfc822" or not message.is_multipart():
        return [message]
    return [leaf for sub in message.iter_parts() for leaf in _leaves(sub)]


def parse_eml(data: bytes) -> Mail:
    message = cast(MIMEPart, email.message_from_bytes(data, policy=email.policy.default))
    labels = (("From", "Von"), ("To", "An"), ("Cc", "Cc"), ("Date", "Datum"), ("Subject", "Betreff"))
    mail = Mail(headers=[(label, _one_line(message[name])) for name, label in labels if message[name]])
    count = 0
    for leaf in _leaves(message):
        kind = leaf.get_content_type()
        filename = leaf.get_filename()
        attachment = leaf.get_content_disposition() == "attachment" or bool(filename)
        if kind == "message/rfc822":
            count += 1
            inner = leaf.get_payload(0) if leaf.is_multipart() else None
            payload = inner.as_bytes() if inner is not None else b""  # type: ignore[union-attr]
            mail.parts.append(Part(_one_line(filename) or f"Weitergeleitete Nachricht {count}.eml", payload, kind))
            continue
        if kind in ("text/plain", "text/html") and not attachment:
            # Body alternatives. The first of each kind wins; which one is used is decided below.
            try:
                if kind == "text/plain" and not mail.text:
                    mail.text = str(leaf.get_content())
                elif kind == "text/html" and not mail.html:
                    mail.html = str(leaf.get_content()).encode("utf-8")
            except (LookupError, UnicodeError, ValueError):
                raw = leaf.get_payload(decode=True)
                if isinstance(raw, bytes) and kind == "text/plain" and not mail.text:
                    mail.text = raw.decode("utf-8", errors="replace")
            continue
        raw = leaf.get_payload(decode=True)
        if not isinstance(raw, bytes):
            continue
        count += 1
        inline = leaf.get_content_disposition() == "inline" or (bool(leaf["Content-ID"]) and not filename)
        mail.parts.append(Part(_one_line(filename) or f"Anhang {count}", raw, kind, inline))
    return mail


def parse_msg(data: bytes) -> Mail:
    from oxmsg import Message

    message = Message.load(data)
    recipients = ", ".join(
        f"{r.name} <{r.email_address}>" if r.name and r.name != r.email_address else r.email_address
        for r in message.recipients
    )
    sent = message.sent_date
    headers = [
        ("Von", _one_line(message.sender)),
        ("An", _one_line(recipients)),
        ("Datum", sent.isoformat(sep=" ", timespec="seconds") if sent else ""),
        ("Betreff", _one_line(message.subject)),
    ]
    mail = Mail(headers=[(k, v) for k, v in headers if v], text=message.body or "")
    html = message.html_body
    if html:
        mail.html = html.encode("utf-8") if isinstance(html, str) else bytes(html)
    for number, attachment in enumerate(message.attachments, start=1):
        name = _one_line(attachment.file_name) or f"Anhang {number}"
        if not attachment.attached_by_value:
            # Embedded messages and OLE objects are stored differently; the library cannot read them.
            mail.parts.append(Part(name, b"", problem="unsupported"))
            continue
        mail.parts.append(Part(name, attachment.file_bytes or b"", attachment.mime_type or ""))
    return mail


def read_zip(data: bytes, max_entries: int, max_total_bytes: int, max_ratio: int) -> list[Part]:
    """List the files of an archive, refusing anything that looks like a decompression bomb."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        infos = [i for i in archive.infolist() if not i.is_dir()]
    except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError):
        raise unprocessable("The ZIP archive is damaged.") from None
    infos = [i for i in infos if not i.filename.startswith("__MACOSX/") and not i.filename.endswith(".DS_Store")]
    total = sum(i.file_size for i in infos)
    if len(infos) > max_entries:
        raise too_large(f"The ZIP archive has more than {max_entries} files.")
    if total > max_total_bytes or total > max_ratio * max(1, len(data)):
        raise too_large("The ZIP archive is too large when unpacked.")
    parts = []
    remaining = max_total_bytes
    for info in infos:
        name = _one_line(info.filename)
        if info.flag_bits & 0x1:
            parts.append(Part(name, b"", problem="encrypted"))
            continue
        try:
            with archive.open(info) as handle:
                # The declared size is not trusted: reading stops at the remaining allowance.
                content = handle.read(remaining + 1)
        except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError, RuntimeError):
            parts.append(Part(name, b"", problem="damaged"))
            continue
        if len(content) > remaining:
            raise too_large("The ZIP archive is too large when unpacked.")
        remaining -= len(content)
        parts.append(Part(name, content))
    return parts


def _too_small(part: Part, min_px: int) -> bool:
    """Inline pictures below the size that can hold text: signature logos, icons, tracking pixels."""
    if not (part.inline and part.mime.startswith("image/")):
        return False
    try:
        with Image.open(io.BytesIO(part.data)) as image:
            return not may_hold_text(image.size, min_px)
    except Exception:
        return False


async def render_parts(
    parts: list[Part], heading: str, depth: int, services: Services, nested: Nested
) -> tuple[list[str], list[str], set[Method]]:
    """Process every part and return (sections, warnings, methods used)."""
    s = services.settings
    parts = [p for p in parts if not _too_small(p, s.embedded_image_min_px)]
    omitted = max(0, len(parts) - s.max_attachments)
    parts = parts[: s.max_attachments]

    async def one(part: Part) -> tuple[str, list[str], set[Method]]:
        if part.problem:
            marker = PART_ENCRYPTED if part.problem == "encrypted" else PART_UNSUPPORTED
            reason = "attachment_unsupported" if part.problem == "unsupported" else f"attachment_failed:{part.problem}"
            return marker, [reason], set()
        if depth + 1 > s.attachment_max_depth:
            return PART_TOO_DEEP, ["attachment_depth_exceeded"], set()
        detected = detect(part.data, part.name, part.mime)
        if detected.type is DocType.EMPTY:
            return "", [], set()
        try:
            pages = await nested(part.data, detected, depth + 1)
        except ApiError as exc:
            if exc.status == 429:
                raise
            if exc.status == 415:
                return PART_UNSUPPORTED, ["attachment_unsupported"], set()
            return PART_FAILED, [f"attachment_failed:{exc.reason}"], set()
        text = "\n\n".join(page.markdown for page in pages if page.markdown)
        return text, [w for page in pages for w in page.warnings], {page.method for page in pages}

    results = await asyncio.gather(*(one(part) for part in parts))
    sections: list[str] = []
    warnings: list[str] = []
    methods: set[Method] = set()
    for part, (text, part_warnings, part_methods) in zip(parts, results, strict=True):
        sections.append(f"## {heading}: {part.name}" + (f"\n\n{text}" if text else ""))
        warnings.extend(w for w in part_warnings if w not in warnings)
        methods |= part_methods
    if omitted:
        sections.append(PARTS_OMITTED.format(omitted, s.max_attachments))
        warnings.append("attachments_omitted")
    log.info("container_parts", extra={"parts": len(parts), "omitted": omitted, "depth": depth})
    return sections, warnings, methods


def _method(methods: set[Method], own: Method) -> Method:
    methods = (methods | {own}) - {"none"}
    if methods & {"vlm", "mixed"}:
        return "mixed" if len(methods) > 1 else next(iter(methods))
    if "docling" in methods:
        return "docling"
    return "passthrough" if "passthrough" in methods else own


async def extract_mail(
    data: bytes, kind: DocType, depth: int, services: Services, nested: Nested, to_markdown: HtmlToMarkdown
) -> list[PageResult]:
    try:
        mail = await asyncio.to_thread(parse_msg if kind is DocType.MSG else parse_eml, data)
    except ApiError:
        raise
    except Exception:
        raise unprocessable("The e-mail is damaged or could not be parsed.") from None

    methods: set[Method] = set()
    body = mail.text.replace("\r\n", "\n").strip()
    # Some senders put only a stub into the plain-text alternative; then the HTML body is the message.
    if mail.html and _alnum(body) < 0.5 * _alnum(_TAG.sub(" ", decode(mail.html, "utf-8"))):
        body = await to_markdown(mail.html)
        methods.add("docling")
    header = "\n".join(f"**{label}:** {value}" for label, value in mail.headers)
    sections, warnings, part_methods = await render_parts(mail.parts, "Anhang", depth, services, nested)
    markdown = "\n\n".join(part for part in (header, body, *sections) if part)
    return [
        PageResult(index=0, markdown=markdown, method=_method(methods | part_methods, "passthrough"), warnings=warnings)
    ]


async def extract_zip(data: bytes, depth: int, services: Services, nested: Nested) -> list[PageResult]:
    s = services.settings
    parts = await asyncio.to_thread(
        read_zip, data, s.zip_max_entries, s.zip_max_total_mb * 1024 * 1024, s.zip_max_ratio
    )
    sections, warnings, methods = await render_parts(parts, "Datei", depth, services, nested)
    return [PageResult(index=0, markdown="\n\n".join(sections), method=_method(methods, "none"), warnings=warnings)]


__all__: list[Any] = ["Part", "extract_mail", "extract_zip", "parse_eml", "parse_msg", "read_zip", "render_parts"]
