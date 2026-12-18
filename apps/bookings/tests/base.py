from datetime import date, datetime, timedelta
from decimal import Decimal

from django.core.management import call_command
from django.utils import timezone

from apps.catalog.models import Service
from apps.core.models import BusinessSettings
from apps.scheduling.models import BookingSession, Resource

# A fixed "now": Wednesday 9 Jan 2030, 09:00 Accra time. Thu 10, Fri 11, Sat 12, Sun 13, Mon 14.
NOW = timezone.make_aware(datetime(2030, 1, 9, 9, 0))
WED, THU, FRI, SAT, SUN, MON = (date(2030, 1, d) for d in (9, 10, 11, 12, 13, 14))


def real_open_day(min_ahead=4):
    """A real upcoming non-Sunday date, for tests that use the real clock."""
    d = timezone.localdate() + timedelta(days=min_ahead)
    while d.weekday() == 6:
        d += timedelta(days=1)
    return d


class SeededMixin:
    @classmethod
    def seed(cls):
        call_command("seed_demo", "--no-sample-bookings", verbosity=0)
        cls.resource = Resource.objects.first()
        cls.morning = BookingSession.objects.get(code="MORNING")
        cls.afternoon = BookingSession.objects.get(code="AFTERNOON")
        cls.night = BookingSession.objects.get(code="NIGHT")
        cls.service = Service.objects.get(name="Knotless Braids (Medium)")  # GHS 450
        cls.biz = BusinessSettings.load()  # night 30, home 50, deposit 30%

    def reserve(self, **kw):
        from apps.bookings.services import create_reservation
        args = dict(service=self.service, session=self.morning, day=THU, location="SALON", name="Ama Mensah",
                    email="ama@test.com", phone="+233241234567", now=NOW)
        args.update(kw)
        return create_reservation(**args)
