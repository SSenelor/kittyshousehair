from datetime import timedelta
from decimal import Decimal

from django.core import mail
from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import User
from apps.bookings.models import Booking
from apps.bookings.scheduled import run_all, send_expiry_warnings, send_reminders
from apps.bookings.services import (BookingError, SlotUnavailable, cancel_booking, complete_booking, confirm_booking,
                                    reschedule_booking)
from apps.marketing.models import Promotion
from apps.payments.services import record_staff_payment, verify_payment, submit_payment
from apps.scheduling.models import ScheduleBlock
from apps.scheduling.services import BlockConflict, BlockError, create_block, reopen

from .base import FRI, MON, NOW, SAT, SUN, THU, WED, SeededMixin, real_open_day


class AdminActionTests(SeededMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.seed()
        cls.admin = User.objects.create_user("boss@test.com", "Sturdy-pass-2931", is_staff=True)

    def confirmed(self, **kw):
        b = self.reserve(**kw)
        record_staff_payment(b, self.admin, b.deposit_required, "CASH", now=NOW)
        b.refresh_from_db(); self.assertEqual(b.status, "CONFIRMED")
        return b

    # --- cancel ------------------------------------------------------------
    def test_cancel_requires_reason_releases_slot_and_notifies(self):
        b = self.confirmed()
        with self.assertRaisesMessage(BookingError, "reason"):
            cancel_booking(b, self.admin, " ")
        with self.captureOnCommitCallbacks(execute=True):
            cancel_booking(b, self.admin, "Stylist unwell", now=NOW)
        b.refresh_from_db()
        self.assertEqual((b.status, b.cancellation_reason), ("CANCELLED", "Stylist unwell"))
        self.assertIsNotNone(b.cancelled_at)
        self.assertTrue(any("cancelled" in m.subject.lower() and "paid GH₵" in m.body for m in mail.outbox))
        self.reserve(email="b@test.com", phone="+233201111111")  # slot is free again

    def test_cancel_releases_promo_use_and_cannot_repeat(self):
        promo = Promotion.objects.create(code="TEN", kind="PERCENT", value=10, max_uses=3)
        from .base import real_open_day
        b = self.reserve(promo_code="TEN", day=real_open_day(4), now=timezone.now())
        cancel_booking(b, self.admin, "Customer asked")
        promo.refresh_from_db(); self.assertEqual(promo.times_used, 0)
        with self.assertRaises(BookingError):
            cancel_booking(b, self.admin, "again")

    # --- reschedule --------------------------------------------------------
    def test_reschedule_moves_booking_and_frees_old_slot(self):
        b = self.confirmed()
        reschedule_booking(b, self.admin, FRI, self.afternoon, now=NOW)
        b.refresh_from_db()
        self.assertEqual((b.date, b.session), (FRI, self.afternoon))
        self.reserve(email="b@test.com", phone="+233201111111")  # old THU morning is free
        self.assertEqual(b.total_amount, Decimal("450.00"))

    def test_reschedule_to_taken_blocked_or_closed_slot_is_refused(self):
        b = self.confirmed()
        self.reserve(day=FRI, session=self.afternoon, email="b@test.com", phone="+233201111111")
        with self.assertRaises(SlotUnavailable):
            reschedule_booking(b, self.admin, FRI, self.afternoon, now=NOW)
        ScheduleBlock.objects.create(date_from=SAT, date_to=SAT)
        with self.assertRaises(SlotUnavailable):
            reschedule_booking(b, self.admin, SAT, self.morning, now=NOW)
        with self.assertRaises(SlotUnavailable):
            reschedule_booking(b, self.admin, SUN, self.morning, now=NOW)
        with self.assertRaises(BookingError):
            reschedule_booking(b, self.admin, THU, self.morning, now=NOW)  # same slot

    def test_reschedule_to_night_adds_surcharge_and_back_removes_it(self):
        b = self.confirmed()
        reschedule_booking(b, self.admin, THU, self.night, now=NOW); b.refresh_from_db()
        self.assertEqual((b.night_surcharge, b.total_amount), (Decimal("30.00"), Decimal("480.00")))
        reschedule_booking(b, self.admin, THU, self.morning, now=NOW); b.refresh_from_db()
        self.assertEqual((b.night_surcharge, b.total_amount), (Decimal("0.00"), Decimal("450.00")))

    def test_reschedule_resets_reminders(self):
        b = self.confirmed(); Booking.objects.filter(pk=b.pk).update(reminder_first_sent=True)
        b.refresh_from_db(); reschedule_booking(b, self.admin, FRI, self.morning, now=NOW); b.refresh_from_db()
        self.assertFalse(b.reminder_first_sent)

    def test_cannot_reschedule_cancelled_booking(self):
        b = self.reserve(); cancel_booking(b, self.admin, "x")
        with self.assertRaises(BookingError):
            reschedule_booking(b, self.admin, FRI, self.morning, now=NOW)

    # --- confirm / complete ------------------------------------------------
    def test_manual_confirm_needs_verified_deposit(self):
        b = self.reserve()
        with self.assertRaisesMessage(BookingError, "deposit"):
            confirm_booking(b, self.admin)

    def test_complete_only_when_confirmed_and_date_reached(self):
        b = self.confirmed()
        with self.assertRaisesMessage(BookingError, "not happened"):
            complete_booking(b, self.admin, now=NOW)
        complete_booking(b, self.admin, now=NOW + timedelta(days=1, hours=12)); b.refresh_from_db()
        self.assertEqual(b.status, "COMPLETED")
        with self.assertRaises(BookingError):
            cancel_booking(b, self.admin, "late")

    # --- blocking ----------------------------------------------------------
    def test_cannot_block_slot_with_confirmed_booking_until_resolved(self):
        b = self.confirmed()
        with self.assertRaises(BlockConflict) as cm:
            create_block(self.admin, THU, THU, session=self.morning, now=NOW)
        self.assertIn(b.reference, str(cm.exception))
        with self.assertRaises(BlockConflict):
            create_block(self.admin, WED, FRI, now=NOW)  # whole-day range containing it
        create_block(self.admin, THU, THU, session=self.night, now=NOW)  # other session is fine
        cancel_booking(b, self.admin, "moving")
        create_block(self.admin, THU, THU, session=self.morning, now=NOW)

    def test_pending_and_active_holds_also_conflict_but_lapsed_holds_do_not(self):
        self.reserve(day=FRI)
        with self.assertRaises(BlockConflict):
            create_block(self.admin, FRI, FRI, now=NOW)
        create_block(self.admin, FRI, FRI, now=NOW + timedelta(minutes=61))  # hold lapsed

    def test_block_validation(self):
        with self.assertRaises(BlockError):
            create_block(self.admin, FRI, THU, now=NOW)
        with self.assertRaises(BlockError):
            create_block(self.admin, WED - timedelta(days=5), WED - timedelta(days=2), now=NOW)

    def test_reopen_whole_block_and_split_range(self):
        blk = create_block(self.admin, THU, MON, reason="Holiday", now=NOW)
        reopen(self.admin, blk, FRI, FRI)
        ranges = sorted(ScheduleBlock.objects.values_list("date_from", "date_to"))
        self.assertEqual(ranges, [(THU, THU), (SAT, MON)])
        from apps.scheduling import availability as av
        self.assertEqual(av.build_schedule(self.resource, FRI, FRI, NOW)[FRI].status, av.DAY_AVAILABLE)
        for blk in ScheduleBlock.objects.all():
            reopen(self.admin, blk)
        self.assertEqual(ScheduleBlock.objects.count(), 0)

    def test_blocking_immediately_stops_new_bookings(self):
        create_block(self.admin, THU, THU, session=self.morning, now=NOW)
        with self.assertRaises(SlotUnavailable):
            self.reserve()


class ScheduledTaskTests(SeededMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.seed()
        cls.admin = User.objects.create_user("boss@test.com", "Sturdy-pass-2931", is_staff=True)

    def confirmed(self, **kw):
        b = self.reserve(**kw); record_staff_payment(b, self.admin, b.deposit_required, "CASH", now=NOW); b.refresh_from_db(); return b

    def test_expiry_warning_sent_once_ten_minutes_before(self):
        b = self.reserve()  # holds until NOW+60m
        self.assertEqual(send_expiry_warnings(NOW + timedelta(minutes=30)), 0)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(send_expiry_warnings(NOW + timedelta(minutes=52)), 1)
        self.assertEqual(send_expiry_warnings(NOW + timedelta(minutes=55)), 0)
        self.assertTrue(b.notifications.filter(event="HOLD_EXPIRING", audience="ADMIN").exists())
        self.assertTrue(any("expires soon" in m.subject for m in mail.outbox))

    def test_reminder_flow_with_fixed_times(self):
        b = self.confirmed(day=SAT)   # SAT 08:00
        before = NOW + timedelta(days=2)          # Fri 09:00 = 23h before
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(send_reminders(before), 1)
        self.assertEqual(send_reminders(before + timedelta(hours=1)), 0)   # not twice
        late = NOW + timedelta(days=2, hours=21)  # Sat 06:00 = 2h before
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(send_reminders(late), 1)
        self.assertEqual(send_reminders(late + timedelta(minutes=30)), 0)
        bodies = " ".join(m.body for m in mail.outbox if "appointment" in m.subject.lower())
        self.assertIn("Balance due at your appointment: GH₵ 315.00", bodies)
        self.assertEqual(b.notifications.filter(event="REMINDER").count(), 2)

    def test_late_booking_skips_long_reminder_but_gets_short_one(self):
        b = self.confirmed(day=SAT)
        late = NOW + timedelta(days=2, hours=21)
        self.assertEqual(send_reminders(late), 1)  # only the short reminder
        self.assertEqual(b.notifications.filter(event="REMINDER").count(), 1)

    def test_reminders_only_for_confirmed(self):
        self.reserve(day=SAT)
        self.assertEqual(send_reminders(NOW + timedelta(days=2, hours=21)), 0)

    def test_run_all_expires_lapsed_holds(self):
        b = self.reserve(now=timezone.now() - timedelta(hours=3), day=real_open_day(4))
        self.assertEqual(run_all()["expired"], 1)
