from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.bookings.models import Booking
from apps.marketing.models import Promotion
from apps.scheduling.models import ScheduleBlock

from .base import SeededMixin, real_open_day

PW = "Sturdy-pass-2931"


class WizardTests(SeededMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.seed()
        cls.day = real_open_day(4)
        cls.sunday = cls.day + timedelta(days=(6 - cls.day.weekday()) % 7 or 7)

    def post(self, name, data=None, **kw):
        return self.client.post(reverse(f"bookings:{name}"), data or {}, **kw)

    def run_to_summary(self, session="NIGHT", location="HOME", day=None):
        self.client.get(reverse("bookings:start"), {"service": self.service.slug})
        self.post("location", {"location": location, "home_address": "12 Test St", "home_area": "Madina"} if location == "HOME" else {"location": "SALON"})
        r = self.post("date", {"date": (day or self.day).isoformat()})
        self.assertRedirects(r, reverse("bookings:session"))
        r = self.post("session", {"session": session})
        self.assertRedirects(r, reverse("bookings:details"))
        r = self.post("details", {"name": "Ama Mensah", "email": "ama@test.com", "phone": "024 123 4567", "notes": "Long braids"})
        self.assertRedirects(r, reverse("bookings:summary"))

    def test_full_journey_creates_booking_with_correct_money(self):
        self.run_to_summary()
        page = self.client.get(reverse("bookings:summary"))
        self.assertContains(page, "Night session surcharge"); self.assertContains(page, "Home service fee")
        self.assertContains(page, "530.00"); self.assertContains(page, "159.00")  # total and 30% deposit
        r = self.post("summary", {"action": "confirm"})
        b = Booking.objects.get()
        self.assertRedirects(r, reverse("bookings:detail", args=[b.reference]))
        self.assertEqual((b.total_amount, b.deposit_required, b.status, b.customer_phone), (530, 159, "RESERVED", "+233241234567"))
        self.assertContains(self.client.get(reverse("bookings:detail", args=[b.reference])), b.reference)

    def test_double_submit_creates_only_one_booking(self):
        self.run_to_summary(session="MORNING", location="SALON")
        self.post("summary", {"action": "confirm"})
        r = self.post("summary", {"action": "confirm"})
        self.assertEqual(Booking.objects.count(), 1)
        self.assertEqual(r.status_code, 302)

    def test_steps_cannot_be_skipped(self):
        self.assertRedirects(self.client.get(reverse("bookings:date")), reverse("bookings:start"))
        self.client.get(reverse("bookings:start"), {"service": self.service.slug})
        self.assertRedirects(self.client.get(reverse("bookings:summary")), reverse("bookings:location"))

    def test_home_service_without_address_is_rejected_by_server(self):
        self.client.get(reverse("bookings:start"), {"service": self.service.slug})
        r = self.post("location", {"location": "HOME", "home_address": "", "home_area": ""})
        self.assertEqual(r.status_code, 200); self.assertContains(r, "Please enter your address")

    def test_server_rejects_sunday_even_if_posted_directly(self):
        self.client.get(reverse("bookings:start"), {"service": self.service.slug})
        self.post("location", {"location": "SALON"})
        r = self.post("date", {"date": self.sunday.isoformat()})
        self.assertEqual(r.status_code, 200); self.assertContains(r, "not available")
        self.assertRedirects(self.client.get(reverse("bookings:session")), reverse("bookings:date"))

    def test_server_rejects_past_date_and_garbage(self):
        self.client.get(reverse("bookings:start"), {"service": self.service.slug})
        self.post("location", {"location": "SALON"})
        for bad in ((timezone.localdate() - timedelta(days=2)).isoformat(), "not-a-date", ""):
            self.assertContains(self.post("date", {"date": bad}), "not available")

    def test_blocked_session_cannot_be_chosen(self):
        ScheduleBlock.objects.create(date_from=self.day, date_to=self.day, session=self.night)
        self.client.get(reverse("bookings:start"), {"service": self.service.slug})
        self.post("location", {"location": "SALON"}); self.post("date", {"date": self.day.isoformat()})
        r = self.post("session", {"session": "NIGHT"})
        self.assertContains(r, "not available")
        self.assertContains(r, "Unavailable")

    def test_calendar_marks_full_day_and_hides_its_button(self):
        for i, s in enumerate((self.morning, self.afternoon, self.night)):
            Booking.objects.create(customer_name="X", customer_email=f"x{i}@t.com", customer_phone="+233200000000", service=self.service,
                                   resource=self.resource, session=s, date=self.day, base_price=1, total_amount=1, deposit_required=0, status="CONFIRMED")
        self.client.get(reverse("bookings:start"), {"service": self.service.slug}); self.post("location", {"location": "SALON"})
        r = self.client.get(reverse("bookings:date"), {"m": self.day.strftime("%Y-%m")})
        self.assertContains(r, "Full")
        self.assertNotContains(r, f'value="{self.day.isoformat()}"')

    def test_admin_block_shows_on_calendar_immediately(self):
        self.client.get(reverse("bookings:start"), {"service": self.service.slug}); self.post("location", {"location": "SALON"})
        url, m = reverse("bookings:date"), {"m": self.day.strftime("%Y-%m")}
        self.assertContains(self.client.get(url, m), f'value="{self.day.isoformat()}"')
        ScheduleBlock.objects.create(date_from=self.day, date_to=self.day)
        self.assertNotContains(self.client.get(url, m), f'value="{self.day.isoformat()}"')

    def test_slot_taken_between_steps_is_caught_at_confirm(self):
        self.run_to_summary(session="MORNING", location="SALON")
        Booking.objects.create(customer_name="X", customer_email="x@t.com", customer_phone="+233200000000", service=self.service,
                               resource=self.resource, session=self.morning, date=self.day, base_price=1, total_amount=1,
                               deposit_required=0, status="CONFIRMED")
        r = self.post("summary", {"action": "confirm"}, follow=True)
        self.assertContains(r, "just been taken")
        self.assertEqual(Booking.objects.filter(customer_email="ama@test.com").count(), 0)

    def test_promo_code_applies_and_is_recorded(self):
        Promotion.objects.create(code="WELCOME10", kind="PERCENT", value=10)
        self.run_to_summary(session="MORNING", location="SALON")
        r = self.post("summary", {"action": "promo", "promo": "welcome10"}, follow=True)
        self.assertContains(r, "405.00")
        self.post("summary", {"action": "confirm"})
        b = Booking.objects.get()
        self.assertEqual((b.discount, b.total_amount, b.promotion.times_used), (45, 405, 1))

    def test_bad_promo_shows_error_and_does_not_apply(self):
        self.run_to_summary(session="MORNING", location="SALON")
        r = self.post("summary", {"action": "promo", "promo": "FAKE"})
        self.assertContains(r, "not found")

    def test_logged_in_customer_is_linked_and_prefilled(self):
        u = User.objects.create_user("ama@test.com", PW, first_name="Ama", last_name="Mensah")
        self.client.login(username="ama@test.com", password=PW)
        self.client.get(reverse("bookings:start"), {"service": self.service.slug})
        self.post("location", {"location": "SALON"}); self.post("date", {"date": self.day.isoformat()}); self.post("session", {"session": "MORNING"})
        self.assertContains(self.client.get(reverse("bookings:details")), 'value="Ama Mensah"')
        self.post("details", {"name": "Ama Mensah", "email": "ama@test.com", "phone": "0241234567"})
        self.post("summary", {"action": "confirm"})
        self.assertEqual(Booking.objects.get().customer, u)

    def test_booking_page_is_private_but_findable_with_reference_and_contact(self):
        self.run_to_summary(session="MORNING", location="SALON"); self.post("summary", {"action": "confirm"})
        b = Booking.objects.get()
        from django.test import Client
        other = Client(); url = reverse("bookings:detail", args=[b.reference])
        self.assertRedirects(other.get(url), f"{reverse('bookings:lookup')}?ref={b.reference}")
        bad = other.post(reverse("bookings:lookup"), {"reference": b.reference, "contact": "wrong@x.com"})
        self.assertContains(bad, "could not find")
        ok = other.post(reverse("bookings:lookup"), {"reference": b.reference.lower(), "contact": "024 123 4567"})
        self.assertRedirects(ok, url)
        self.assertEqual(other.get(url).status_code, 200)

    def test_lookup_is_rate_limited(self):
        from django.core.cache import cache
        cache.clear()
        for _ in range(10):
            self.client.post(reverse("bookings:lookup"), {"reference": "KH-AAAAAAA", "contact": "a@b.com"})
        r = self.client.post(reverse("bookings:lookup"), {"reference": "KH-AAAAAAA", "contact": "a@b.com"})
        self.assertContains(r, "Too many attempts")
        cache.clear()

    def test_staff_can_view_any_booking(self):
        self.run_to_summary(session="MORNING", location="SALON"); self.post("summary", {"action": "confirm"})
        b = Booking.objects.get()
        from django.test import Client
        User.objects.create_user("boss@test.com", PW, is_staff=True)
        c = Client(); c.login(username="boss@test.com", password=PW)
        self.assertEqual(c.get(reverse("bookings:detail", args=[b.reference])).status_code, 200)
