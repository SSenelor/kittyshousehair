"""Release lapsed payment holds. Schedule every minute or two (cron / Windows Task Scheduler)."""
from django.core.management.base import BaseCommand

from apps.bookings.services import expire_stale_holds


class Command(BaseCommand):
    help = "Expire RESERVED bookings whose payment window has passed"

    def handle(self, *args, **opts):
        n = expire_stale_holds()
        self.stdout.write(f"Expired {n} booking(s).")
