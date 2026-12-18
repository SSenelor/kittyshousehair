"""Safe upload validation: size, extension and real image content."""
from django.conf import settings
from django.core.exceptions import ValidationError
from PIL import Image

ALLOWED_IMAGE_FORMATS = {"JPEG", "PNG", "WEBP"}
ALLOWED_EXT = {".jpg", ".jpeg", ".png", ".webp"}


def validate_image_upload(f):
    import os

    max_bytes = settings.MAX_UPLOAD_MB * 1024 * 1024
    if f.size > max_bytes:
        raise ValidationError(f"Image is too large (max {settings.MAX_UPLOAD_MB} MB).")
    ext = os.path.splitext(f.name)[1].lower()
    if ext not in ALLOWED_EXT:
        raise ValidationError("Only JPG, PNG or WEBP images are allowed.")
    try:
        pos = f.tell()
        img = Image.open(f)
        img.verify()
        fmt = img.format
        f.seek(pos)
    except Exception:
        raise ValidationError("This file is not a valid image.")
    if fmt not in ALLOWED_IMAGE_FORMATS:
        raise ValidationError("Only JPG, PNG or WEBP images are allowed.")


import re

from django.core.exceptions import ValidationError as _VE


def normalize_phone(raw: str) -> str:
    """Return +233XXXXXXXXX for Ghana numbers; accept other international numbers written with +."""
    s = re.sub(r"[\s\-().]", "", (raw or ""))
    if s.startswith("+"):
        if not re.fullmatch(r"\+\d{8,15}", s):
            raise _VE("Enter a valid phone number.")
        return s
    if s.startswith("00"):
        s = "+" + s[2:]
        if not re.fullmatch(r"\+\d{8,15}", s):
            raise _VE("Enter a valid phone number.")
        return s
    if s.startswith("233") and len(s) == 12 and s.isdigit():
        return "+" + s
    if s.startswith("0") and len(s) == 10 and s.isdigit():
        return "+233" + s[1:]
    raise _VE("Enter a valid phone number, e.g. 024 123 4567.")
