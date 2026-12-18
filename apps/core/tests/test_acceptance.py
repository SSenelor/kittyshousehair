"""Acceptance tests: one per item of the project brief's section 15 checklist, driven through the real web pages."""
import threading
from datetime import timedelta
from decimal import Decimal

from django.core import mail
from django.db import connection
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.bookings.models import Booking
from apps.bookings.tests.base import SeededMixin, real_open_day
from apps.notifications.models import Notification
from apps.payments.models import Payment
from apps.scheduling.models import ScheduleBlock

PW = "Sturdy-pass-2931"


def next_sunday():
    d = timezone.localdate() + timedelta(days=2)
    while d.weekday() != 6:
        d += timedelta(days=1)
    return d


class Acceptance(SeededMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.seed()
        cls.owner = User.objects.create_user("owner@test.com", PW, is_staff=True, is_superuser=True, first_name="Kitty")
        cls.day = real_open_day(5)

    # -- helpers ---------------------------------------------------------------
    def staff(self):
        c = Client(); c.login(username="owner@test.com", password=PW); return c

    def wizard(self, c, session="MORNING", location="SALON", day=None, email="ama@test.com", phone="024 123 4567", confirm=False):
        c.get(reverse("bookings:start"), {"service": self.service.slug})
        loc = {"location": "HOME", "home_address": "12 Palm St", "home_area": "East Legon"} if location == "HOME" else {"location": "SALON"}
        c.post(reverse("bookings:location"), loc)
        c.post(reverse("bookings:date"), {"date": (day or self.day).isoformat()})
        c.post(reverse("bookings:session"), {"session": session})
        c.post(reverse("bookings:details"), {"name": "Ama Mensah", "email": email, "phone": phone})
        if confirm:
            return c.post(reverse("bookings:summary"), {"action": "confirm"})
        return c.get(reverse("bookings:summary"))

    def booked(self, **kw):
        c = Client(); self.wizard(c, confirm=True, **kw)
        b = Booking.objects.order_by("-pk").first(); return c, b

    def pay(self, c, b, ref="MOMO7788991", amount=None):
        when = timezone.localtime(timezone.now() - timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M")
        return c.post(reverse("bookings:detail", args=[b.reference]),
                      {"method": "MOMO", "amount": str(amount or b.deposit_required), "reference": ref, "paid_at": when})

    # -- 1 to 3: accounts, catalogue, choosing date and session ------------------
    def test_01_customer_can_register_and_log_in(self):
        c = Client()
        r = c.post(reverse("accounts:register"), {"first_name": "Ama", "last_name": "Mensah", "email": "new@test.com", "phone": "0241234567",
                                                  "password1": PW, "password2": PW})
        self.assertRedirects(r, reverse("accounts:account")); self.assertIn("_auth_user_id", c.session)
        c.post(reverse("accounts:logout")); self.assertNotIn("_auth_user_id", c.session)
        c.post(reverse("accounts:login"), {"username": "new@test.com", "password": PW}); self.assertIn("_auth_user_id", c.session)

    def test_02_customer_can_browse_services_and_prices(self):
        r = Client().get(reverse("catalog:list"))
        self.assertContains(r, "Knotless Braids (Medium)"); self.assertContains(r, "450"); self.assertContains(r, "Silk Press")
        self.assertContains(Client().get(reverse("catalog:detail", args=[self.service.slug])), "Night session")

    def test_03_customer_can_pick_a_date_and_each_of_the_three_sessions(self):
        for code in ("MORNING", "AFTERNOON", "NIGHT"):
            c = Client(); self.wizard(c, session=code, email=f"{code.lower()}@test.com", phone=f"0241{abs(hash(code)) % 900000 + 100000}", confirm=True)
        self.assertEqual(set(Booking.objects.filter(date=self.day).values_list("session__code", flat=True)), {"MORNING", "AFTERNOON", "NIGHT"})

    # -- 4 to 8: scheduling rules --------------------------------------------------
    def test_04_sunday_bookings_are_rejected(self):
        c = Client(); c.get(reverse("bookings:start"), {"service": self.service.slug}); c.post(reverse("bookings:location"), {"location": "SALON"})
        self.assertContains(c.post(reverse("bookings:date"), {"date": next_sunday().isoformat()}), "not available")
        self.assertEqual(Booking.objects.count(), 0)

    def test_05_past_dates_cannot_be_booked(self):
        c = Client(); c.get(reverse("bookings:start"), {"service": self.service.slug}); c.post(reverse("bookings:location"), {"location": "SALON"})
        for d in (timezone.localdate() - timedelta(days=1), timezone.localdate() - timedelta(days=30)):
            self.assertContains(c.post(reverse("bookings:date"), {"date": d.isoformat()}), "not available")

    def test_06_blocked_dates_and_sessions_cannot_be_booked(self):
        ScheduleBlock.objects.create(date_from=self.day, date_to=self.day, session=self.night)
        c = Client(); c.get(reverse("bookings:start"), {"service": self.service.slug}); c.post(reverse("bookings:location"), {"location": "SALON"})
        c.post(reverse("bookings:date"), {"date": self.day.isoformat()})
        self.assertContains(c.post(reverse("bookings:session"), {"session": "NIGHT"}), "not available")
        other = real_open_day(7); ScheduleBlock.objects.create(date_from=other, date_to=other)
        self.assertContains(c.post(reverse("bookings:date"), {"date": other.isoformat()}), "not available")

    def test_07_customer_cannot_book_an_already_confirmed_slot(self):
        _, first = self.booked()
        self.staff().post(reverse("dashboard:booking", args=[first.reference]), {"action": "record", "amount": str(first.deposit_required), "method": "CASH"})
        first.refresh_from_db(); self.assertEqual(first.status, "CONFIRMED")
        other = Client(); other.get(reverse("bookings:start"), {"service": self.service.slug}); other.post(reverse("bookings:location"), {"location": "SALON"})
        other.post(reverse("bookings:date"), {"date": self.day.isoformat()})
        r = other.post(reverse("bookings:session"), {"session": "MORNING"})
        self.assertContains(r, "not available"); self.assertContains(r, "Booked")  # the card says why
        self.assertEqual(Booking.objects.filter(date=self.day, session=self.morning).count(), 1)
        # and a direct attempt that skips the page entirely is refused by the booking engine too
        from apps.bookings.services import SlotUnavailable
        with self.assertRaises(SlotUnavailable):
            self.reserve(day=self.day, email="late@test.com", phone="+233209999999", now=timezone.now())

    # -- 9 to 12: pricing ----------------------------------------------------------
    def test_09_night_service_pricing(self):
        r = self.wizard(Client(), session="NIGHT")
        self.assertContains(r, "Night session surcharge"); self.assertContains(r, "480.00"); self.assertNotContains(r, "Home service fee")

    def test_10_home_service_pricing(self):
        r = self.wizard(Client(), session="MORNING", location="HOME")
        self.assertContains(r, "Home service fee"); self.assertContains(r, "500.00"); self.assertNotContains(r, "Night session surcharge")

    def test_11_night_home_service_includes_both_surcharges(self):
        r = self.wizard(Client(), session="NIGHT", location="HOME")
        self.assertContains(r, "Night session surcharge"); self.assertContains(r, "Home service fee"); self.assertContains(r, "530.00")

    def test_12_part_payment_is_calculated_correctly(self):
        r = self.wizard(Client(), session="NIGHT", location="HOME")  # 30% of 530
        self.assertContains(r, "159.00"); self.assertContains(r, "371.00")
        c, b = self.booked(session="AFTERNOON", day=real_open_day(6), email="p@test.com", phone="0201234000")
        self.assertEqual((b.total_amount, b.deposit_required), (Decimal("450.00"), Decimal("135.00")))

    # -- 13 to 17: payment workflow ------------------------------------------------
    def test_13_customer_can_submit_a_payment_reference(self):
        c, b = self.booked()
        r = self.pay(c, b); self.assertRedirects(r, reverse("bookings:detail", args=[b.reference]))
        p = Payment.objects.get(); b.refresh_from_db()
        self.assertEqual((p.reference, p.status, b.status), ("MOMO7788991", "PENDING", "PENDING_VERIFICATION"))
        self.assertEqual(b.amount_paid, 0)  # a reference alone proves nothing

    def test_14_administrator_receives_a_notification(self):
        c, b = self.booked(); self.pay(c, b)
        self.assertTrue(Notification.objects.filter(booking=b, audience="ADMIN", event="PAYMENT_SUBMITTED", channel="IN_APP").exists())
        s = self.staff(); self.assertContains(s.get(reverse("dashboard:notifications")), "Payment to verify")
        self.assertEqual(s.get(reverse("dashboard:home")).context["dash_unread"], 2)  # new booking + payment

    def test_15_administrator_can_verify_or_reject_payment(self):
        c1, b1 = self.booked(email="a@test.com", phone="0201111111"); self.pay(c1, b1, "VERIFYME001")
        c2, b2 = self.booked(session="AFTERNOON", email="b@test.com", phone="0202222222"); self.pay(c2, b2, "REJECTME001")
        s = self.staff()
        s.post(reverse("dashboard:payment", args=[Payment.objects.get(reference="VERIFYME001").pk]), {"action": "verify", "amount": str(b1.deposit_required)})
        s.post(reverse("dashboard:payment", args=[Payment.objects.get(reference="REJECTME001").pk]), {"action": "reject", "reason": "No such transaction found"})
        b1.refresh_from_db(); b2.refresh_from_db()
        self.assertEqual((b1.status, b2.status), ("CONFIRMED", "RESERVED"))
        self.assertEqual(Payment.objects.get(reference="REJECTME001").admin_message, "No such transaction found")

    def test_16_customer_receives_confirmation_after_verification(self):
        c, b = self.booked(); self.pay(c, b)
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            self.staff().post(reverse("dashboard:payment", args=[Payment.objects.get().pk]), {"action": "verify", "amount": str(b.deposit_required)})
        confirm = [m for m in mail.outbox if m.to == ["ama@test.com"] and "confirmed" in m.subject.lower()]
        self.assertEqual(len(confirm), 1); self.assertIn(b.reference, confirm[0].body)
        page = c.get(reverse("bookings:detail", args=[b.reference]))
        self.assertContains(page, "Your booking is confirmed"); self.assertEqual(c.get(reverse("payments:confirmation", args=[b.reference]))["Content-Type"], "application/pdf")

    def test_17_outstanding_balance_is_correct(self):
        c, b = self.booked(session="NIGHT", location="HOME"); self.pay(c, b)  # total 530, deposit 159
        s = self.staff(); s.post(reverse("dashboard:payment", args=[Payment.objects.get().pk]), {"action": "verify", "amount": "159"})
        b.refresh_from_db(); self.assertEqual((b.amount_paid, b.balance_due), (Decimal("159.00"), Decimal("371.00")))
        self.assertContains(c.get(reverse("bookings:detail", args=[b.reference])), "371.00")
        s.post(reverse("dashboard:booking", args=[b.reference]), {"action": "record", "amount": "371", "method": "CASH"})
        b.refresh_from_db(); self.assertEqual((b.balance_due, b.payment_status), (0, "PAID_IN_FULL"))

    # -- 18 and 19: schedule control and history --------------------------------------
    def test_18_administrator_can_block_and_reopen_sessions(self):
        s = self.staff(); cal = reverse("dashboard:calendar")
        s.post(cal, {"action": "block", "date_from": self.day.isoformat(), "date_to": self.day.isoformat(), "session": self.afternoon.pk, "reason": "Training"})
        c = Client(); c.get(reverse("bookings:start"), {"service": self.service.slug}); c.post(reverse("bookings:location"), {"location": "SALON"}); c.post(reverse("bookings:date"), {"date": self.day.isoformat()})
        self.assertContains(c.post(reverse("bookings:session"), {"session": "AFTERNOON"}), "not available")
        s.post(cal, {"action": "reopen", "block_id": ScheduleBlock.objects.get().pk})
        self.assertRedirects(c.post(reverse("bookings:session"), {"session": "AFTERNOON"}), reverse("bookings:details"))

    def test_19_customers_can_view_their_booking_history(self):
        u = User.objects.create_user("hist@test.com", PW, first_name="Hist")
        c = Client(); c.login(username="hist@test.com", password=PW)
        self.wizard(c, email="hist@test.com", confirm=True); up = Booking.objects.get()
        done = self.reserve(day=real_open_day(9), user=u, session=self.afternoon, email="hist@test.com", now=timezone.now())
        Booking.objects.filter(pk=done.pk).update(status="COMPLETED", date=timezone.localdate() - timedelta(days=5))
        r = c.get(reverse("accounts:account"))
        self.assertContains(r, "Upcoming appointments"); self.assertContains(r, up.reference); self.assertContains(r, done.reference); self.assertContains(r, "Past appointments")

    # -- 20: responsiveness (automated part; the visual check is the browser smoke run) -------------
    def test_20_pages_declare_a_responsive_viewport_and_mobile_styles(self):
        for url in (reverse("home"), reverse("catalog:list"), reverse("accounts:login"), reverse("bookings:start")):
            self.assertContains(Client().get(url), 'name="viewport" content="width=device-width, initial-scale=1"')
        from django.conf import settings
        css = (settings.BASE_DIR / "static" / "css" / "site.css").read_text()
        self.assertIn("@media (max-width: 720px)", css); self.assertIn("@media (max-width: 860px)", css)


class AcceptanceConcurrency(TransactionTestCase):
    """Item 8: two (here, six) customers hitting the same slot at the same instant."""

    def test_08_simultaneous_reservations_for_one_slot_only_one_succeeds(self):
        from django.core.management import call_command
        from apps.bookings.services import SlotUnavailable, create_reservation
        from apps.catalog.models import Service
        from apps.scheduling.models import BookingSession
        call_command("seed_demo", "--no-sample-bookings", verbosity=0)
        svc, ses, day, n = Service.objects.first(), BookingSession.objects.get(code="NIGHT"), real_open_day(8), 6
        barrier, out, lock = threading.Barrier(n), [], threading.Lock()

        def go(i):
            try:
                barrier.wait(timeout=10)
                create_reservation(service=svc, session=ses, day=day, location="SALON", name=f"P{i} T", email=f"p{i}@t.com", phone=f"+2332400000{i:02d}")
                r = "ok"
            except SlotUnavailable:
                r = "taken"
            except Exception as e:
                r = type(e).__name__
            finally:
                connection.close()
            with lock:
                out.append(r)
        ts = [threading.Thread(target=go, args=(i,)) for i in range(n)]
        [t.start() for t in ts]; [t.join(30) for t in ts]
        self.assertEqual((out.count("ok"), out.count("taken")), (1, n - 1), out)
        self.assertEqual(Booking.objects.filter(date=day, session=ses).count(), 1)
