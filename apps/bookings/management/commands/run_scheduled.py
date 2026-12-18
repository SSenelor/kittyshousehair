"""One cron/Task Scheduler entry for everything timed. Run every 5 minutes (every minute is fine too)."""
from django.core.management.base import BaseCommand

from apps.bookings.scheduled import run_all


class Command(BaseCommand):
    help = "Expire lapsed holds, warn about expiring holds, and send appointment reminders"

    def handle(self, *args, **opts):
        r = run_all()
        self.stdout.write(f"expired={r['expired']} warnings={r['warnings']} reminders={r['reminders']}")
