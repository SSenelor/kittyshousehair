import io
import re
import sqlite3
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.bookings.models import Booking
from apps.bookings.tests.base import SeededMixin, real_open_day
from apps.core.models import AuditLog
from apps.notifications import channels
from apps.notifications.models import Notification
from apps.payments.services import record_staff_payment

PW = "Sturdy-pass-2931"
ROOT = Path(settings.BASE_DIR)


class SecurityHeaderTests(SeededMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.seed()
        cls.owner = User.objects.create_user("o@test.com", PW, is_staff=True, is_superuser=True)
        cls.staff = User.objects.create_user("s@test.com", PW, is_staff=True)
        cls.cust = User.objects.create_user("c@test.com", PW)

    def login(self, u):
        c = Client(); c.login(username=u.email, password=PW); return c

    def test_csp_blocks_inline_script_and_framing(self):
        for url in (reverse("home"), reverse("accounts:login"), reverse("bookings:start")):
            csp = self.client.get(url)["Content-Security-Policy"]
            self.assertIn("script-src 'self'", csp); self.assertNotIn("unsafe-inline", csp.split("style-src")[0])
            self.assertIn("frame-ancestors 'none'", csp); self.assertIn("object-src 'none'", csp)
        self.assertEqual(self.client.get(reverse("home"))["X-Frame-Options"], "DENY")
        self.assertEqual(self.client.get(reverse("home"))["X-Content-Type-Options"], "nosniff")

    def test_no_inline_scripts_or_event_handlers_in_templates(self):
        bad = []
        for p in (ROOT / "templates").rglob("*.html"):
            text = p.read_text()
            if re.search(r"\son(click|submit|change|load|error|input|focus|blur)\s*=", text) or re.search(r"<script(?![^>]*\ssrc=)[^>]*>\s*\S", text) or "javascript:" in text:
                bad.append(str(p.relative_to(ROOT)))
        self.assertEqual(bad, [])

    def test_unsafe_template_and_query_patterns_are_absent(self):
        hits = []
        for p in (ROOT / "templates").rglob("*.html"):
            t = p.read_text()
            if "|safe" in t or "autoescape off" in t:
                hits.append(str(p))
        for p in (ROOT / "apps").rglob("*.py"):
            if "tests" in p.parts:
                continue
            t = p.read_text()
            if re.search(r"\.raw\(|\.extra\(|connection\.cursor\(|cursor\.execute", t):
                hits.append(str(p))
        self.assertEqual(hits, [])

    def test_private_pages_are_never_cached_and_public_pages_are(self):
        c = self.login(self.cust)
        for url in (reverse("accounts:account"), reverse("bookings:start"), reverse("bookings:lookup")):
            self.assertEqual(c.get(url)["Cache-Control"], "private, no-store")
        self.assertEqual(self.login(self.owner).get(reverse("dashboard:home"))["Cache-Control"], "private, no-store")
        self.assertNotIn("no-store", self.client.get(reverse("home")).get("Cache-Control", ""))

    def test_dashboard_is_noindex_and_robots_hides_private_areas(self):
        self.assertIn("noindex", self.login(self.owner).get(reverse("dashboard:home"))["X-Robots-Tag"])
        r = self.client.get("/robots.txt").content.decode()
        for path in ("/dashboard/", "/account/", "/payments/", "/book/"):
            self.assertIn(f"Disallow: {path}", r)

    def test_staff_session_is_short_and_customer_session_long(self):
        s, c = self.login(self.staff), self.login(self.cust)
        s.get(reverse("dashboard:home")); c.get(reverse("accounts:account"))
        self.assertLessEqual(s.session.get_expiry_age(), settings.STAFF_SESSION_IDLE_SECONDS)
        self.assertGreater(c.session.get_expiry_age(), 7 * 24 * 3600)

    def test_django_admin_is_superuser_only(self):
        url = "/" + settings.ADMIN_URL
        self.assertEqual(self.login(self.owner).get(url).status_code, 200)
        for u in (self.staff, self.cust):
            r = self.login(u).get(url)
            self.assertEqual(r.status_code, 302); self.assertIn("login", r["Location"])

    def test_custom_error_pages_and_csrf_page(self):
        r = Client().get("/definitely/not/here/"); self.assertEqual(r.status_code, 404); self.assertContains(r, "Page not found", status_code=404)
        self.assertNotContains(r, "Traceback", status_code=404)
        r = self.login(self.cust).get(reverse("dashboard:home")); self.assertEqual(r.status_code, 403); self.assertContains(r, "Access denied", status_code=403)
        r = Client(enforce_csrf_checks=True).post(reverse("accounts:login"), {"username": "a@b.com", "password": "x"})
        self.assertContains(r, "session timed out", status_code=403)

    def test_passwords_use_strong_hash(self):
        self.assertTrue(User.objects.get(email="c@test.com").password.startswith("pbkdf2_sha256$"))

    def test_password_reset_is_rate_limited(self):
        cache.clear()
        for _ in range(5):
            self.client.post(reverse("accounts:reset"), {"email": "c@test.com"})
        r = self.client.post(reverse("accounts:reset"), {"email": "c@test.com"})
        self.assertContains(r, "Too many requests"); cache.clear()

    def test_staff_logins_and_failures_are_audited_without_passwords(self):
        Client().post(reverse("accounts:login"), {"username": "s@test.com", "password": PW})
        Client().post(reverse("accounts:login"), {"username": "s@test.com", "password": "Wrong-secret-111"})
        self.assertTrue(AuditLog.objects.filter(action="auth.login", actor=self.staff).exists())
        failed = AuditLog.objects.get(action="auth.login_failed")
        self.assertIn("s@test.com", failed.summary)
        self.assertNotIn("Wrong-secret-111", " ".join(AuditLog.objects.values_list("summary", flat=True)))

    def test_user_input_is_escaped_and_search_is_injection_safe(self):
        day = real_open_day(5)
        b = self.reserve(day=day, name="<script>alert(1)</script> Eve", now=timezone.now())
        owner = self.login(self.owner)
        for url in (reverse("dashboard:bookings"), reverse("dashboard:booking", args=[b.reference])):
            self.assertNotContains(owner.get(url), "<script>alert(1)</script>")
        r = owner.get(reverse("dashboard:bookings"), {"q": "' OR 1=1 --"}); self.assertEqual(r.status_code, 200); self.assertNotContains(r, b.reference)
        self.assertEqual(self.client.get(reverse("catalog:list"), {"q": "'; DROP TABLE catalog_service;--"}).status_code, 200)
        self.assertTrue(Booking.objects.exists())

    def test_oversized_and_fake_images_are_rejected(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.core.exceptions import ValidationError
        from apps.core.validators import validate_image_upload
        with self.assertRaisesMessage(ValidationError, "too large"):
            validate_image_upload(SimpleUploadedFile("a.png", b"\x89PNG" + b"0" * (6 * 1024 * 1024), content_type="image/png"))
        with self.assertRaises(ValidationError):
            validate_image_upload(SimpleUploadedFile("a.png", b"GIF89a-not-allowed", content_type="image/png"))
        with self.assertRaises(ValidationError):
            validate_image_upload(SimpleUploadedFile("a.php", b"<?php ?>", content_type="image/jpeg"))


class ChannelTests(SeededMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.seed()

    def test_unconfigured_channel_is_recorded_as_failed_and_never_blocks_booking(self):
        with override_settings(NOTIFICATION_CHANNELS=["EMAIL", "WHATSAPP"]), self.captureOnCommitCallbacks(execute=True):
            b = self.reserve(day=real_open_day(4), now=timezone.now())
        self.assertEqual(b.status, "RESERVED")
        wa = Notification.objects.get(booking=b, channel="WHATSAPP", audience="CUSTOMER")
        self.assertEqual((wa.status, wa.recipient_phone), ("FAILED", "+233241234567")); self.assertIn("not configured", wa.error)
        self.assertEqual(Notification.objects.get(booking=b, channel="EMAIL", audience="CUSTOMER").status, "SENT")

    def test_new_channel_can_be_registered(self):
        sent = []
        with mock.patch.dict(channels.CHANNELS, {"SMS": lambda n: sent.append(n.recipient_phone)}), override_settings(NOTIFICATION_CHANNELS=["SMS"]), \
                self.captureOnCommitCallbacks(execute=True):
            self.reserve(day=real_open_day(4), now=timezone.now())
        self.assertEqual(sent, ["+233241234567"])

    def test_email_outage_does_not_break_booking(self):
        with mock.patch("apps.notifications.channels.send_mail", side_effect=OSError("smtp down")), self.captureOnCommitCallbacks(execute=True):
            b = self.reserve(day=real_open_day(4), now=timezone.now())
        self.assertEqual(b.status, "RESERVED")
        n = Notification.objects.get(booking=b, audience="CUSTOMER"); self.assertEqual(n.status, "FAILED"); self.assertIn("smtp down", n.error)


class PerformanceTests(SeededMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.seed()
        cls.owner = User.objects.create_user("o@test.com", PW, is_staff=True, is_superuser=True)

    def make(self, n, off=0):
        for i in range(off, off + n):
            b = self.reserve(day=real_open_day(3 + i), session=[self.morning, self.afternoon, self.night][i % 3], email=f"x{i}@t.com",
                             phone=f"+2332400{i:05d}", now=timezone.now())
            record_staff_payment(b, self.owner, b.deposit_required, "CASH")

    def queries(self, c, url, **p):
        with CaptureQueriesContext(connection) as ctx:
            self.assertEqual(c.get(url, p).status_code, 200)
        return len(ctx)

    def test_pages_do_not_issue_more_queries_as_data_grows(self):
        c = Client(); c.login(username="o@test.com", password=PW)
        urls = [reverse("home"), reverse("catalog:list"), reverse("dashboard:home"), reverse("dashboard:bookings"), reverse("dashboard:customers"),
                reverse("dashboard:calendar"), reverse("dashboard:payments") + "?status=ALL", reverse("dashboard:reports")]
        self.make(3); few = [self.queries(c, u) for u in urls]
        self.make(9, 3); many = [self.queries(c, u) for u in urls]
        self.assertEqual(few, many, "a page's query count must not grow with the number of rows (N+1)")
        self.assertLess(max(many), 30)

    def test_business_settings_is_loaded_once_per_request(self):
        with CaptureQueriesContext(connection) as ctx:
            self.client.get(reverse("home"))
        self.assertEqual(sum("core_businesssettings" in q["sql"] for q in ctx), 1)


@unittest.skipUnless(connection.vendor == "sqlite", "SQLite backup path; PostgreSQL backups use pg_dump (verify by hand)")
class BackupTests(TransactionTestCase):
    def setUp(self):
        call_command("seed_demo", verbosity=0)
        self.tmp = Path(tempfile.mkdtemp())
        self.media, self.private = self.tmp / "media", self.tmp / "private_media"
        (self.private / "payment_evidence").mkdir(parents=True); (self.media / "services").mkdir(parents=True)
        (self.private / "payment_evidence" / "abc.jpg").write_bytes(b"evidence-bytes"); (self.media / "services" / "p.jpg").write_bytes(b"photo")
        self.out = self.tmp / "out"

    def run_backup(self, **kw):
        with override_settings(MEDIA_ROOT=self.media, PRIVATE_MEDIA_ROOT=self.private):
            call_command("backup_db", out=str(self.out), verbosity=0, **kw)
        return sorted(self.out.glob("kittys-backup-*.tar.gz"))

    def test_backup_contains_database_and_private_files_and_verifies(self):
        arch = self.run_backup()[-1]
        with tarfile.open(arch) as tar:
            names = tar.getnames()
            self.assertIn("MANIFEST.txt", names); self.assertIn("database.sqlite3", names)
            self.assertIn("private_media/payment_evidence/abc.jpg", names); self.assertIn("media/services/p.jpg", names)
            tar.extract("database.sqlite3", self.tmp, filter="data")
        con = sqlite3.connect(str(self.tmp / "database.sqlite3"))
        self.assertGreaterEqual(con.execute("SELECT count(*) FROM catalog_service").fetchone()[0], 9); con.close()
        self.assertEqual(oct(arch.stat().st_mode & 0o777), "0o600")
        call_command("backup_db", verify=str(arch), verbosity=0)

    def test_corrupt_archive_is_detected(self):
        arch = self.run_backup()[-1]
        arch.write_bytes(arch.read_bytes()[:200])
        with self.assertRaises(CommandError):
            call_command("backup_db", verify=str(arch), verbosity=0)
        with self.assertRaises(CommandError):
            call_command("backup_db", verify=str(self.tmp / "missing.tar.gz"), verbosity=0)

    def test_tampered_database_fails_checksum(self):
        arch = self.run_backup()[-1]
        bad = self.tmp / "bad.tar.gz"
        with tarfile.open(arch) as src, tarfile.open(bad, "w:gz") as dst:
            for m in src.getmembers():
                f = src.extractfile(m)
                if m.name == "database.sqlite3":
                    data = f.read() + b"x"; m.size = len(data); dst.addfile(m, io.BytesIO(data))
                else:
                    dst.addfile(m, f)
        with self.assertRaisesMessage(CommandError, "checksum"):
            call_command("backup_db", verify=str(bad), verbosity=0)

    def test_old_backups_are_pruned(self):
        for _ in range(4):
            files = self.run_backup(keep=2)
        self.assertEqual(len(files), 2)

    def test_database_only_option(self):
        arch = self.run_backup(no_files=True)[-1]
        with tarfile.open(arch) as tar:
            self.assertFalse(any(n.startswith(("media", "private_media")) for n in tar.getnames()))


class InitSiteTests(TransactionTestCase):
    def test_fresh_install_can_take_a_booking_with_no_demo_data(self):
        from django.contrib.auth.models import Group
        from apps.bookings.services import create_reservation
        from apps.catalog.models import Service, ServiceCategory
        from apps.scheduling.models import BookingSession, Resource
        call_command("init_site", verbosity=0); call_command("init_site", verbosity=0)  # idempotent
        self.assertEqual({s.code: (s.start_time.strftime("%H:%M"), s.is_night) for s in BookingSession.objects.all()},
                         {"MORNING": ("08:00", False), "AFTERNOON": ("12:00", False), "NIGHT": ("17:00", True)})
        self.assertEqual((Resource.objects.count(), Group.objects.filter(name="Owner").count(), User.objects.count()), (1, 1, 0))
        svc = Service.objects.create(category=ServiceCategory.objects.create(name="Braids"), name="Test braids", price=200)
        b = create_reservation(service=svc, session=BookingSession.objects.get(code="MORNING"), day=real_open_day(4), location="SALON",
                               name="A B", email="a@b.com", phone="+233241234567")
        self.assertEqual((b.total_amount, b.deposit_required), (200, 60))
        self.assertEqual(Service.objects.count(), 1)  # nothing demo was created
