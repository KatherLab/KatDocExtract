"""Image loading and preparation for the vision model."""

from __future__ import annotations

import base64
import io
import math
import warnings
from dataclasses import dataclass

from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError

from katdocextract.errors import too_large, unprocessable

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except ImportError:  # pragma: no cover - optional
    pass

# Pillow's decompression-bomb guard stays on; its warning level is treated as an error too.
warnings.simplefilter("error", Image.DecompressionBombWarning)

_PHOTO_FORMATS = {"JPEG", "MPO", "HEIF", "HEIC", "AVIF", "WEBP"}
TILE_ASPECT = 2.2  # longer/shorter edge above which an image is cut into tiles
TILE_OVERLAP = 0.10


SHEET_LABELS = "ABCD"
SHEET_ANGLES = (0, 90, 180, 270)  # clockwise rotation shown in field A, B, C, D
_SHEET_TILE = 512


@dataclass
class Frame:
    image: Image.Image  # RGB, upright
    photo: bool
    dpi: int
    scan: bool = False  # a scanner product whose orientation is unknown (no EXIF to rely on)


def _to_rgb(img: Image.Image) -> Image.Image:
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, "white")
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return img.convert("RGB")


def load_frames(data: bytes, max_frames: int) -> list[Frame]:
    """Decode an image file into upright RGB frames (one per TIFF page; first frame of a GIF)."""
    try:
        img = Image.open(io.BytesIO(data))
        fmt = (img.format or "").upper()
        count = getattr(img, "n_frames", 1) if fmt in ("TIFF", "MPO") else 1
        if fmt == "MPO":
            count = 1
        if count > max_frames:
            raise unprocessable(f"The image has more than {max_frames} pages.", "too_many_pages")
        frames = []
        for index in range(count):
            img.seek(index)
            dpi = img.info.get("dpi", (0, 0))[0]
            frames.append(
                Frame(_to_rgb(img), fmt in _PHOTO_FORMATS, round(float(dpi)) if dpi else 0, scan=fmt == "TIFF")
            )
        return frames
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise too_large("The image has too many pixels.") from None
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, EOFError):
        raise unprocessable("The image is damaged or not a supported image format.") from None


def fit(img: Image.Image, max_edge: int) -> Image.Image:
    """Scale down so the longer edge is at most `max_edge`. Never scales up."""
    longest = max(img.size)
    if longest <= max_edge:
        return img
    ratio = max_edge / longest
    return img.resize((max(1, round(img.width * ratio)), max(1, round(img.height * ratio))), Image.Resampling.LANCZOS)


def tiles(img: Image.Image, force: int = 0, max_edge: int = 0) -> list[Image.Image]:
    """Cut very long images (screenshots, endless scans) into overlapping tiles along the long edge.

    `force` requests at least that many tiles regardless of the aspect ratio (retry at higher detail).
    An image that fits into `max_edge` is sent whole: nothing would be gained by cutting a banner.
    """
    w, h = img.size
    long_edge, short_edge = max(w, h), max(1, min(w, h))
    elongated = long_edge / short_edge > TILE_ASPECT and long_edge > max_edge
    count = max(force, math.ceil(long_edge / (short_edge * 1.4)) if elongated else 1)
    if count <= 1:
        return [img]
    vertical = h >= w
    step = long_edge / count
    overlap = step * TILE_OVERLAP
    out = []
    for i in range(count):
        start = max(0, round(i * step - overlap))
        end = min(long_edge, round((i + 1) * step + overlap))
        out.append(img.crop((0, start, w, end) if vertical else (start, 0, end, h)))
    return out


def has_content(img: Image.Image) -> bool:
    """False only for a truly blank page: (almost) no pixel differs clearly from the background.

    Measured at full resolution on purpose: scaling down first would wash out small print, and a page
    wrongly taken for blank would lose its content. When in doubt the answer is True.
    """
    histogram = img.convert("L").histogram()
    background = max(range(256), key=histogram.__getitem__)
    different = sum(count for value, count in enumerate(histogram) if abs(value - background) > 48)
    return different >= 12


def orientation_sheet(img: Image.Image) -> Image.Image:
    """The page in all four rotations on one labelled sheet, for asking a model which one is upright."""
    gap, top = 20, 60
    sheet = Image.new("RGB", (2 * _SHEET_TILE + 3 * gap, 2 * (_SHEET_TILE + top) + gap), "white")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(40)
    small = img.copy()
    small.thumbnail((_SHEET_TILE, _SHEET_TILE), Image.Resampling.BILINEAR)
    for i, angle in enumerate(SHEET_ANGLES):
        tile = small.rotate(-angle, expand=True) if angle else small
        x = gap + (i % 2) * (_SHEET_TILE + gap)
        y = top + (i // 2) * (_SHEET_TILE + top)
        sheet.paste(tile, (x + (_SHEET_TILE - tile.width) // 2, y + (_SHEET_TILE - tile.height) // 2))
        draw.rectangle((x, y, x + _SHEET_TILE - 1, y + _SHEET_TILE - 1), outline="red", width=3)
        draw.text((x + _SHEET_TILE // 2 - 12, y - 52), SHEET_LABELS[i], font=font, fill="red")
    return sheet


def to_data_url(img: Image.Image, photo: bool) -> str:
    """PNG, or JPEG (quality 92) for photos when that is smaller."""
    png = io.BytesIO()
    img.save(png, "PNG", optimize=False, compress_level=3)
    payload, mime = png.getvalue(), "image/png"
    if photo:
        jpeg = io.BytesIO()
        img.save(jpeg, "JPEG", quality=92, subsampling=0)
        if jpeg.tell() < len(payload):
            payload, mime = jpeg.getvalue(), "image/jpeg"
    return f"data:{mime};base64,{base64.b64encode(payload).decode()}"
