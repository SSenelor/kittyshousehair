"""Re-encode uploaded images: strips metadata, neutralises odd payloads, caps dimensions."""
import io

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from PIL import Image, ImageOps

MAX_PIXELS = 40_000_000
MAX_SIDE = 1800


def sanitize_image(upload, name="upload.jpg"):
    try:
        img = Image.open(upload)
        if img.width * img.height > MAX_PIXELS:
            raise ValidationError("That image is too large. Please upload a smaller screenshot.")
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            bg = Image.new("RGB", img.size, "white")
            bg.paste(img, mask=img.split()[-1])
            img = bg
        else:
            img = img.convert("RGB")
        img.thumbnail((MAX_SIDE, MAX_SIDE))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=85, optimize=True)
    except ValidationError:
        raise
    except Exception:
        raise ValidationError("This file is not a valid image.")
    return ContentFile(buf.getvalue(), name=name)
