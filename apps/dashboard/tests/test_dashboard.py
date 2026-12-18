from datetime import timedelta
from decimal import Decimal

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.bookings.models import Booking
from apps.bookings.tests.base import SeededMixin, real_open_day
from apps.catalog.models import Service, ServiceCategory
from apps.core.models import AuditLog, BusinessSettings
from apps.dashboard import stats
from apps.notifications.models import Notification
from apps.payments.services import record_staff_payment, submit_payment, verify_payment
from apps.scheduling.models import BookingSession, ScheduleBlock

PW = "Sturdy-pass-2931"
OWNER_ONLY = ["dashboard:settings", "dashboard:services", "dashboard:service_new", "dashboard:gallery", "dashboard:audit"]
STAFF_PAGES = ["dashboard:home", "dashboard:bookings", "dashboard:calendar", "dashboard:payments", "dashboard:customers", "dashboard:notifications"]


class DashBase(SeededMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.seed()
        cls.owner = User.objects.create_user("owner@test.com", PW, is_staff=True, is_superuser=True, first_name="Kitty")
        cls.staff = User.objects.create_user("staff@test.com", PW, is_staff=True, first_name="Aba")
        cls.cust = User.objects.create_user("cust@test.com", PW, first_name="Ama", last_name="Mensah")
        cls.day = real_open_day(4)

    def login(self, u):
        c = Client(); c.login(username=u.email, password=PW); return c

    def make(self, day=None, **kw):
        args = dict(day=day or self.day, now=timezone.now()); args.update(kw)
        return self.reserve(**args)

    def confirmed(self, **kw):
        b = self.make(**kw); record_staff_payment(b, self.owner, b.deposit_required, "CASH"); b.refresh_from_db(); return b


class AccessTests(DashBase):
    def test_every_page_requires_staff(self):
        for name in STAFF_PAGES + OWNER_ONLY:
            url = reverse(name)
            self.assertEqual(Client().get(url).status_code, 302, name)
            self.assertEqual(self.login(self.cust).get(url).status_code, 403, name)

    def test_staff_see_operational_pages_but_not_owner_pages(self):
        c = self.login(self.staff)
        for name in STAFF_PAGES:
            self.assertEqual(c.get(reverse(name)).status_code, 200, name)
        for name in OWNER_ONLY:
            self.assertEqual(c.get(reverse(name)).status_code, 403, name)

    def test_owner_sees_everything(self):
        c = self.login(self.owner)
        for name in STAFF_PAGES + OWNER_ONLY:
            self.assertEqual(c.get(reverse(name)).status_code, 200, name)

    def test_staff_cannot_post_settings_or_change_services(self):
        c = self.login(self.staff)
        s = Service.objects.first()
        self.assertEqual(c.post(reverse("dashboard:settings"), {"night_surcharge": "1"}).status_code, 403)
        self.assertEqual(c.post(reverse("dashboard:service_action", args=[s.pk]), {"action": "delete"}).status_code, 403)
        self.assertTrue(Service.objects.filter(pk=s.pk).exists())

    def test_group_membership_makes_owner(self):
        from django.contrib.auth.models import Group
        self.staff.groups.add(Group.objects.get(name="Owner"))
        self.assertEqual(self.login(User.objects.get(pk=self.staff.pk)).get(reverse("dashboard:settings")).status_code, 200)

    def test_staff_login_lands_on_dashboard(self):
        r = Client().post(reverse("accounts:login"), {"username": "staff@test.com", "password": PW})
        self.assertRedirects(r, reverse("dashboard:home"), fetch_redirect_response=False)
        r = Client().post(reverse("accounts:login"), {"username": "cust@test.com", "password": PW})
        self.assertRedirects(r, reverse("home"), fetch_redirect_response=False)


class OverviewTests(DashBase):
    def test_numbers_are_correct(self):
        a = self.confirmed()                                   # 135 paid of 450
        b = self.make(day=self.day + timedelta(days=1 if (self.day + timedelta(days=1)).weekday() != 6 else 2), email="b@test.com", phone="+233201111111")
        p = submit_payment(booking=b, method="MOMO", amount=b.deposit_required, reference="PEND000001", paid_at=timezone.now())
        o = stats.overview()
        self.assertEqual((o["confirmed"], o["to_verify"], o["pending"], o["cancelled"]), (1, 1, 1, 0))
        self.assertEqual(o["revenue"], Decimal("135.00"))
        self.assertEqual(o["outstanding"], Decimal("315.00"))
        self.assertEqual(o["total"], 2)
        verify_payment(p, self.owner)
        self.assertEqual(stats.overview()["revenue"], Decimal("270.00"))

    def test_expired_holds_do_not_inflate_totals_and_charts_render(self):
        b = self.make(); Booking.objects.filter(pk=b.pk).update(status="EXPIRED")
        self.assertEqual(stats.overview()["total"], 0)
        r = self.login(self.owner).get(reverse("dashboard:home"))
        self.assertContains(r, "<svg"); self.assertContains(r, "Outstanding balances")
        self.assertEqual(len(stats.bookings_per_day(30)), 30); self.assertEqual(len(stats.revenue_per_month(6)), 6)


class BookingManagementTests(DashBase):
    def test_filters_and_search(self):
        a = self.confirmed(); other = Service.objects.get(name="Silk Press")
        d2 = self.day + timedelta(days=1 if (self.day + timedelta(days=1)).weekday() != 6 else 2)
        b = self.make(day=d2, service=other, session=self.night, email="zed@test.com", phone="+233201111111", name="Zed Buyer")
        c = self.login(self.staff); url = reverse("dashboard:bookings")
        self.assertContains(c.get(url, {"q": "zed@test"}), b.reference); self.assertNotContains(c.get(url, {"q": "zed@test"}), a.reference)
        self.assertNotContains(c.get(url, {"status": "CONFIRMED"}), b.reference)
        self.assertContains(c.get(url, {"service": other.pk}), b.reference); self.assertNotContains(c.get(url, {"service": other.pk}), a.reference)
        self.assertContains(c.get(url, {"session": self.night.pk}), b.reference)
        self.assertNotContains(c.get(url, {"date_from": d2.isoformat()}), a.reference)
        self.assertContains(c.get(url, {"payment": "DEPOSIT"}), a.reference); self.assertNotContains(c.get(url, {"payment": "DEPOSIT"}), b.reference)
        self.assertContains(c.get(url, {"payment": "UNPAID"}), b.reference)

    def test_cancel_reschedule_notes_through_pages(self):
        b = self.confirmed(); c = self.login(self.staff); url = reverse("dashboard:booking", args=[b.reference])
        self.assertEqual(c.get(url).status_code, 200)
        d2 = self.day + timedelta(days=1 if (self.day + timedelta(days=1)).weekday() != 6 else 2)
        c.post(url, {"action": "reschedule", "date": d2.isoformat(), "session": self.afternoon.pk})
        b.refresh_from_db(); self.assertEqual((b.date, b.session), (d2, self.afternoon))
        c.post(url, {"action": "note", "internal_notes": "Prefers waist length"}); b.refresh_from_db()
        self.assertEqual(b.internal_notes, "Prefers waist length")
        self.assertContains(c.post(url, {"action": "cancel", "reason": ""}), "required")
        c.post(url, {"action": "cancel", "reason": "Customer asked"}); b.refresh_from_db()
        self.assertEqual(b.status, "CANCELLED")
        self.assertTrue(AuditLog.objects.filter(action="booking.cancel", actor=self.staff).exists())

    def test_reschedule_to_sunday_is_refused_with_message(self):
        b = self.confirmed(); sunday = self.day + timedelta(days=(6 - self.day.weekday()) % 7 or 7)
        r = self.login(self.staff).post(reverse("dashboard:booking", args=[b.reference]), {"action": "reschedule", "date": sunday.isoformat(), "session": self.morning.pk}, follow=True)
        self.assertContains(r, "not available"); b.refresh_from_db(); self.assertEqual(b.date, self.day)


class CalendarTests(DashBase):
    def test_views_render_with_bookings(self):
        b = self.confirmed(); c = self.login(self.staff)
        for v in ("month", "week", "day"):
            r = c.get(reverse("dashboard:calendar"), {"view": v, "date": self.day.isoformat()})
            self.assertEqual(r.status_code, 200); self.assertContains(r, "Ama" if v != "month" else "Ama")
        self.assertContains(c.get(reverse("dashboard:calendar"), {"view": "day", "date": self.day.isoformat()}), b.reference)

    def test_block_session_shows_to_customers_and_reopen_restores(self):
        c = self.login(self.staff); url = reverse("dashboard:calendar")
        c.post(url, {"action": "block", "date_from": self.day.isoformat(), "date_to": self.day.isoformat(), "session": self.night.pk, "reason": "Training"})
        blk = ScheduleBlock.objects.get(); self.assertEqual(blk.session, self.night)
        from apps.scheduling import availability as av
        self.assertEqual(av.slot_state(self.resource, self.day, self.night), av.BLOCKED)
        c.post(url, {"action": "reopen", "block_id": blk.pk})
        self.assertEqual(av.slot_state(self.resource, self.day, self.night), av.AVAILABLE)

    def test_block_over_confirmed_booking_is_refused(self):
        b = self.confirmed(); c = self.login(self.staff)
        r = c.post(reverse("dashboard:calendar"), {"action": "block", "date_from": self.day.isoformat(), "date_to": self.day.isoformat(), "session": ""}, follow=True)
        self.assertContains(r, "Resolve these bookings first"); self.assertContains(r, b.reference)
        self.assertEqual(ScheduleBlock.objects.count(), 0)

    def test_block_date_range_whole_days(self):
        end = self.day + timedelta(days=3)
        self.login(self.staff).post(reverse("dashboard:calendar"), {"action": "block", "date_from": self.day.isoformat(), "date_to": end.isoformat(), "session": "", "reason": "Vacation"})
        blk = ScheduleBlock.objects.get(); self.assertEqual((blk.date_from, blk.date_to, blk.session, blk.reason), (self.day, end, None, "Vacation"))


class SettingsTests(DashBase):
    def form_data(self, **over):
        s = BusinessSettings.load()
        d = {f: getattr(s, f) for f in ["night_surcharge", "home_service_surcharge", "deposit_mode", "deposit_value", "reservation_minutes",
             "cancellation_hours", "reschedule_hours", "reminder_hours_first", "reminder_hours_second", "max_booking_days_ahead",
             "momo_network", "momo_number", "momo_account_name", "bank_name", "bank_account_number", "bank_account_name",
             "payment_instructions", "business_name", "tagline", "phone", "whatsapp_number", "email", "address", "google_maps_url",
             "instagram_url", "facebook_url", "tiktok_url", "snapchat_url", "loyalty_points_per_ghs", "loyalty_point_value_ghs", "referral_bonus_points"]}
        for day in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday"):
            if getattr(s, f"open_{day}"):
                d[f"open_{day}"] = "on"
        sess = list(BookingSession.objects.order_by("sort_order"))
        d.update({"form-TOTAL_FORMS": "3", "form-INITIAL_FORMS": "3", "form-MIN_NUM_FORMS": "0", "form-MAX_NUM_FORMS": "1000"})
        for i, x in enumerate(sess):
            d[f"form-{i}-id"] = x.pk; d[f"form-{i}-start_time"] = x.start_time.strftime("%H:%M")
        d.update(over); return {k: ("" if v is None else v) for k, v in d.items()}

    def test_owner_changes_pricing_and_it_applies_to_new_bookings_only(self):
        old = self.make()
        r = self.login(self.owner).post(reverse("dashboard:settings"), self.form_data(night_surcharge="55", home_service_surcharge="70", deposit_value="50"))
        self.assertRedirects(r, reverse("dashboard:settings"))
        s = BusinessSettings.load(); self.assertEqual((s.night_surcharge, s.home_service_surcharge, s.deposit_value), (55, 70, 50))
        new = self.reserve(day=self.day + timedelta(days=1 if (self.day + timedelta(days=1)).weekday() != 6 else 2), session=self.night, location="HOME",
                           home={"address": "x", "area": "y"}, email="n@test.com", phone="+233203333333", now=timezone.now())
        self.assertEqual((new.total_amount, new.deposit_required), (Decimal("575.00"), Decimal("287.50")))
        old.refresh_from_db(); self.assertEqual(old.total_amount, Decimal("450.00"))
        log = AuditLog.objects.get(action="settings.update"); self.assertIn("55", str(log.after))

    def test_validation(self):
        c = self.login(self.owner)
        r = c.post(reverse("dashboard:settings"), self.form_data(deposit_value="150")); self.assertEqual(r.status_code, 200)
        self.assertEqual(BusinessSettings.load().deposit_value, Decimal("30.00"))
        r = c.post(reverse("dashboard:settings"), self.form_data(reminder_hours_second="48")); self.assertContains(r, "closer to the appointment")
        r = c.post(reverse("dashboard:settings"), self.form_data(reservation_minutes="3")); self.assertContains(r, "at least 10")

    def test_session_times_editable_and_ordered(self):
        c = self.login(self.owner)
        c.post(reverse("dashboard:settings"), self.form_data(**{"form-0-start_time": "07:30"}))
        self.assertEqual(BookingSession.objects.get(code="MORNING").start_time.strftime("%H:%M"), "07:30")
        r = c.post(reverse("dashboard:settings"), self.form_data(**{"form-0-start_time": "18:00"}))
        self.assertContains(r, "must start in order")

    def test_closing_a_weekday_blocks_it_and_sunday_cannot_be_opened(self):
        d = self.form_data(); d.pop("open_saturday", None)
        self.login(self.owner).post(reverse("dashboard:settings"), d)
        self.assertFalse(BusinessSettings.load().is_open_weekday(5)); self.assertFalse(BusinessSettings.load().is_open_weekday(6))
        self.assertNotIn("open_sunday", self.login(self.owner).get(reverse("dashboard:settings")).content.decode())


class ServiceAndCustomerTests(DashBase):
    def test_service_crud_and_protection(self):
        c = self.login(self.owner); cat = ServiceCategory.objects.first()
        r = c.post(reverse("dashboard:service_new"), {"category": cat.pk, "name": "Plaiting Test", "price": "120", "duration_minutes": "90", "description": "x", "is_active": "on"})
        s = Service.objects.get(name="Plaiting Test"); self.assertRedirects(r, reverse("dashboard:services"))
        c.post(reverse("dashboard:service_edit", args=[s.pk]), {"category": cat.pk, "name": "Plaiting Test", "price": "140", "duration_minutes": "90", "is_active": "on"})
        s.refresh_from_db(); self.assertEqual(s.price, 140)
        c.post(reverse("dashboard:service_action", args=[s.pk]), {"action": "toggle"}); s.refresh_from_db(); self.assertFalse(s.is_active)
        self.assertNotContains(self.client.get(reverse("catalog:list")), "Plaiting Test")
        c.post(reverse("dashboard:service_action", args=[s.pk]), {"action": "delete"}); self.assertFalse(Service.objects.filter(pk=s.pk).exists())
        used = self.confirmed().service
        c.post(reverse("dashboard:service_action", args=[used.pk]), {"action": "delete"}); self.assertTrue(Service.objects.filter(pk=used.pk).exists())

    def test_service_image_upload_is_validated_and_reencoded(self):
        import io
        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image
        buf = io.BytesIO(); Image.new("RGB", (80, 60), "red").save(buf, "PNG"); cat = ServiceCategory.objects.first(); c = self.login(self.owner)
        base = {"category": cat.pk, "name": "Pic", "price": "10", "duration_minutes": "30", "is_active": "on"}
        r = c.post(reverse("dashboard:service_new"), {**base, "image": SimpleUploadedFile("a.png", b"not an image", content_type="image/png")}); self.assertEqual(r.status_code, 200)
        c.post(reverse("dashboard:service_new"), {**base, "image": SimpleUploadedFile("a.png", buf.getvalue(), content_type="image/png")})
        self.assertTrue(Service.objects.get(name="Pic").image.name.endswith(".jpg"))
        Service.objects.get(name="Pic").image.delete()

    def test_customers_list_repeat_detail_and_edit(self):
        for i in range(2):
            d = self.day + timedelta(days=i if (self.day + timedelta(days=i)).weekday() != 6 else i + 1)
            b = self.make(day=d, session=[self.morning, self.afternoon][i], email=f"x{i}@t.com", phone=f"+23320000000{i}")
            Booking.objects.filter(pk=b.pk).update(customer=self.cust, status="CONFIRMED")
        c = self.login(self.staff)
        self.assertContains(c.get(reverse("dashboard:customers"), {"repeat": "1"}), "cust@test.com")
        self.assertNotContains(c.get(reverse("dashboard:customers"), {"q": "nobody"}), "cust@test.com")
        url = reverse("dashboard:customer", args=[self.cust.pk]); self.assertContains(c.get(url), "Repeat customer")
        c.post(url, {"first_name": "Ama", "last_name": "Boateng", "phone": "0201112222", "area": "Madina", "address": "1 St"})
        self.cust.refresh_from_db(); self.assertEqual((self.cust.last_name, self.cust.profile.phone), ("Boateng", "+233201112222"))
        self.assertEqual(c.get(reverse("dashboard:customer", args=[self.staff.pk])).status_code, 404)  # staff are not customers


class NotificationPageTests(DashBase):
    def test_bell_counts_and_mark_read(self):
        self.make()
        c = self.login(self.staff)
        r = c.get(reverse("dashboard:home")); self.assertEqual(r.context["dash_unread"], 1)
        self.assertContains(c.get(reverse("dashboard:notifications")), "New booking")
        c.post(reverse("dashboard:notifications"), {"action": "all"})
        self.assertEqual(c.get(reverse("dashboard:home")).context["dash_unread"], 0)
        self.assertEqual(Notification.objects.filter(audience="ADMIN", channel="IN_APP", read_at__isnull=False).count(), 1)

    def test_audit_log_page_filters(self):
        self.confirmed()
        c = self.login(self.owner)
        self.assertContains(c.get(reverse("dashboard:audit"), {"action": "payment"}), "payment.record")
        self.assertContains(c.get(reverse("dashboard:audit"), {"action": "settings"}), "Nothing logged")
