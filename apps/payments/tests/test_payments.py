import io
from datetime import timedelta
from decimal import Decimal

from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from apps.accounts.models import User
from apps.bookings.models import Booking
from apps.bookings.tests.base import SeededMixin, real_open_day
from apps.core.models import AuditLog
from apps.payments.models import Payment
from apps.payments.services import (PaymentError, record_staff_payment, reject_payment, request_info, submit_payment, verify_payment)

PW = "Sturdy-pass-2931"


def png_bytes(size=(60, 40), mode="RGBA"):
    buf = io.BytesIO(); Image.new(mode, size, (200, 30, 30, 255) if mode == "RGBA" else "red").save(buf, "PNG"); return buf.getvalue()


class PaymentBase(SeededMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.seed()
        cls.admin = User.objects.create_user("boss@test.com", PW, is_staff=True, first_name="Kitty")
        cls.day = real_open_day(4)

    def setUp(self):
        cache.clear()
        # service GHS 450, salon morning: total 450, deposit 30% = 135
        self.b = self.reserve(day=self.day, now=timezone.now())

    def submit(self, ref="MOMO123456", amount="135", **kw):
        args = dict(booking=self.b, method="MOMO", amount=Decimal(amount), reference=ref, paid_at=timezone.now() - timedelta(minutes=5))
        args.update(kw)
        return submit_payment(**args)

    def fresh(self):
        self.b.refresh_from_db(); return self.b


class SubmissionTests(PaymentBase):
    def test_submitting_a_reference_never_confirms_the_booking(self):
        p = self.submit()
        b = self.fresh()
        self.assertEqual((p.status, b.status), ("PENDING", "PENDING_VERIFICATION"))
        self.assertEqual((b.amount_paid, b.balance_due, b.payment_status), (0, 450, "UNPAID"))

    def test_admin_is_notified_and_customer_acknowledged(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.submit()
        notes = list(self.b.notifications.filter(event__in=["PAYMENT_SUBMITTED", "PAYMENT_RECEIVED"]))
        self.assertEqual({n.event for n in notes}, {"PAYMENT_SUBMITTED", "PAYMENT_RECEIVED"})
        self.assertTrue(any("MOMO123456" in m.body for m in mail.outbox))

    def test_reference_is_normalised_and_cannot_be_reused_by_anyone(self):
        self.submit(ref="abc12345")
        self.assertEqual(Payment.objects.get().reference, "ABC12345")
        other = self.reserve(day=self.day + timedelta(days=1 if (self.day + timedelta(days=1)).weekday() != 6 else 2),
                             email="b@test.com", phone="+233201111111", now=timezone.now())
        with self.assertRaisesMessage(PaymentError, "already been submitted"):
            submit_payment(booking=other, method="MOMO", amount=Decimal("135"), reference="ABC12345", paid_at=timezone.now())

    def test_only_one_pending_payment_per_booking(self):
        self.submit()
        with self.assertRaisesMessage(PaymentError, "already have a payment"):
            self.submit(ref="OTHER99999")

    def test_amount_limits(self):
        for bad in ("0", "-5", "450.01"):
            with self.assertRaises(PaymentError):
                self.submit(amount=bad)

    def test_cannot_pay_expired_cancelled_or_lapsed_booking(self):
        Booking.objects.filter(pk=self.b.pk).update(reserved_until=timezone.now() - timedelta(minutes=1))
        with self.assertRaisesMessage(PaymentError, "no longer accepting"):
            self.submit()
        Booking.objects.filter(pk=self.b.pk).update(status="CANCELLED")
        with self.assertRaises(PaymentError):
            self.submit()

    def test_customer_form_validation_and_evidence_is_sanitised(self):
        url = reverse("bookings:detail", args=[self.b.reference])
        s = self.client.session; s["booking_refs"] = [self.b.reference]; s.save()
        when = timezone.localtime(timezone.now() - timedelta(minutes=3)).strftime("%Y-%m-%dT%H:%M")
        good = {"method": "MOMO", "amount": "135.00", "reference": "tx 998877 66", "paid_at": when}
        bad = self.client.post(url, {**good, "evidence": SimpleUploadedFile("x.png", b"<?php evil ?>", content_type="image/png")})
        self.assertContains(bad, "valid image"); self.assertEqual(Payment.objects.count(), 0)
        future = timezone.localtime(timezone.now() + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
        self.assertContains(self.client.post(url, {**good, "paid_at": future}), "future")
        r = self.client.post(url, {**good, "evidence": SimpleUploadedFile("shot.png", png_bytes(), content_type="image/png")})
        self.assertRedirects(r, url)
        p = Payment.objects.get()
        self.assertEqual(p.reference, "TX 998877 66")
        self.assertTrue(p.evidence.name.endswith(".jpg"))  # re-encoded, random name
        with p.evidence.open("rb") as f:
            self.assertEqual(Image.open(f).format, "JPEG")


class EvidenceAccessTests(PaymentBase):
    def test_evidence_is_private(self):
        p = self.submit(evidence=SimpleUploadedFile("e.jpg", png_bytes(), content_type="image/jpeg"))
        url = reverse("payments:evidence", args=[p.pk])
        self.assertEqual(Client().get(url).status_code, 404)  # anonymous
        stranger = Client(); User.objects.create_user("s@test.com", PW); stranger.login(username="s@test.com", password=PW)
        self.assertEqual(stranger.get(url).status_code, 404)
        staff = Client(); staff.login(username="boss@test.com", password=PW)
        self.assertEqual(staff.get(url)["Content-Type"], "image/jpeg")
        owner = Client(); s = owner.session; s["booking_refs"] = [self.b.reference]; s.save()
        self.assertEqual(owner.get(url).status_code, 200)

    def test_evidence_not_in_public_media(self):
        from django.conf import settings
        p = self.submit(evidence=SimpleUploadedFile("e.jpg", png_bytes(), content_type="image/jpeg"))
        self.assertTrue(str(p.evidence.path).startswith(str(settings.PRIVATE_MEDIA_ROOT)))
        self.assertFalse(str(p.evidence.path).startswith(str(settings.MEDIA_ROOT)))


class VerificationTests(PaymentBase):
    def test_verifying_deposit_confirms_booking_and_records_everything(self):
        p = self.submit()
        with self.captureOnCommitCallbacks(execute=True):
            verify_payment(p, self.admin)
        p.refresh_from_db(); b = self.fresh()
        self.assertEqual((p.status, p.verified_by, p.verified_amount), ("VERIFIED", self.admin, Decimal("135.00")))
        self.assertTrue(p.receipt_number.startswith("RC-"))
        self.assertEqual((b.status, b.amount_paid, b.balance_due, b.payment_status), ("CONFIRMED", 135, 315, "DEPOSIT_PAID"))
        self.assertIsNotNone(b.confirmed_at); self.assertIsNone(b.reserved_until)
        self.assertEqual(p.verifications.get().admin, self.admin)
        self.assertTrue(AuditLog.objects.filter(action="payment.verify", actor=self.admin).exists())
        self.assertTrue(any("confirmed" in m.subject.lower() for m in mail.outbox))

    def test_cannot_verify_twice(self):
        p = self.submit(); verify_payment(p, self.admin)
        with self.assertRaisesMessage(PaymentError, "already been processed"):
            verify_payment(p, self.admin)
        self.assertEqual(self.fresh().amount_paid, 135)

    def test_part_payment_below_deposit_reopens_hold_and_second_payment_confirms(self):
        p = self.submit(amount="100"); verify_payment(p, self.admin)
        b = self.fresh()
        self.assertEqual((b.status, b.payment_status), ("RESERVED", "PART_PAID"))
        self.assertGreater(b.reserved_until, timezone.now() + timedelta(minutes=50))  # fresh window
        p2 = self.submit(ref="SECOND0001", amount="35"); verify_payment(p2, self.admin)
        self.assertEqual(self.fresh().status, "CONFIRMED")

    def test_admin_can_confirm_a_different_amount_than_declared(self):
        p = self.submit(amount="150"); verify_payment(p, self.admin, amount_confirmed=Decimal("135"))
        p.refresh_from_db()
        self.assertEqual((p.amount, p.verified_amount, self.fresh().amount_paid), (150, 135, 135))

    def test_cannot_verify_more_than_total(self):
        p = self.submit(amount="135")
        with self.assertRaisesMessage(PaymentError, "exceed"):
            verify_payment(p, self.admin, amount_confirmed=Decimal("500"))

    def test_cannot_verify_against_cancelled_booking(self):
        p = self.submit(); Booking.objects.filter(pk=self.b.pk).update(status="CANCELLED")
        with self.assertRaises(PaymentError):
            verify_payment(p, self.admin)

    def test_reject_needs_reason_notifies_customer_and_allows_resubmission(self):
        p = self.submit()
        with self.assertRaisesMessage(PaymentError, "reason"):
            reject_payment(p, self.admin, "  ")
        with self.captureOnCommitCallbacks(execute=True):
            reject_payment(p, self.admin, "Amount received was GH₵ 35, not 135")
        p.refresh_from_db(); b = self.fresh()
        self.assertEqual((p.status, b.status), ("REJECTED", "RESERVED"))
        self.assertGreater(b.reserved_until, timezone.now() + timedelta(minutes=50))
        self.assertEqual(b.amount_paid, 0)
        self.assertTrue(any("Amount received was" in m.body for m in mail.outbox))
        self.submit(ref="MOMO123456")  # same reference may be corrected after a rejection
        self.assertEqual(self.fresh().status, "PENDING_VERIFICATION")

    def test_request_info_keeps_slot_and_customer_response_returns_it_to_queue(self):
        p = self.submit()
        request_info(p, self.admin, "Please upload the MoMo SMS")
        p.refresh_from_db()
        self.assertEqual((p.status, self.fresh().status), ("INFO_REQUESTED", "PENDING_VERIFICATION"))
        submit_payment(booking=self.b, method="MOMO", amount=Decimal("135"), reference="MOMO123456", paid_at=timezone.now(),
                       evidence=SimpleUploadedFile("e.jpg", png_bytes(), content_type="image/jpeg"), existing=p)
        p.refresh_from_db()
        self.assertEqual((p.status, bool(p.evidence), Payment.objects.count()), ("PENDING", True, 1))

    def test_sweeper_never_releases_a_booking_with_a_pending_payment(self):
        self.submit()
        from django.core.management import call_command
        Booking.objects.filter(pk=self.b.pk).update(reserved_until=timezone.now() - timedelta(hours=5))
        call_command("expire_bookings", verbosity=0)
        self.assertEqual(self.fresh().status, "PENDING_VERIFICATION")


class BalanceTests(PaymentBase):
    def confirm(self):
        verify_payment(self.submit(), self.admin)

    def test_staff_records_balance_and_paid_in_full_only_when_entire_balance_received(self):
        self.confirm()
        record_staff_payment(self.b, self.admin, Decimal("200"), "CASH")
        b = self.fresh()
        self.assertEqual((b.amount_paid, b.balance_due, b.payment_status), (335, 115, "DEPOSIT_PAID"))
        record_staff_payment(self.b, self.admin, Decimal("115"), "MOMO", reference="mm778899")
        b = self.fresh()
        self.assertEqual((b.balance_due, b.payment_status), (0, "PAID_IN_FULL"))
        self.assertEqual(b.payments.filter(recorded_by_staff=True).count(), 2)
        self.assertTrue(AuditLog.objects.filter(action="payment.record").count() == 2)

    def test_cannot_overpay(self):
        self.confirm()
        with self.assertRaises(PaymentError):
            record_staff_payment(self.b, self.admin, Decimal("316"), "CASH")

    def test_customer_can_submit_balance_payment_for_confirmed_booking(self):
        self.confirm()
        p = self.submit(ref="BAL0000001", amount="315")
        self.assertEqual((p.kind, self.fresh().status), ("BALANCE", "CONFIRMED"))
        verify_payment(p, self.admin)
        self.assertEqual(self.fresh().payment_status, "PAID_IN_FULL")

    def test_staff_payment_on_unconfirmed_booking_confirms_it_when_deposit_met(self):
        record_staff_payment(self.b, self.admin, Decimal("135"), "CASH")
        self.assertEqual(self.fresh().status, "CONFIRMED")


class DashboardAccessAndPdfTests(PaymentBase):
    def test_dashboard_is_staff_only(self):
        p = self.submit()
        urls = [reverse("dashboard:home"), reverse("dashboard:payments"), reverse("dashboard:payment", args=[p.pk]),
                reverse("dashboard:booking", args=[self.b.reference])]
        anon = Client()
        for u in urls:
            self.assertEqual(anon.get(u).status_code, 302)
        cust = Client(); User.objects.create_user("c@test.com", PW); cust.login(username="c@test.com", password=PW)
        for u in urls:
            self.assertEqual(cust.get(u).status_code, 403)
        staff = Client(); staff.login(username="boss@test.com", password=PW)
        for u in urls:
            self.assertEqual(staff.get(u).status_code, 200)

    def test_customer_cannot_post_verification(self):
        p = self.submit()
        cust = Client(); User.objects.create_user("c@test.com", PW); cust.login(username="c@test.com", password=PW)
        self.assertEqual(cust.post(reverse("dashboard:payment", args=[p.pk]), {"action": "verify", "amount": "135"}).status_code, 403)
        p.refresh_from_db(); self.assertEqual(p.status, "PENDING")

    def test_staff_verify_through_the_page(self):
        p = self.submit()
        staff = Client(); staff.login(username="boss@test.com", password=PW)
        r = staff.post(reverse("dashboard:payment", args=[p.pk]), {"action": "verify", "amount": "135", "note": "seen in MoMo"})
        self.assertRedirects(r, reverse("dashboard:payments"))
        self.assertEqual(self.fresh().status, "CONFIRMED")
        r = staff.post(reverse("dashboard:payment", args=[p.pk]), {"action": "verify", "amount": "135"}, follow=True)
        self.assertContains(r, "already been processed")

    def test_staff_reject_through_page_requires_reason(self):
        p = self.submit(); staff = Client(); staff.login(username="boss@test.com", password=PW)
        r = staff.post(reverse("dashboard:payment", args=[p.pk]), {"action": "reject", "reason": ""})
        self.assertEqual(r.status_code, 200); p.refresh_from_db(); self.assertEqual(p.status, "PENDING")

    def test_pdfs_only_when_appropriate_and_private(self):
        p = self.submit()
        owner = Client(); s = owner.session; s["booking_refs"] = [self.b.reference]; s.save()
        conf = reverse("payments:confirmation", args=[self.b.reference])
        rec = reverse("payments:receipt", args=[self.b.reference, p.pk])
        self.assertEqual(owner.get(conf).status_code, 404)   # not confirmed yet
        self.assertEqual(owner.get(rec).status_code, 404)    # not verified yet
        verify_payment(p, self.admin)
        for u in (conf, rec):
            r = owner.get(u)
            self.assertEqual(r["Content-Type"], "application/pdf"); self.assertTrue(r.content.startswith(b"%PDF"))
            self.assertEqual(Client().get(u).status_code, 404)

    def test_customer_booking_page_shows_status_downloads(self):
        p = self.submit(); verify_payment(p, self.admin)
        s = self.client.session; s["booking_refs"] = [self.b.reference]; s.save()
        r = self.client.get(reverse("bookings:detail", args=[self.b.reference]))
        self.assertContains(r, "Your booking is confirmed"); self.assertContains(r, "Receipt"); self.assertContains(r, "315.00")


class ZeroDepositTests(PaymentBase):
    def test_zero_deposit_confirms_immediately(self):
        self.biz.deposit_mode, self.biz.deposit_value = "FIXED", Decimal("0"); self.biz.save()
        b = self.reserve(day=self.day + timedelta(days=2 if (self.day + timedelta(days=1)).weekday() == 6 else 1),
                         email="z@test.com", phone="+233202222222", now=timezone.now())
        self.assertEqual(b.status, "CONFIRMED")


from django.db import connection
from django.test import TransactionTestCase


class ConcurrentVerificationTests(TransactionTestCase):
    def test_two_admins_verifying_same_payment_counts_it_once(self):
        import threading
        from django.core.management import call_command
        from apps.bookings.services import create_reservation
        from apps.catalog.models import Service
        from apps.scheduling.models import BookingSession
        call_command("seed_demo", "--no-sample-bookings", verbosity=0)
        a1 = User.objects.create_user("a1@test.com", PW, is_staff=True)
        a2 = User.objects.create_user("a2@test.com", PW, is_staff=True)
        b = create_reservation(service=Service.objects.first(), session=BookingSession.objects.get(code="MORNING"), day=real_open_day(6),
                               location="SALON", name="Ama T", email="a@test.com", phone="+233241234567")
        p = submit_payment(booking=b, method="MOMO", amount=b.deposit_required, reference="RACE000001", paid_at=timezone.now())
        barrier, out = threading.Barrier(2), []

        def run(admin):
            try:
                barrier.wait(timeout=10)
                verify_payment(p, admin); out.append("ok")
            except PaymentError:
                out.append("refused")
            except Exception as e:
                out.append(type(e).__name__)
            finally:
                connection.close()
        ts = [threading.Thread(target=run, args=(a,)) for a in (a1, a2)]
        [t.start() for t in ts]; [t.join(30) for t in ts]
        self.assertEqual(sorted(out), ["ok", "refused"])
        b.refresh_from_db()
        self.assertEqual(b.amount_paid, b.deposit_required)
        self.assertEqual(b.payments.get().verifications.count(), 1)
