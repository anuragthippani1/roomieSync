"""Local profile photo handling: decode, validate, strip metadata, store safely."""
from __future__ import annotations

import io
import secrets
from pathlib import Path

MAX_UPLOAD_BYTES = 1_500_000  # ~1.5MB raw upload
MAX_EDGE = 1200
ALLOWED_FORMATS = {"JPEG": "jpg", "PNG": "png"}

_PIL_AVAILABLE = None


def pillow_available() -> bool:
    global _PIL_AVAILABLE
    if _PIL_AVAILABLE is None:
        try:
            from PIL import Image  # noqa: F401

            _PIL_AVAILABLE = True
        except ImportError:
            _PIL_AVAILABLE = False
    return _PIL_AVAILABLE


def uploads_dir(instance_path: Path) -> Path:
    path = Path(instance_path) / "uploads"
    path.mkdir(parents=True, exist_ok=True)
    return path


def process_and_store_photo(file_storage, instance_path: Path, user_id: int) -> tuple[str | None, str | None]:
    """
    Validate decoded JPEG/PNG, strip metadata, resize, save under instance/uploads.
    Returns (filename, error). Photo is optional; returns (None, None) if no file.
    """
    if file_storage is None or not getattr(file_storage, "filename", None):
        return None, None
    if not pillow_available():
        return None, "Photo uploads need Pillow locally. Profile saved without a new photo."

    raw = file_storage.read(MAX_UPLOAD_BYTES + 1)
    if not raw:
        return None, None
    if len(raw) > MAX_UPLOAD_BYTES:
        return None, "Photo must be under 1.5MB."

    # Reject obvious SVG / HTML / remote-style payloads by magic bytes.
    head = raw[:256].lstrip().lower()
    if head.startswith(b"<svg") or b"<html" in head or b"<?xml" in head[:64]:
        return None, "Only JPEG or PNG photos are allowed."

    from PIL import Image, ImageOps

    try:
        img = Image.open(io.BytesIO(raw))
        fmt = (img.format or "").upper()
        if fmt not in ALLOWED_FORMATS:
            return None, "Only JPEG or PNG photos are allowed."
        img = ImageOps.exif_transpose(img)
        # Re-encode from pixels only — drops EXIF/IPTC/XMP metadata.
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        elif img.mode == "L":
            img = img.convert("RGB")
        img.thumbnail((MAX_EDGE, MAX_EDGE))
        if fmt == "PNG" and "A" in (img.getbands() or ()):
            background = Image.new("RGB", img.size, (243, 239, 230))
            rgba = img.convert("RGBA")
            background.paste(rgba, mask=rgba.split()[-1])
            img = background
            ext = "jpg"
            save_format = "JPEG"
        elif fmt == "PNG":
            ext = "png"
            save_format = "PNG"
        else:
            ext = "jpg"
            save_format = "JPEG"
            if img.mode != "RGB":
                img = img.convert("RGB")
    except Exception:
        return None, "Could not decode that image. Use a JPEG or PNG file."

    filename = f"u{user_id}_{secrets.token_hex(8)}.{ext}"
    dest = uploads_dir(instance_path) / filename
    try:
        if save_format == "JPEG":
            img.save(dest, format="JPEG", quality=88, optimize=True)
        else:
            img.save(dest, format="PNG", optimize=True)
    except OSError:
        return None, "Could not store the photo on disk."
    return filename, None


def delete_photo_file(instance_path: Path, filename: str) -> None:
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        return
    path = uploads_dir(instance_path) / filename
    if path.is_file():
        try:
            path.unlink()
        except OSError:
            pass


def ensure_seed_illustrations(static_dir: Path) -> list[str]:
    """Create simple local PNG placeholders if missing. Returns seed ids."""
    seeds = ["seed_sage", "seed_clay", "seed_mist", "seed_pine", "seed_sand"]
    out = static_dir / "illustrations"
    out.mkdir(parents=True, exist_ok=True)
    if not pillow_available():
        # Write tiny valid 1x1 PNG fallbacks via raw bytes if needed.
        tiny = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf"
            b"\xc0\x00\x00\x00\x03\x00\x01\x00\x05\xfe\xd4\xef\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        for seed in seeds:
            path = out / f"{seed}.png"
            if not path.exists():
                path.write_bytes(tiny)
        return seeds

    from PIL import Image, ImageDraw

    palettes = {
        "seed_sage": ((47, 107, 79), (231, 239, 228), (196, 107, 58)),
        "seed_clay": ((196, 107, 58), (244, 232, 220), (47, 107, 79)),
        "seed_mist": ((90, 110, 120), (232, 236, 238), (47, 107, 79)),
        "seed_pine": ((31, 74, 56), (220, 232, 224), (180, 140, 90)),
        "seed_sand": ((168, 140, 100), (245, 238, 226), (70, 90, 80)),
    }
    for seed in seeds:
        path = out / f"{seed}.png"
        if path.exists():
            continue
        fg, bg, accent = palettes[seed]
        img = Image.new("RGB", (640, 800), bg)
        draw = ImageDraw.Draw(img)
        draw.ellipse((80, 120, 560, 520), fill=fg)
        draw.rounded_rectangle((140, 560, 500, 720), radius=40, fill=accent)
        draw.ellipse((250, 220, 390, 360), fill=bg)
        img.save(path, format="PNG", optimize=True)
    return seeds
