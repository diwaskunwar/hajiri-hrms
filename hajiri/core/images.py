"""
Server-side image handling with Pillow.

`square_jpeg` does on the server what the browser does before a profile photo upload (AvatarEditor.tsx squareJpeg,
`Hajiri.squareJpeg` in static/js/app.js): centre-crop to a square, scale to 320 x 320 and encode as JPEG at quality 85.
A photo posted without the page's script (JavaScript off, an API client) therefore ends up the same size and format.
EXIF orientation is applied first and metadata (location, camera) is dropped.

    from hajiri.core.images import square_jpeg
    data = square_jpeg(uploaded_bytes)              # bytes of a 320 px JPEG, or BadRequestError
"""
from __future__ import annotations

import io

from .errors import BadRequestError

AVATAR_SIZE = 320
JPEG_QUALITY = 85                 # canvas.toBlob(..., 'image/jpeg', 0.85)
MAX_PIXELS = 40_000_000           # refuse decompression bombs well above any phone photo


def square_jpeg(data: bytes, size: int = AVATAR_SIZE, quality: int = JPEG_QUALITY) -> bytes:
    """A centre-cropped square JPEG of `size` pixels from any image Pillow can read (JPEG, PNG, WebP, ...)."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data)) as img:
            if img.width * img.height > MAX_PIXELS:
                raise BadRequestError('The photo is too large.')
            img = ImageOps.exif_transpose(img)
            if img.mode not in ('RGB', 'L'):
                # Transparent PNG/WebP: a JPEG has no alpha; the browser's canvas export turns it black, so do we.
                background = Image.new('RGB', img.size, (0, 0, 0))
                rgba = img.convert('RGBA')
                background.paste(rgba, mask=rgba.getchannel('A'))
                img = background
            out = ImageOps.fit(img.convert('RGB'), (size, size), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
            buf = io.BytesIO()
            out.save(buf, format='JPEG', quality=quality, optimize=True)
            return buf.getvalue()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise BadRequestError('That file is not a photo we can read.') from None


def image_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) of an image, or None if Pillow cannot read it."""
    from PIL import Image, UnidentifiedImageError
    try:
        with Image.open(io.BytesIO(data)) as img:
            return img.size
    except (UnidentifiedImageError, OSError):
        return None


_FORMATS = {'image/jpeg': 'JPEG', 'image/png': 'PNG', 'image/webp': 'WEBP'}


def strip_metadata(data: bytes, mime: str, quality: int = 90) -> bytes:
    """The image drawn again in its own format, with nothing but its pixels: EXIF (GPS position, camera, time), XMP and
    comments are dropped, the EXIF orientation is applied first, and bytes hidden after the image (a polyglot file) do
    not survive. Used for every uploaded image (files.store.save_file)."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    fmt = _FORMATS[mime]
    try:
        with Image.open(io.BytesIO(data)) as img:
            if img.width * img.height > MAX_PIXELS:
                raise BadRequestError('The image is too large.')
            if img.format != fmt:
                raise BadRequestError('The image could not be read. Check that it is not damaged.')
            img.load()
            out = ImageOps.exif_transpose(img)
            out.info = {}                     # nothing of the original's metadata may be written back
            if fmt == 'JPEG' and out.mode not in ('RGB', 'L'):
                out = out.convert('RGB')
            buf = io.BytesIO()
            if fmt == 'PNG':
                out.save(buf, format='PNG', optimize=True)
            else:
                out.save(buf, format=fmt, quality=quality)
            return buf.getvalue()
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise BadRequestError('The image could not be read. Check that it is not damaged.') from None
