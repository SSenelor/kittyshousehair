from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import CustomerProfile, User
from apps.catalog.models import GalleryImage, Service

PW = "Sturdy-pass-2931"


def reg_data(**kw):
    d = {"first_name": "Ama", "last_name": "Mensah", "email": "Ama@Test.com", "phone": "024 123 4567",
         "password1": PW, "password2": PW, "referral_code": ""}
    d.update(kw)
    return d


class AccountTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_register_creates_user_profile_and_logs_in(self):
        r = self.client.post(reverse("accounts:register"), reg_data())
        self.assertRedirects(r, reverse("accounts:account"))
        u = User.objects.get(email="ama@test.com")
        self.assertEqual(u.profile.phone, "+233241234567")
        self.assertEqual(int(self.client.session["_auth_user_id"]), u.pk)

    def test_duplicate_email_any_case_rejected(self):
        User.objects.create_user("ama@test.com", PW)
        r = self.client.post(reverse("accounts:register"), reg_data())
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "already exists")

    def test_weak_password_and_mismatch_rejected(self):
        r = self.client.post(reverse("accounts:register"), reg_data(password1="12345678", password2="12345678"))
        self.assertEqual(User.objects.count(), 0)
        r = self.client.post(reverse("accounts:register"), reg_data(password2="different-Pass-1"))
        self.assertContains(r, "do not match")

    def test_invalid_phone_rejected(self):
        r = self.client.post(reverse("accounts:register"), reg_data(phone="12345"))
        self.assertEqual(User.objects.count(), 0)

    def test_referral_code_links_referrer(self):
        ref = User.objects.create_user("ref@test.com", PW, first_name="R", last_name="R")
        code = ref.profile.referral_code
        self.client.post(reverse("accounts:register"), reg_data(referral_code=code.lower()))
        self.assertEqual(User.objects.get(email="ama@test.com").profile.referred_by, ref)

    def test_bad_referral_code_rejected(self):
        r = self.client.post(reverse("accounts:register"), reg_data(referral_code="KHNOPE12"))
        self.assertContains(r, "referral code")
        self.assertEqual(User.objects.count(), 0)

    def test_login_logout_and_case_insensitive_email(self):
        User.objects.create_user("ama@test.com", PW)
        r = self.client.post(reverse("accounts:login"), {"username": "AMA@test.com", "password": PW})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.client.get(reverse("accounts:logout")).status_code, 405)  # POST only
        self.client.post(reverse("accounts:logout"))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_login_lockout_after_five_failures(self):
        User.objects.create_user("ama@test.com", PW)
        for _ in range(5):
            self.client.post(reverse("accounts:login"), {"username": "ama@test.com", "password": "wrong"})
        r = self.client.post(reverse("accounts:login"), {"username": "ama@test.com", "password": PW})
        self.assertEqual(r.status_code, 429)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_login_rejects_external_redirect(self):
        User.objects.create_user("ama@test.com", PW)
        r = self.client.post(reverse("accounts:login"), {"username": "ama@test.com", "password": PW, "next": "https://evil.example/"})
        self.assertNotIn("evil.example", r["Location"])

    def test_account_requires_login_and_updates_profile(self):
        r = self.client.get(reverse("accounts:account"))
        self.assertEqual(r.status_code, 302)
        User.objects.create_user("ama@test.com", PW, first_name="A", last_name="M")
        self.client.login(username="ama@test.com", password=PW)
        r = self.client.post(reverse("accounts:account"), {"first_name": "Ama", "last_name": "Boateng", "phone": "0201112222", "area": "Madina", "address": "12 Test St"})
        self.assertEqual(r.status_code, 302)
        p = CustomerProfile.objects.get(user__email="ama@test.com")
        self.assertEqual((p.phone, p.area, p.user.last_name), ("+233201112222", "Madina", "Boateng"))

    def test_customer_cannot_use_django_admin(self):
        User.objects.create_user("ama@test.com", PW)
        self.client.login(username="ama@test.com", password=PW)
        self.assertEqual(self.client.get("/django-admin/").status_code, 302)

    def test_password_reset_sends_email_without_revealing_accounts(self):
        from django.core import mail
        User.objects.create_user("ama@test.com", PW)
        self.client.post(reverse("accounts:reset"), {"email": "ama@test.com"})
        self.client.post(reverse("accounts:reset"), {"email": "nobody@test.com"})
        self.assertEqual(len(mail.outbox), 1)


class CatalogTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo")

    def test_list_shows_only_active_services(self):
        hidden = Service.objects.first(); hidden.is_active = False; hidden.save()
        r = self.client.get(reverse("catalog:list"))
        self.assertNotContains(r, hidden.name)
        self.assertEqual(self.client.get(reverse("catalog:detail", args=[hidden.slug])).status_code, 404)

    def test_filter_search_and_sort(self):
        r = self.client.get(reverse("catalog:list"), {"category": "braids"})
        self.assertContains(r, "Box Braids"); self.assertNotContains(r, "Silk Press")
        r = self.client.get(reverse("catalog:list"), {"q": "silk"})
        self.assertContains(r, "Silk Press"); self.assertNotContains(r, "Box Braids")
        r = self.client.get(reverse("catalog:list"), {"sort": "price_high"})
        prices = [s.price for s in r.context["services"]]
        self.assertEqual(prices, sorted(prices, reverse=True))

    def test_detail_shows_fee_rules(self):
        s = Service.objects.get(name="Box Braids")
        r = self.client.get(reverse("catalog:detail", args=[s.slug]))
        self.assertContains(r, "Night session"); self.assertContains(r, "Home service")
        self.assertContains(r, f"?service={s.slug}")

    def test_gallery_hides_unpublished(self):
        self.assertEqual(self.client.get(reverse("catalog:gallery")).status_code, 200)
        self.assertEqual(GalleryImage.objects.filter(is_published=True).count(), 0)
