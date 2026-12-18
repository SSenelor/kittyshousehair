import uuid

from django.conf import settings
from django.core.files.storage import FileSystemStorage


def private_storage():
    return FileSystemStorage(location=str(settings.PRIVATE_MEDIA_ROOT))


def evidence_upload_to(instance, filename):
    return f"payment_evidence/{uuid.uuid4().hex}.jpg"  # random name; files are always re-encoded as JPEG
