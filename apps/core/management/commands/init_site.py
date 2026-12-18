"""Prepare a fresh installation for real use (no demo data):  python manage.py init_site"""
from django.core.management.base import BaseCommand

from apps.core.setup import ensure_base_data


class Command(BaseCommand):
    help = "Create the settings row, the three booking sessions, one stylist and the Owner group (idempotent)"

    def handle(self, *args, **opts):
        ensure_base_data()
        self.stdout.write(self.style.SUCCESS(
            "Ready. Next: create your login with createsuperuser, then sign in at /dashboard/ and fill in Settings and Services."))
