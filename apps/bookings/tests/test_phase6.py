from datetime import timedelta
from decimal import Decimal

from django.core import mail
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.bookings import changes
from apps.bookings.models import Booking, BookingChangeRequest
from apps.bookings.services import BookingError, SlotUnavailable, cancel_booking, complete_booking, create_reservation, expire_stale_holds
from apps.marketing.models import LoyaltyTransaction, Review
from apps.payments.services import record_staff_payment, submit_payment

from .base import FRI, MON, NOW, SAT, THU, WED, SeededMixin, real_open_day

PW = "Sturdy-pass-2931"
LATER = NOW + timedelta(days=6)  # after every NOW-based appointment has passed


class P6Base(SeededMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.seed()
        cls.admin = User.objects.create_user("boss@test.com", PW, is_staff=True, is_superuser=True)
        cls.ama = User.objects.create_user("ama@test.com", PW, first_name="Ama", last_name="Mensah")

    def setUp(self):
        cache.clear()

    def book(self, user=None, day=MON, paid=True, **kw):
        user = user or self.ama
        b = self.reserve(day=day, user=user, **kw)
        if paid:
            record_staff_payment(b, self.admin, b.deposit_required, "CASH", now=NOW); b.refresh_from_db()
        return b


class CancellationPolicyTests(P6Base):
    def test_unpaid_hold_can_always_be_cancelled_directly(self):
        b = self.reserve(day=THU, user=self.ama)
        self.assertTrue(changes.policy(b, NOW)["can_cancel_now"])
        self.assertEqual(changes.customer_cancel(b, self.ama, "changed my mind", now=NOW), "cancelled")
        b.refresh_from_db(); self.assertEqual(b.status, "CANCELLED")
        self.reserve(day=THU, email="b@test.com", phone="+233201111111")  # slot freed

    def test_confirmed_outside_window_cancels_directly_and_admin_is_alerted(self):
        b = self.book(day=MON)  # 5 days away, window is 48h
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(changes.customer_cancel(b, self.ama, "Travelling", now=NOW), "cancelled")
        b.refresh_from_db(); self.assertEqual(b.status, "CANCELLED")
        self.assertTrue(b.notifications.filter(event="BOOKING_CANCELLED_BY_CUSTOMER", audience="ADMIN").exists())
        self.assertTrue(any("paid" in m.body.lower() for m in mail.outbox if "cancelled" in m.subject.lower()))

    def test_inside_window_becomes_a_request_and_booking_is_untouched(self):
        b = self.book(day=THU)  # 23 hours away
        self.assertEqual(changes.customer_cancel(b, self.ama, "Unwell", now=NOW), "requested")
        b.refresh_from_db(); self.assertEqual(b.status, "CONFIRMED")
        r = b.change_requests.get(); self.assertEqual((r.kind, r.state, r.message), ("CANCEL", "OPEN", "Unwell"))
        self.assertTrue(b.notifications.filter(event="CANCEL_REQUESTED", audience="ADMIN").exists())
        with self.assertRaisesMessage(BookingError, "already have"):
            changes.customer_cancel(b, self.ama, "again", now=NOW)

    def test_pending_payment_forces_a_request(self):
        b = self.reserve(day=MON, user=self.ama)
        submit_payment(booking=b, method="MOMO", amount=b.deposit_required, reference="PENDX00001", paid_at=NOW, now=NOW)
        self.assertEqual(changes.customer_cancel(b, self.ama, "x", now=NOW), "requested")

    def test_admin_approves_cancellation_request(self):
        b = self.book(day=THU); changes.customer_cancel(b, self.ama, "Unwell", now=NOW)
        changes.decide_request(b.change_requests.get(), self.admin, True, "", now=NOW)
        b.refresh_from_db(); self.assertEqual(b.status, "CANCELLED")
        self.assertEqual(b.change_requests.get().state, "APPROVED")

    def test_decline_needs_message_and_leaves_booking(self):
        b = self.book(day=THU); changes.customer_cancel(b, self.ama, "Unwell", now=NOW); r = b.change_requests.get()
        with self.assertRaisesMessage(BookingError, "why"):
            changes.decide_request(r, self.admin, False, "")
        with self.captureOnCommitCallbacks(execute=True):
            changes.decide_request(r, self.admin, False, "Inside 48 hours, deposit is not refundable")
        r.refresh_from_db(); b.refresh_from_db()
        self.assertEqual((r.state, b.status), ("DECLINED", "CONFIRMED"))
        self.assertTrue(any("not refundable" in m.body for m in mail.outbox))
        with self.assertRaisesMessage(BookingError, "already been handled"):
            changes.decide_request(r, self.admin, True)

    def test_completed_or_started_booking_cannot_be_cancelled(self):
        b = self.book(day=THU)
        with self.assertRaises(BookingError):
            changes.customer_cancel(b, self.ama, "", now=THU_AFTER)


THU_AFTER = NOW + timedelta(days=1, hours=1)  # Thu 10:00, appointment began at 08:00


class RescheduleRequestTests(P6Base):
    def test_request_then_approval_moves_the_booking(self):
        b = self.book(day=MON)
        changes.request_reschedule(b, self.ama, FRI, self.afternoon, "Work trip", now=NOW)
        b.refresh_from_db(); self.assertEqual(b.date, MON)  # unchanged until approved
        changes.decide_request(b.change_requests.get(), self.admin, True, "", now=NOW)
        b.refresh_from_db(); self.assertEqual((b.date, b.session), (FRI, self.afternoon))

    def test_policy_and_availability_rules(self):
        b = self.book(day=THU)  # 23h away < 48h reschedule window
        with self.assertRaisesMessage(BookingError, "at least 48 hours"):
            changes.request_reschedule(b, self.ama, FRI, self.morning, now=NOW)
        far = self.book(day=MON, session=self.afternoon, email="f@test.com", phone="+233202222222")
        self.reserve(day=FRI, session=self.morning, email="x@test.com", phone="+233203333333")
        with self.assertRaisesMessage(BookingError, "not available"):
            changes.request_reschedule(far, self.ama, FRI, self.morning, now=NOW)
        with self.assertRaises(BookingError):
            changes.request_reschedule(far, self.ama, MON, self.afternoon, now=NOW)  # same slot

    def test_approval_fails_cleanly_if_slot_was_taken_meanwhile(self):
        b = self.book(day=MON); changes.request_reschedule(b, self.ama, FRI, self.morning, now=NOW); req = b.change_requests.get()
        self.reserve(day=FRI, session=self.morning, email="x@test.com", phone="+233203333333")
        with self.assertRaises(SlotUnavailable):
            changes.decide_request(req, self.admin, True, "", now=NOW)
        req.refresh_from_db(); b.refresh_from_db(); self.assertEqual((req.state, b.date), ("OPEN", MON))

    def test_unpaid_hold_cannot_request_change(self):
        b = self.reserve(day=MON, user=self.ama)
        with self.assertRaises(BookingError):
            changes.request_reschedule(b, self.ama, FRI, self.morning, now=NOW)


class CustomerPagesTests(P6Base):
    def test_guest_with_reference_can_cancel_unpaid_hold_but_strangers_cannot(self):
        b = self.reserve(day=real_open_day(5), now=timezone.now())
        owner, stranger = Client(), Client()
        s = owner.session; s["booking_refs"] = [b.reference]; s.save()
        self.assertRedirects(stranger.get(reverse("bookings:cancel", args=[b.reference])), f"{reverse('bookings:lookup')}?ref={b.reference}")
        stranger.post(reverse("bookings:cancel", args=[b.reference]), {"reason": "x"}); b.refresh_from_db(); self.assertEqual(b.status, "RESERVED")
        self.assertContains(owner.get(reverse("bookings:cancel", args=[b.reference])), "Cancel my booking")
        owner.post(reverse("bookings:cancel", args=[b.reference]), {"reason": "x"}); b.refresh_from_db(); self.assertEqual(b.status, "CANCELLED")

    def test_change_request_page_end_to_end(self):
        d = real_open_day(6); b = self.reserve(day=d, user=self.ama, now=timezone.now()); record_staff_payment(b, self.admin, b.deposit_required, "CASH")
        d2 = real_open_day(8); c = Client(); c.login(username="ama@test.com", password=PW)
        r = c.post(reverse("bookings:change", args=[b.reference]), {"date": d2.isoformat(), "session": self.afternoon.pk, "message": "please"})
        self.assertRedirects(r, reverse("bookings:detail", args=[b.reference]))
        self.assertEqual(BookingChangeRequest.objects.get().requested_date, d2)
        self.assertContains(c.get(reverse("bookings:detail", args=[b.reference])), "request sent")

    def test_lookup_attaches_guest_booking_to_logged_in_account(self):
        b = self.reserve(day=real_open_day(5), now=timezone.now(), email="ama@test.com")
        self.assertIsNone(b.customer)
        c = Client(); c.login(username="ama@test.com", password=PW)
        c.post(reverse("bookings:lookup"), {"reference": b.reference, "contact": "ama@test.com"})
        b.refresh_from_db(); self.assertEqual(b.customer, self.ama)

    def test_account_dashboard_sections(self):
        real = self.reserve(day=real_open_day(6), user=self.ama, now=timezone.now(), email="ama@test.com")
        record_staff_payment(real, self.admin, real.deposit_required, "CASH")
        done = self.reserve(day=real_open_day(9), user=self.ama, now=timezone.now(), session=self.afternoon, email="ama@test.com")
        Booking.objects.filter(pk=done.pk).update(status="COMPLETED", date=timezone.localdate() - timedelta(days=3))
        c = Client(); c.login(username="ama@test.com", password=PW)
        r = c.get(reverse("accounts:account"))
        self.assertContains(r, real.reference); self.assertContains(r, "Leave a review"); self.assertContains(r, "Payment history")
        self.assertContains(r, "Outstanding balance across upcoming bookings")
        self.assertContains(r, self.ama.profile.referral_code); self.assertContains(r, "Loyalty points")
        self.assertEqual(Client().get(reverse("accounts:account")).status_code, 302)  # login required


class ReviewTests(P6Base):
    def completed(self, user=None):
        b = self.book(user=user, day=THU); complete_booking(b, self.admin, now=THU_AFTER); b.refresh_from_db(); return b

    def test_only_owner_of_completed_booking_reviews_once_and_needs_moderation(self):
        b = self.completed(); url = reverse("bookings:review", args=[b.reference])
        c = Client(); c.login(username="ama@test.com", password=PW)
        r = c.post(url, {"rating": "5", "comment": "Lovely braids, very neat."})
        self.assertRedirects(r, reverse("accounts:account"))
        rev = Review.objects.get(); self.assertFalse(rev.is_published)
        self.assertNotContains(Client().get(reverse("home")), "Lovely braids")
        rev.is_published = True; rev.save()
        self.assertContains(Client().get(reverse("home")), "Lovely braids")
        c.post(url, {"rating": "1", "comment": "Second review attempt!"}); self.assertEqual(Review.objects.count(), 1)

    def test_not_available_before_completion_or_to_others(self):
        b = self.book(day=MON); other = User.objects.create_user("o@test.com", PW)
        c = Client(); c.login(username="ama@test.com", password=PW)
        c.post(reverse("bookings:review", args=[b.reference]), {"rating": "5", "comment": "Too early to review"}); self.assertEqual(Review.objects.count(), 0)
        done = self.completed(); o = Client(); o.login(username="o@test.com", password=PW)
        s = o.session; s["booking_refs"] = [done.reference]; s.save()
        o.post(reverse("bookings:review", args=[done.reference]), {"rating": "5", "comment": "Not my booking at all"}); self.assertEqual(Review.objects.count(), 0)

    def test_validation_and_html_is_escaped(self):
        b = self.completed(); c = Client(); c.login(username="ama@test.com", password=PW); url = reverse("bookings:review", args=[b.reference])
        self.assertEqual(c.post(url, {"rating": "7", "comment": "Seven stars would be great"}).status_code, 200)
        self.assertEqual(c.post(url, {"rating": "5", "comment": "short"}).status_code, 200)
        c.post(url, {"rating": "5", "comment": "<script>alert(1)</script> nice"})
        Review.objects.update(is_published=True)
        self.assertNotContains(Client().get(reverse("home")), "<script>alert(1)</script>")


class LoyaltyTests(P6Base):
    def pay_full_and_complete(self, b):
        record_staff_payment(b, self.admin, b.balance_due, "CASH", now=NOW); b.refresh_from_db()
        complete_booking(b, self.admin, now=THU_AFTER if b.date == THU else LATER); b.refresh_from_db()

    def test_points_earned_once_on_completion_from_verified_money(self):
        b = self.book(day=THU)
        self.pay_full_and_complete(b)  # 450 paid -> 0.10 per GHS -> 45
        self.assertEqual(self.ama.profile.__class__.objects.get(user=self.ama).loyalty_balance, 45)
        from apps.marketing.loyalty import award_for_completed
        award_for_completed(b)  # calling again must not double-award
        self.assertEqual(LoyaltyTransaction.objects.filter(user=self.ama, reason="EARNED").count(), 1)
        self.assertEqual(self.ama.profile.__class__.objects.get(user=self.ama).loyalty_balance, 45)

    def test_referral_bonus_once_for_first_completed_booking_only(self):
        friend = User.objects.create_user("f@test.com", PW, first_name="Efua")
        friend.profile.referred_by = self.ama; friend.profile.save()
        b1 = self.book(user=friend, day=THU, email="f@test.com", phone="+233204444444"); self.pay_full_and_complete(b1)
        bal = lambda u: u.profile.__class__.objects.get(user=u).loyalty_balance
        self.assertEqual(bal(self.ama), 20)
        b2 = self.book(user=friend, day=FRI, email="f@test.com", phone="+233204444444"); self.pay_full_and_complete(b2)
        self.assertEqual(bal(self.ama), 20)  # not again
        self.assertEqual(LoyaltyTransaction.objects.filter(user=self.ama, reason="REFERRAL").count(), 1)

    def test_guest_bookings_earn_nothing(self):
        b = self.reserve(day=THU, user=None); record_staff_payment(b, self.admin, b.total_amount, "CASH", now=NOW)
        complete_booking(b, self.admin, now=THU_AFTER); self.assertEqual(LoyaltyTransaction.objects.count(), 0)

    def give(self, n):
        from apps.accounts.models import CustomerProfile
        CustomerProfile.objects.filter(user=self.ama).update(loyalty_balance=n)

    def bal(self):
        from apps.accounts.models import CustomerProfile
        return CustomerProfile.objects.get(user=self.ama).loyalty_balance

    def test_redeeming_points_discounts_price_and_deducts_balance(self):
        self.give(100)
        b = self.reserve(day=MON, user=self.ama, points=100)
        self.assertEqual((b.total_amount, b.discount, b.loyalty_points_used), (Decimal("350.00"), Decimal("100.00"), 100))
        self.assertEqual((b.deposit_required, self.bal()), (Decimal("105.00"), 0))
        self.assertEqual(LoyaltyTransaction.objects.get(reason="REDEEMED").points, -100)

    def test_points_cover_at_most_half_the_price(self):
        self.give(500)
        b = self.reserve(day=MON, user=self.ama, points=500)
        self.assertEqual((b.total_amount, b.loyalty_points_used, self.bal()), (Decimal("225.00"), 225, 275))

    def test_cannot_spend_more_than_balance_and_guests_cannot_spend(self):
        self.give(10)
        with self.assertRaisesMessage(BookingError, "that many"):
            self.reserve(day=MON, user=self.ama, points=50)
        g = self.reserve(day=FRI, user=None, points=50)
        self.assertEqual((g.total_amount, g.loyalty_points_used), (Decimal("450.00"), 0))

    def test_points_return_exactly_once_on_cancel_or_expiry(self):
        self.give(100)
        a = self.reserve(day=MON, user=self.ama, points=100)
        cancel_booking(a, self.admin, "x", now=NOW); self.assertEqual(self.bal(), 100)
        from apps.marketing.loyalty import refund
        refund(Booking.objects.get(pk=a.pk)); self.assertEqual(self.bal(), 100)  # idempotent
        b = self.reserve(day=FRI, user=self.ama, points=60); self.assertEqual(self.bal(), 40)
        expire_stale_holds(NOW + timedelta(hours=3)); self.assertEqual(self.bal(), 100)

    def test_checkout_page_applies_points(self):
        self.give(100); d = real_open_day(5); c = Client(); c.login(username="ama@test.com", password=PW)
        c.get(reverse("bookings:start"), {"service": self.service.slug}); c.post(reverse("bookings:location"), {"location": "SALON"})
        c.post(reverse("bookings:date"), {"date": d.isoformat()}); c.post(reverse("bookings:session"), {"session": "MORNING"})
        c.post(reverse("bookings:details"), {"name": "Ama M", "email": "ama@test.com", "phone": "0241234567"})
        r = c.post(reverse("bookings:summary"), {"action": "points", "points": "100"}, follow=True)
        self.assertContains(r, "Loyalty points (100)"); self.assertContains(r, "350.00")
        c.post(reverse("bookings:summary"), {"action": "confirm"})
        b = Booking.objects.get(); self.assertEqual((b.total_amount, b.loyalty_points_used, self.bal()), (Decimal("350.00"), 100, 0))
        self.assertContains(c.post(reverse("bookings:summary"), {"action": "points", "points": "999"}, follow=True), "")  # no crash after done
