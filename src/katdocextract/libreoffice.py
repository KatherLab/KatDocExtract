"""Legacy formats via LibreOffice headless, as a separate short-lived process per conversion.

Each conversion gets a throwaway profile with macros disabled and link updates off, runs in its
own process group and is killed as a group on timeout. Hardening follows Docling's
`docling.backend.docx.drawingml.utils` (MIT).
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import signal
import tempfile
from pathlib import Path

from katdocextract.errors import ApiError, unprocessable
from katdocextract.logging import log

_FLAGS = ("--headless", "--norestore", "--nologo", "--nolockcheck", "--nodefault")

_PROFILE = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
 <item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item>
 <item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop></item>
 <item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="BlockUntrustedRefererLinks" oor:op="fuse"><value>true</value></prop></item>
 <item oor:path="/org.openoffice.Office.Writer/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>0</value></prop></item>
 <item oor:path="/org.openoffice.Office.Calc/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>0</value></prop></item>
</oor:items>
"""  # noqa: E501

# detected type -> (input extension, target format)
TARGETS = {
    "doc": ("doc", "docx"),
    "rtf": ("rtf", "docx"),
    "ppt": ("ppt", "pptx"),
    "xls": ("xls", "xlsx"),
    "odg": ("odg", "pdf"),
}


def find_soffice(configured: str = "") -> str | None:
    return configured or shutil.which("soffice") or shutil.which("libreoffice")


class LibreOffice:
    def __init__(self, cmd: str | None, timeout_s: float, concurrency: int) -> None:
        self.cmd = cmd
        self.timeout_s = timeout_s
        self.concurrency = concurrency
        self.busy = 0
        self.waiting = 0
        self.timeouts = 0
        self.failures = 0
        self._slots = asyncio.Semaphore(concurrency)

    @property
    def available(self) -> bool:
        return self.cmd is not None

    async def convert(self, data: bytes, kind: str) -> tuple[bytes, str]:
        """Convert `data` of detected type `kind`. Returns (bytes, new type)."""
        if self.cmd is None:
            raise ApiError(415, "unsupported_type", "Legacy office formats need LibreOffice, which is not installed.")
        source_ext, target = TARGETS[kind]
        self.waiting += 1
        try:
            await self._slots.acquire()
        finally:
            self.waiting -= 1
        self.busy += 1
        # TMPDIR is a tmpfs in the container; the directory is removed in any case.
        workdir = Path(tempfile.mkdtemp(prefix="katdoc_lo_"))
        try:
            (workdir / "profile" / "user").mkdir(parents=True)
            (workdir / "profile" / "user" / "registrymodifications.xcu").write_text(_PROFILE, encoding="utf-8")
            source = workdir / f"input.{source_ext}"
            source.write_bytes(data)
            await self._run(
                [
                    self.cmd,
                    f"-env:UserInstallation={(workdir / 'profile').as_uri()}",
                    *_FLAGS,
                    "--convert-to",
                    target,
                    "--outdir",
                    str(workdir),
                    str(source),
                ]
            )
            output = workdir / f"input.{target}"
            if not output.exists():
                self.failures += 1
                raise unprocessable("The document could not be converted.")
            return await asyncio.to_thread(output.read_bytes), target
        finally:
            self.busy -= 1
            self._slots.release()
            await asyncio.to_thread(shutil.rmtree, workdir, True)

    async def _run(self, args: list[str]) -> None:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True,  # own process group: soffice forks soffice.bin
            env={**os.environ, "HOME": str(Path(args[-1]).parent)},
        )
        try:
            await asyncio.wait_for(proc.wait(), self.timeout_s)
        except TimeoutError:
            self.timeouts += 1
            log.error("libreoffice_killed", extra={"reason": "timeout"})
            raise ApiError(504, "timeout", "Document conversion timed out.") from None
        finally:
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(proc.wait(), 5)
        if proc.returncode != 0:
            self.failures += 1
            raise unprocessable("The document could not be converted.")

    async def self_test(self) -> bool:
        """Convert a tiny RTF once: proves the binary works and warms the disk cache."""
        if self.cmd is None:
            return False
        try:
            await self.convert(rb"{\rtf1\ansi ok}", "rtf")
        except ApiError:
            return False
        return True
