from decimal import Decimal

from django.test import TestCase

from apps.bookings import pricing
from apps.catalog.models import Service
from apps.marketing.models import Promotion

from .base import SeededMixin


class PricingTests(SeededMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.seed()

    def q(self, session, loc, promo=None, service=None):
        return pricing.quote(service or self.service, session, loc, self.biz, promo)

    def test_morning_salon_is_base_price(self):
        q = self.q(self.morning, "SALON")
        self.assertEqual((q.base, q.night, q.home, q.total), (Decimal("450.00"), 0, 0, Decimal("450.00")))

    def test_afternoon_salon_is_base_price(self):
        self.assertEqual(self.q(self.afternoon, "SALON").total, Decimal("450.00"))

    def test_morning_home_adds_home_fee(self):
        self.assertEqual(self.q(self.morning, "HOME").total, Decimal("500.00"))

    def test_night_salon_adds_night_surcharge(self):
        self.assertEqual(self.q(self.night, "SALON").total, Decimal("480.00"))

    def test_night_home_includes_both_surcharges(self):
        q = self.q(self.night, "HOME")
        self.assertEqual((q.night, q.home, q.total), (Decimal("30.00"), Decimal("50.00"), Decimal("530.00")))

    def test_deposit_percentage_and_balance(self):
        q = self.q(self.night, "HOME")  # 30% of 530
        self.assertEqual(q.deposit, Decimal("159.00"))
        self.assertEqual(q.balance_after_deposit, Decimal("371.00"))

    def test_deposit_rounds_half_up(self):
        s = Service.objects.create(category=self.service.category, name="Odd", price=Decimal("100.05"))
        self.assertEqual(self.q(self.morning, "SALON", service=s).deposit, Decimal("30.02"))  # 30.015

    def test_fixed_deposit_is_capped_at_total(self):
        self.biz.deposit_mode, self.biz.deposit_value = "FIXED", Decimal("600")
        self.assertEqual(self.q(self.morning, "SALON").deposit, Decimal("450.00"))
        self.biz.deposit_value = Decimal("100")
        self.assertEqual(self.q(self.morning, "SALON").deposit, Decimal("100.00"))

    def test_changed_surcharges_flow_through(self):
        self.biz.night_surcharge, self.biz.home_service_surcharge = Decimal("45"), Decimal("80")
        self.assertEqual(self.q(self.night, "HOME").total, Decimal("575.00"))

    def test_percent_promo(self):
        p = Promotion.objects.create(code="TEN", kind="PERCENT", value=Decimal("10"))
        q = self.q(self.morning, "SALON", p)
        self.assertEqual((q.discount, q.total, q.deposit), (Decimal("45.00"), Decimal("405.00"), Decimal("121.50")))

    def test_promo_rules_enforced(self):
        expired = Promotion.objects.create(code="OLD", kind="PERCENT", value=10, is_active=False)
        with self.assertRaises(pricing.PromoError):
            self.q(self.morning, "SALON", expired)
        big = Promotion.objects.create(code="BIG", kind="FIXED", value=Decimal("5000"))
        with self.assertRaises(pricing.PromoError):  # would make the booking free
            self.q(self.morning, "SALON", big)
        minimum = Promotion.objects.create(code="MIN", kind="FIXED", value=10, min_total=Decimal("1000"))
        with self.assertRaises(pricing.PromoError):
            self.q(self.morning, "SALON", minimum)
