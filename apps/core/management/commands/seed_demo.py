"""Create demo data: settings, sessions, resource, services and a few sample bookings.

Usage: python manage.py seed_demo [--reset-bookings]
Sample customers use @example.com emails so they are easy to spot and delete.
Phone numbers, payment numbers and prices are placeholders: edit them in the dashboard.
"""
from datetime import timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.bookings.models import Booking
from apps.catalog.models import Service, ServiceCategory
from apps.core.models import BusinessSettings
from apps.payments.models import Payment
from apps.core.setup import ensure_base_data
from apps.scheduling.models import BookingSession

CATALOG = {
    "Braids": [
        ("Knotless Braids (Medium)", "Neat, lightweight knotless braids with a natural-looking root.", 450, 360, True),
        ("Box Braids", "Classic box braids in your choice of length and thickness.", 350, 300, True),
        ("Fulani Braids", "Cornrows with a centre feature braid and beads.", 300, 240, False),
    ],
    "Weaves and Wigs": [
        ("Sew-in Weave", "Hair is braided flat and a weave is sewn in for a seamless finish.", 300, 180, True),
        ("Wig Installation", "Frontal or closure wig installed, plucked and styled.", 200, 120, False),
    ],
    "Natural Hair": [
        ("Silk Press", "Wash, deep condition and a smooth, bouncy silk press.", 250, 150, True),
        ("Twist Out Styling", "Defined twists styled for volume and shine.", 180, 120, False),
    ],
    "Colour and Care": [
        ("Hair Colouring", "Single-process colour. Price depends on length, confirmed at booking.", 350, 180, False),
        ("Deep Conditioning Treatment", "Moisture treatment with scalp massage and blow-dry.", 120, 75, False),
    ],
}


class Command(BaseCommand):
    help = "Seed demo data for local development"

    def add_arguments(self, parser):
        parser.add_argument("--no-sample-bookings", action="store_true", help="Skip sample bookings (used by tests)")
        parser.add_argument("--reset-bookings", action="store_true", help="Delete existing @example.com demo bookings first")

    @transaction.atomic
    def handle(self, *args, **opts):
        s = BusinessSettings.load()
        if not s.phone:
            s.phone = "+233 20 000 0000"
            s.whatsapp_number = "233200000000"
            s.email = "hello@example.com"
            s.address = "Accra, Ghana (update in settings)"
            s.momo_number = "0200000000"
            s.momo_account_name = "Kitty's House"
            s.payment_instructions = "Use your booking reference as the payment narration."
            s.save()

        resource = ensure_base_data()

        for i, (cat, items) in enumerate(CATALOG.items()):
            c, _ = ServiceCategory.objects.get_or_create(name=cat, defaults={"sort_order": i})
            for name, desc, price, mins, featured in items:
                Service.objects.get_or_create(name=name, defaults={
                    "category": c, "description": desc, "price": Decimal(price),
                    "duration_minutes": mins, "is_featured": featured})

        if opts["reset_bookings"]:
            Booking.objects.filter(customer_email__endswith="@example.com").delete()
            User.objects.filter(email__endswith="@example.com", is_staff=False).delete()

        if not opts["no_sample_bookings"] and not Booking.objects.filter(customer_email__endswith="@example.com").exists():
            self._sample_bookings(resource, s)

        self.stdout.write(self.style.SUCCESS("Demo data ready."))

    def _sample_bookings(self, resource, s):
        sessions = {x.code: x for x in BookingSession.objects.all()}
        services = list(Service.objects.all()[:5])
        today = timezone.localdate()
        people = [("Ama Mensah", "ama@example.com", "0240000001"), ("Efua Owusu", "efua@example.com", "0240000002"),
                  ("Akosua Boateng", "akosua@example.com", "0240000003")]
        plan = [  # (days offset, session, service idx, status, location)
            (-14, "MORNING", 0, "COMPLETED", "SALON"), (-9, "AFTERNOON", 1, "COMPLETED", "HOME"),
            (-5, "NIGHT", 3, "COMPLETED", "SALON"), (3, "MORNING", 0, "CONFIRMED", "SALON"),
            (5, "NIGHT", 2, "PENDING_VERIFICATION", "HOME"),
        ]
        d = 0
        for off, sess, si, status, loc in plan:
            day = today + timedelta(days=off)
            while day.weekday() == 6:
                day += timedelta(days=1)
            name, email, phone = people[d % 3]
            d += 1
            svc = services[si % len(services)]
            night = s.night_surcharge if sessions[sess].is_night else Decimal("0")
            home = s.home_service_surcharge if loc == "HOME" else Decimal("0")
            total = svc.price + night + home
            deposit = (total * s.deposit_value / 100).quantize(Decimal("0.01"))
            user, _ = User.objects.get_or_create(email=email, defaults={
                "first_name": name.split()[0], "last_name": name.split()[1]})
            b = Booking.objects.create(
                customer=user, customer_name=name, customer_email=email, customer_phone=phone, service=svc,
                resource=resource, session=sessions[sess], date=day, location_type=loc,
                home_address="Sample address, East Legon" if loc == "HOME" else "", base_price=svc.price,
                night_surcharge=night, home_surcharge=home, total_amount=total, deposit_required=deposit,
                status=status, confirmed_at=timezone.now() if status in ("CONFIRMED", "COMPLETED") else None)
            if status in ("CONFIRMED", "COMPLETED", "PENDING_VERIFICATION"):
                ok = status != "PENDING_VERIFICATION"
                Payment.objects.create(
                    booking=b, kind="DEPOSIT", method="MOMO", amount=deposit, reference=f"DEMO{b.pk:05d}",
                    paid_at=timezone.now() - timedelta(days=1), status="VERIFIED" if ok else "PENDING",
                    verified_amount=deposit if ok else None, verified_at=timezone.now() if ok else None)
