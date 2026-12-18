import threading
from datetime import timedelta
from decimal import Decimal

from django.core import mail
from django.core.management import call_command
from django.db import connection
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from apps.bookings.models import Booking
from apps.bookings.services import BookingError, SlotUnavailable, create_reservation, expire_stale_holds
from apps.marketing.models import Promotion
from apps.scheduling import availability as av
from apps.scheduling.models import ScheduleBlock

from .base import FRI, MON, NOW, SAT, SUN, THU, WED, SeededMixin, real_open_day


class AvailabilityRuleTests(SeededMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.seed()

    def day(self, d):
        return av.build_schedule(self.resource, d, d, NOW)[d]

    def test_sunday_is_closed(self):
        self.assertEqual(self.day(SUN).status, av.DAY_CLOSED)
        with self.assertRaisesMessage(SlotUnavailable, "closed"):
            self.reserve(day=SUN)

    def test_sunday_closed_even_if_owner_tries_to_open_it(self):
        self.biz.open_saturday = False; self.biz.save()
        self.assertEqual(self.day(SAT).status, av.DAY_CLOSED)  # owner can close other days
        self.assertEqual(self.day(SUN).status, av.DAY_CLOSED)  # but Sunday cannot be opened

    def test_past_dates_rejected(self):
        self.assertEqual(self.day(WED - timedelta(days=1)).status, av.DAY_PAST)
        with self.assertRaisesMessage(SlotUnavailable, "passed"):
            self.reserve(day=WED - timedelta(days=1))

    def test_session_that_already_started_today_is_rejected(self):
        # NOW is 09:00 on WED: morning (08:00) has started, afternoon and night have not.
        self.assertEqual(self.day(WED).sessions, {"MORNING": av.PAST, "AFTERNOON": av.AVAILABLE, "NIGHT": av.AVAILABLE})
        with self.assertRaises(SlotUnavailable):
            self.reserve(day=WED, session=self.morning)
        self.reserve(day=WED, session=self.afternoon)

    def test_too_far_ahead_rejected(self):
        far = NOW.date() + timedelta(days=self.biz.max_booking_days_ahead + 3)
        while far.weekday() == 6:
            far += timedelta(days=1)
        with self.assertRaises(SlotUnavailable):
            self.reserve(day=far)

    def test_blocked_session_only_blocks_that_session(self):
        ScheduleBlock.objects.create(date_from=THU, date_to=THU, session=self.afternoon, reason="Training")
        self.assertEqual(self.day(THU).sessions["AFTERNOON"], av.BLOCKED)
        with self.assertRaises(SlotUnavailable):
            self.reserve(day=THU, session=self.afternoon)
        self.reserve(day=THU, session=self.morning)

    def test_whole_day_and_range_blocks(self):
        ScheduleBlock.objects.create(date_from=THU, date_to=FRI, reason="Holiday")
        for d in (THU, FRI):
            self.assertEqual(self.day(d).status, av.DAY_BLOCKED)
            with self.assertRaises(SlotUnavailable):
                self.reserve(day=d)
        self.assertEqual(self.day(SAT).status, av.DAY_AVAILABLE)

    def test_reopening_a_block_makes_slot_bookable_again(self):
        b = ScheduleBlock.objects.create(date_from=THU, date_to=THU, session=self.night)
        with self.assertRaises(SlotUnavailable):
            self.reserve(day=THU, session=self.night)
        b.delete()
        self.reserve(day=THU, session=self.night)

    def test_day_is_full_when_every_session_is_taken(self):
        for i, s in enumerate((self.morning, self.afternoon, self.night)):
            self.reserve(day=FRI, session=s, email=f"p{i}@test.com", phone=f"+23324000000{i}")
        self.assertEqual(self.day(FRI).status, av.DAY_FULL)


class ReservationEngineTests(SeededMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.seed()

    def test_reservation_snapshots_price_and_sets_hold(self):
        b = self.reserve(session=self.night, location="HOME", home={"address": "1 Test St", "area": "Madina"})
        self.assertEqual((b.status, b.total_amount, b.deposit_required), ("RESERVED", Decimal("530.00"), Decimal("159.00")))
        self.assertEqual(b.reserved_until, NOW + timedelta(minutes=60))
        self.assertTrue(b.reference.startswith("KH-"))
        self.biz.night_surcharge = Decimal("99"); self.biz.save()  # later changes must not alter it
        b.refresh_from_db()
        self.assertEqual(b.total_amount, Decimal("530.00"))

    def test_home_service_requires_address_and_area(self):
        with self.assertRaises(BookingError):
            self.reserve(location="HOME", home={"address": "", "area": ""})

    def test_second_customer_cannot_take_held_slot(self):
        self.reserve()
        with self.assertRaisesMessage(SlotUnavailable, "taken"):
            self.reserve(email="b@test.com", phone="+233201111111")
        self.assertEqual(Booking.objects.filter(date=THU, session=self.morning, status="RESERVED").count(), 1)

    def test_confirmed_slot_cannot_be_rebooked(self):
        b = self.reserve(); b.status = "CONFIRMED"; b.save()
        with self.assertRaises(SlotUnavailable):
            self.reserve(email="b@test.com", phone="+233201111111", now=NOW + timedelta(days=0, hours=5))

    def test_expired_hold_releases_slot_for_next_customer(self):
        first = self.reserve()
        later = NOW + timedelta(minutes=61)
        second = self.reserve(email="b@test.com", phone="+233201111111", now=later)
        first.refresh_from_db()
        self.assertEqual((first.status, second.status), ("EXPIRED", "RESERVED"))

    def test_hold_still_valid_just_before_expiry(self):
        self.reserve()
        with self.assertRaises(SlotUnavailable):
            self.reserve(email="b@test.com", phone="+233201111111", now=NOW + timedelta(minutes=59))

    def test_pending_verification_never_expires(self):
        b = self.reserve(); b.status = "PENDING_VERIFICATION"; b.save()
        self.assertEqual(expire_stale_holds(NOW + timedelta(days=2)), 0)
        with self.assertRaises(SlotUnavailable):
            self.reserve(email="b@test.com", phone="+233201111111", now=NOW + timedelta(hours=3))

    def test_cancelled_booking_frees_slot(self):
        b = self.reserve(); b.status = "CANCELLED"; b.save()
        self.reserve(email="b@test.com", phone="+233201111111")

    def test_sweeper_command_expires_lapsed_holds_and_releases_promo(self):
        promo = Promotion.objects.create(code="TEN", kind="PERCENT", value=10, max_uses=5)
        b = self.reserve(promo_code="ten", day=real_open_day(4), now=timezone.now())
        promo.refresh_from_db(); self.assertEqual(promo.times_used, 1)
        Booking.objects.filter(pk=b.pk).update(reserved_until=timezone.now() - timedelta(minutes=1))
        call_command("expire_bookings", verbosity=0)
        b.refresh_from_db(); promo.refresh_from_db()
        self.assertEqual((b.status, promo.times_used), ("EXPIRED", 0))

    def test_unknown_promo_code_rejected(self):
        with self.assertRaises(BookingError):
            self.reserve(promo_code="NOPE")

    def test_inactive_service_cannot_be_booked(self):
        self.service.is_active = False; self.service.save()
        with self.assertRaises(BookingError):
            self.reserve()

    def test_unpaid_hold_cap_per_customer(self):
        for d in (THU, FRI, SAT):
            self.reserve(day=d)
        with self.assertRaisesMessage(BookingError, "several unpaid"):
            self.reserve(day=MON)

    def test_notifications_are_recorded_and_emailed(self):
        with self.captureOnCommitCallbacks(execute=True):
            b = self.reserve()
        subjects = [m.subject for m in mail.outbox]
        self.assertTrue(any(b.reference in s for s in subjects))
        self.assertEqual(b.notifications.filter(audience="CUSTOMER").count(), 1)
        self.assertEqual(b.notifications.filter(audience="ADMIN", channel="IN_APP").count(), 1)
        self.assertIn(b.reference, mail.outbox[0].body)


class ConcurrencyTests(TransactionTestCase):
    """Real threads, real transactions: exactly one customer can win a slot."""

    def setUp(self):
        call_command("seed_demo", "--no-sample-bookings", verbosity=0)

    def test_simultaneous_bookings_for_same_slot_only_one_succeeds(self):
        from apps.catalog.models import Service
        from apps.scheduling.models import BookingSession
        service = Service.objects.first()
        session = BookingSession.objects.get(code="AFTERNOON")
        day = real_open_day(5)
        n = 8
        barrier = threading.Barrier(n)
        results, lock = [], threading.Lock()

        def worker(i):
            try:
                barrier.wait(timeout=10)
                create_reservation(service=service, session=session, day=day, location="SALON", name=f"P{i} Test",
                                   email=f"p{i}@test.com", phone=f"+2332400000{i:02d}")
                out = "ok"
            except SlotUnavailable:
                out = "taken"
            except Exception as exc:  # e.g. a transient SQLite lock: must still never double-book
                out = f"error:{type(exc).__name__}"
            finally:
                connection.close()
            with lock:
                results.append(out)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
        [t.start() for t in threads]; [t.join(30) for t in threads]
        self.assertEqual(len(results), n)
        self.assertEqual(results.count("ok"), 1, results)
        self.assertEqual(results.count("taken"), n - 1, results)  # losers get a clean message, not an error
        self.assertEqual(Booking.objects.filter(date=day, session=session, status="RESERVED").count(), 1)

    def test_database_constraint_is_the_last_line_of_defence(self):
        from django.db import IntegrityError, transaction
        from apps.catalog.models import Service
        from apps.scheduling.models import BookingSession, Resource
        s, ses, r, day = Service.objects.first(), BookingSession.objects.get(code="NIGHT"), Resource.objects.first(), real_open_day(6)
        kw = dict(customer_name="A", customer_email="a@test.com", customer_phone="+233240000000", service=s, resource=r,
                  session=ses, date=day, base_price=1, total_amount=1, deposit_required=0)
        Booking.objects.create(status="CONFIRMED", **kw)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Booking.objects.create(status="RESERVED", **kw)  # bypasses the engine entirely
