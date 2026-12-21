"""Procesamiento y almacenamiento de fotos de deseos.

Cada foto se valida, se rota segun EXIF, se achica a MAX_SIDE px como maximo,
se re-codifica a WEBP (lo que descarta EXIF/GPS) y se guarda con nombre aleatorio.
"""
import io
import os
import re
import secrets
from pathlib import Path

from fastapi import HTTPException, UploadFile, status
from PIL import Image, ImageOps, UnidentifiedImageError

UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", "/data/uploads"))
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_MB", "8")) * 1024 * 1024
MAX_SIDE = 1200
AVATAR_SIDE = 256
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP", "GIF"}
FILENAME_RE = re.compile(r"^[A-Za-z0-9_-]{22}\.webp$")

# Evita "bombas" de descompresion (imagenes chicas en bytes pero gigantes en pixeles)
Image.MAX_IMAGE_PIXELS = 40_000_000


def ensure_upload_dir() -> None:
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


def image_url(filename: str | None) -> str | None:
    return f"/api/uploads/{filename}" if filename else None


def path_for(filename: str) -> Path:
    if not FILENAME_RE.match(filename):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Imagen no encontrada")
    return UPLOAD_DIR / filename


async def read_limited(upload: UploadFile) -> bytes:
    data = await upload.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            f"La imagen supera {MAX_UPLOAD_BYTES // (1024 * 1024)} MB",
        )
    if not data:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Archivo vacio")
    return data


def process_image(data: bytes, square: int | None = None) -> bytes:
    """square=N: recorta al centro y deja NxN (avatares). Si no, achica a MAX_SIDE."""
    invalid = HTTPException(status.HTTP_400_BAD_REQUEST, "El archivo no es una imagen valida (JPG, PNG, WEBP o GIF)")
    try:
        probe = Image.open(io.BytesIO(data))
        fmt = probe.format
        probe.verify()
        img = Image.open(io.BytesIO(data))
        img.load()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, ValueError):
        raise invalid
    if fmt not in ALLOWED_FORMATS:
        raise invalid

    img = ImageOps.exif_transpose(img)

    # Transparencia -> fondo blanco
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.getchannel("A"))
        img = bg
    else:
        img = img.convert("RGB")

    if square:
        img = ImageOps.fit(img, (square, square), Image.Resampling.LANCZOS)
    else:
        img.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)

    out = io.BytesIO()
    img.save(out, "WEBP", quality=82, method=4)
    return out.getvalue()


def save_image(content: bytes) -> str:
    ensure_upload_dir()
    filename = secrets.token_urlsafe(16) + ".webp"
    tmp = UPLOAD_DIR / (filename + ".tmp")
    tmp.write_bytes(content)
    tmp.replace(UPLOAD_DIR / filename)
    return filename


def delete_image(filename: str | None) -> None:
    if not filename or not FILENAME_RE.match(filename):
        return
    try:
        (UPLOAD_DIR / filename).unlink()
    except FileNotFoundError:
        pass
