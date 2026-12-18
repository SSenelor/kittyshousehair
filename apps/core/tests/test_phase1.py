from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import CustomerProfile, User
from apps.bookings.models import Booking
from apps.catalog.models import Service, ServiceCategory
from apps.core.models import AuditLog, BusinessSettings
from apps.scheduling.models import BookingSession, Branch, Resource


def make_booking(resource, session, service, day, status="RESERVED", **kw):
    return Booking.objects.create(
        customer_name="T", customer_email="t@example.com", customer_phone="0200000000", service=service,
        resource=resource, session=session, date=day, base_price=Decimal("100"), total_amount=Decimal("100"),
        deposit_required=Decimal("30"), status=status, **kw)


class Phase1Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo")
        cls.resource = Resource.objects.first()
        cls.morning = BookingSession.objects.get(code="MORNING")
        cls.service = Service.objects.first()

    def test_homepage_renders_with_brand_and_services(self):
        r = self.client.get(reverse("home"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Your hair fantasy")
        self.assertContains(r, self.service.name)

    def test_exactly_three_sessions_with_correct_times(self):
        times = {s.code: s.start_time.strftime("%H:%M") for s in BookingSession.objects.all()}
        self.assertEqual(times, {"MORNING": "08:00", "AFTERNOON": "12:00", "NIGHT": "17:00"})
        self.assertEqual(list(BookingSession.objects.filter(is_night=True).values_list("code", flat=True)), ["NIGHT"])

    def test_booking_page_placeholder_loads(self):
        self.assertEqual(self.client.get(reverse("bookings:start")).status_code, 200)

    def test_db_blocks_double_booking_of_same_slot(self):
        day = date(2030, 1, 7)
        make_booking(self.resource, self.morning, self.service, day, "CONFIRMED")
        with self.assertRaises(IntegrityError), transaction.atomic():
            make_booking(self.resource, self.morning, self.service, day, "RESERVED")

    def test_cancelled_or_expired_booking_frees_slot(self):
        day = date(2030, 1, 8)
        for st in ("CANCELLED", "EXPIRED"):
            make_booking(self.resource, self.morning, self.service, day, st)
        make_booking(self.resource, self.morning, self.service, day, "RESERVED")  # allowed

    def test_other_session_same_day_is_allowed(self):
        day = date(2030, 1, 9)
        make_booking(self.resource, self.morning, self.service, day, "CONFIRMED")
        make_booking(self.resource, BookingSession.objects.get(code="NIGHT"), self.service, day, "CONFIRMED")

    def test_balance_counts_only_verified_payments(self):
        from apps.payments.models import Payment
        from django.utils import timezone
        b = make_booking(self.resource, self.morning, self.service, date(2030, 2, 4))
        Payment.objects.create(booking=b, amount=Decimal("30"), reference="ref1", paid_at=timezone.now())
        self.assertEqual(b.amount_paid, Decimal("0.00"))
        self.assertEqual(b.balance_due, Decimal("100"))
        self.assertEqual(b.payment_status, "UNPAID")
        p = b.payments.get()
        p.status = "VERIFIED"; p.save()
        self.assertEqual(b.amount_paid, Decimal("30.00"))
        self.assertEqual(b.balance_due, Decimal("70.00"))
        self.assertEqual(b.payment_status, "DEPOSIT_PAID")

    def test_payment_reference_cannot_be_reused_while_live(self):
        from apps.payments.models import Payment
        from django.utils import timezone
        b = make_booking(self.resource, self.morning, self.service, date(2030, 2, 5))
        Payment.objects.create(booking=b, amount=Decimal("30"), reference="abc123", paid_at=timezone.now())
        with self.assertRaises(IntegrityError), transaction.atomic():
            Payment.objects.create(booking=b, amount=Decimal("30"), reference="ABC123", paid_at=timezone.now())

    def test_sunday_never_open_even_if_flag_set(self):
        s = BusinessSettings.load()
        self.assertFalse(s.is_open_weekday(6))
        self.assertTrue(s.is_open_weekday(0))

    def test_deposit_percent_validation(self):
        s = BusinessSettings.load(); s.deposit_value = Decimal("150")
        with self.assertRaises(ValidationError):
            s.full_clean()

    def test_user_gets_profile_and_referral_code(self):
        u = User.objects.create_user("new@example.com", "pw-12345-xyz", first_name="N", last_name="U")
        self.assertTrue(CustomerProfile.objects.get(user=u).referral_code.startswith("KH"))
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.create_user("NEW@example.com", "pw-12345-xyz")

    def test_audit_log_is_append_only(self):
        e = AuditLog.objects.create(action="test")
        with self.assertRaises(ValidationError):
            e.save()
        with self.assertRaises(ValidationError):
            e.delete()
