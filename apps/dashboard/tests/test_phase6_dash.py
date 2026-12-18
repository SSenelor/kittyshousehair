import csv
import io
from datetime import timedelta
from decimal import Decimal

from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.bookings import changes
from apps.bookings.models import Booking
from apps.bookings.services import cancel_booking, complete_booking
from apps.catalog.models import Service
from apps.core.models import AuditLog
from apps.marketing.models import Promotion, Review
from apps.payments.services import record_staff_payment

from apps.bookings.tests.base import FRI, MON, NOW, THU, real_open_day
from .test_dashboard import DashBase, PW


class RequestsAndReviewsTests(DashBase):
    def test_requests_queue_approve_and_decline_through_pages(self):
        from apps.bookings.models import BookingChangeRequest as R
        a = self.confirmed(day=real_open_day(10)); b = self.confirmed(day=real_open_day(12), email="b@test.com", phone="+233201111111")
        ra = R.objects.create(booking=a, kind="RESCHEDULE", requested_date=real_open_day(14), requested_session=self.afternoon, message="x")
        rb = R.objects.create(booking=b, kind="CANCEL", message="no")
        staff = self.login(self.staff)
        self.assertContains(staff.get(reverse("dashboard:requests")), a.reference)
        self.assertContains(staff.post(reverse("dashboard:requests"), {"id": rb.pk, "decision": "decline", "response": ""}, follow=True), "why")
        staff.post(reverse("dashboard:requests"), {"id": rb.pk, "decision": "decline", "response": "Policy applies"})
        staff.post(reverse("dashboard:requests"), {"id": ra.pk, "decision": "approve"})
        ra.refresh_from_db(); rb.refresh_from_db(); a.refresh_from_db()
        self.assertEqual((ra.state, rb.state, ra.handled_by), ("APPROVED", "DECLINED", self.staff))
        self.assertEqual((a.date, a.session), (real_open_day(14), self.afternoon))

    def test_customers_cannot_open_request_queue(self):
        self.assertEqual(self.login(self.cust).get(reverse("dashboard:requests")).status_code, 403)

    def test_review_moderation(self):
        b = self.confirmed(day=THU, now=NOW); Booking.objects.filter(pk=b.pk).update(customer=self.cust)
        complete_booking(b, self.owner, now=NOW + timedelta(days=1, hours=1)); b.refresh_from_db()
        rv = Review.objects.create(booking=b, user=self.cust, rating=4, comment="Great work, thank you")
        staff = self.login(self.staff)
        self.assertContains(staff.get(reverse("dashboard:reviews")), "Great work")
        staff.post(reverse("dashboard:reviews"), {"id": rv.pk, "action": "publish"}); rv.refresh_from_db(); self.assertTrue(rv.is_published)
        self.assertContains(Client().get(reverse("home")), "Great work")
        staff.post(reverse("dashboard:reviews"), {"id": rv.pk, "action": "unpublish"})
        self.assertNotContains(Client().get(reverse("home")), "Great work")
        staff.post(reverse("dashboard:reviews"), {"id": rv.pk, "action": "delete"}); self.assertEqual(Review.objects.count(), 0)


class PromotionTests(DashBase):
    def test_owner_manages_promotions_and_staff_cannot(self):
        self.assertEqual(self.login(self.staff).get(reverse("dashboard:promotions")).status_code, 403)
        c = self.login(self.owner)
        base = {"code": "eid20", "description": "Eid offer", "kind": "PERCENT", "value": "20", "min_total": "0", "starts_at": "2030-01-01T00:00", "is_active": "on"}
        r = c.post(reverse("dashboard:promotion_new"), base); self.assertRedirects(r, reverse("dashboard:promotions"))
        p = Promotion.objects.get(); self.assertEqual(p.code, "EID20")
        self.assertEqual(c.post(reverse("dashboard:promotion_new"), base).status_code, 200)  # duplicate code
        self.assertContains(c.post(reverse("dashboard:promotion_new"), {**base, "code": "BIG", "value": "100"}), "below 100")
        self.assertContains(c.post(reverse("dashboard:promotion_new"), {**base, "code": "BAD", "ends_at": "2029-01-01T00:00"}), "after the start")
        c.post(reverse("dashboard:promotions"), {"id": p.pk, "action": "toggle"}); p.refresh_from_db(); self.assertFalse(p.is_active)

    def test_used_promotion_cannot_be_deleted(self):
        p = Promotion.objects.create(code="USED", kind="FIXED", value=10)
        self.reserve(day=real_open_day(4), promo_code="USED", now=timezone.now())
        self.login(self.owner).post(reverse("dashboard:promotions"), {"id": p.pk, "action": "delete"})
        self.assertTrue(Promotion.objects.filter(pk=p.pk).exists())
        q = Promotion.objects.create(code="FRESH", kind="FIXED", value=5)
        self.login(self.owner).post(reverse("dashboard:promotions"), {"id": q.pk, "action": "delete"}); self.assertFalse(Promotion.objects.filter(pk=q.pk).exists())


class ReportTests(DashBase):
    def test_numbers(self):
        from apps.dashboard import reports
        today = timezone.localdate()
        a = self.confirmed(); b = self.confirmed(day=self.day + timedelta(days=1 if (self.day + timedelta(days=1)).weekday() != 6 else 2), email="b@test.com", phone="+233201111111",
                                                 service=Service.objects.get(name="Silk Press"), session=self.night)
        c = self.make(day=self.day + timedelta(days=3 if (self.day + timedelta(days=3)).weekday() != 6 else 4), email="c@test.com", phone="+233202222222", location="HOME", home={"address": "x", "area": "y"})
        cancel_booking(c, self.owner, "no")
        d = reports.build(today, today + timedelta(days=30))
        self.assertEqual(d["revenue"], a.deposit_required + b.deposit_required)
        names = {r["service__name"]: r["n"] for r in d["popular"]}; self.assertEqual(names, {"Knotless Braids (Medium)": 1, "Silk Press": 1})
        self.assertEqual(d["profitable"][0]["booking__service__name"], "Knotless Braids (Medium)")  # 135 vs 75
        self.assertEqual((d["cancelled"], d["considered"], d["cancel_rate"]), (1, 3, 33.3))
        self.assertEqual(d["sessions"], {"Morning Service": 1, "Night Service": 1})
        self.assertEqual(d["locations"], {"SALON": 2})
        self.assertEqual((d["customers"], d["repeat"]), (2, 0))

    def test_repeat_rate(self):
        from apps.dashboard import reports
        self.confirmed(); self.confirmed(day=self.day + timedelta(days=1 if (self.day + timedelta(days=1)).weekday() != 6 else 2))  # same customer twice
        self.confirmed(day=self.day + timedelta(days=3 if (self.day + timedelta(days=3)).weekday() != 6 else 4), email="z@test.com", phone="+233205555555")
        d = reports.build(timezone.localdate(), timezone.localdate() + timedelta(days=30))
        self.assertEqual((d["customers"], d["repeat"], d["repeat_rate"]), (2, 1, 50.0))

    def test_report_page_owner_only_and_renders(self):
        self.confirmed()
        self.assertEqual(self.login(self.staff).get(reverse("dashboard:reports")).status_code, 403)
        r = self.login(self.owner).get(reverse("dashboard:reports"), {"date_from": timezone.localdate().isoformat(), "date_to": (timezone.localdate() + timedelta(days=30)).isoformat()})
        self.assertContains(r, "Most popular hairstyles"); self.assertContains(r, "<svg")


class ExportTests(DashBase):
    def get(self, **p):
        return self.login(self.owner).get(reverse("dashboard:export"), p)

    def test_csv_exports_contain_data_and_are_logged(self):
        b = self.confirmed()
        r = self.get(kind="bookings", fmt="csv")
        self.assertEqual(r["Content-Type"], "text/csv; charset=utf-8"); self.assertIn("attachment", r["Content-Disposition"])
        rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
        self.assertEqual(rows[0][0], "Reference"); self.assertEqual(rows[1][0], b.reference); self.assertEqual(rows[1][14], "450.00")
        self.assertEqual(rows[1][16], "135.00")
        pay = list(csv.reader(io.StringIO(self.get(kind="payments", fmt="csv").content.decode("utf-8-sig"))))
        self.assertEqual(pay[1][1], b.reference); self.assertTrue(AuditLog.objects.filter(action="export").exists())
        cust = self.get(kind="customers", fmt="csv").content.decode("utf-8-sig"); self.assertIn("cust@test.com", cust)

    def test_xlsx_export_opens(self):
        self.confirmed(); r = self.get(kind="bookings", fmt="xlsx")
        from openpyxl import load_workbook
        ws = load_workbook(io.BytesIO(r.content)).active
        self.assertEqual(ws["A1"].value, "Reference"); self.assertEqual(ws.max_row, 2); self.assertEqual(ws["O2"].value, 450.0)

    def test_formula_injection_is_neutralised(self):
        b = self.make(name="=HYPERLINK(\"http://evil\")", email="e@test.com", phone="+233201212121")
        text = self.get(kind="bookings", fmt="csv").content.decode("utf-8-sig")
        self.assertIn("'=HYPERLINK", text); self.assertNotIn(",=HYPERLINK", text)

    def test_date_filter_and_permissions(self):
        self.confirmed()
        far = (timezone.localdate() + timedelta(days=200)).isoformat()
        self.assertEqual(len(list(csv.reader(io.StringIO(self.get(kind="bookings", fmt="csv", date_from=far).content.decode("utf-8-sig"))))), 1)  # header only
        for u in (self.staff, self.cust):
            self.assertEqual(self.login(u).get(reverse("dashboard:export"), {"kind": "customers", "fmt": "csv"}).status_code, 403)
        self.assertEqual(Client().get(reverse("dashboard:export")).status_code, 302)
