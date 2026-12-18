"""Base data every installation needs before customers can book. Safe to run repeatedly."""
from django.contrib.auth.models import Group

from apps.core.models import BusinessSettings
from apps.scheduling.models import BookingSession, Branch, Resource

SESSIONS = [("MORNING", "Morning Service", "08:00", False, 1), ("AFTERNOON", "Afternoon Service", "12:00", False, 2),
            ("NIGHT", "Night Service", "17:00", True, 3)]


def ensure_base_data():
    """Settings row, the three booking sessions, one branch and one bookable resource, and the Owner group."""
    settings_row = BusinessSettings.load()
    for code, name, start, night, order in SESSIONS:
        BookingSession.objects.get_or_create(code=code, defaults={"name": name, "start_time": start, "is_night": night, "sort_order": order})
    branch, _ = Branch.objects.get_or_create(name="Main Salon", defaults={"address": settings_row.address})
    resource, _ = Resource.objects.get_or_create(branch=branch, name="Kitty")
    Group.objects.get_or_create(name="Owner")
    return resource
