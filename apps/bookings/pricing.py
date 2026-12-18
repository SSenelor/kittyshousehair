"""All booking maths lives here. Decimal only. Called by the wizard preview and again by the server on submit."""
from dataclasses import dataclass
import math
from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")
LOYALTY_MAX_SHARE = Decimal("0.5")  # points may pay for at most half of the price


class PromoError(Exception):
    pass


@dataclass(frozen=True)
class Quote:
    base: Decimal
    night: Decimal
    home: Decimal
    discount: Decimal
    total: Decimal
    deposit: Decimal
    balance_after_deposit: Decimal
    promo_code: str = ""
    loyalty_discount: Decimal = Decimal("0.00")
    points_used: int = 0

    @property
    def total_discount(self):
        return self.discount + self.loyalty_discount

    @property
    def subtotal(self):
        return self.base + self.night + self.home


def q2(x):
    return Decimal(x).quantize(CENT, rounding=ROUND_HALF_UP)


def deposit_for(total, biz):
    if total <= 0:
        return Decimal("0.00")
    if biz.deposit_mode == "PERCENT":
        dep = q2(total * biz.deposit_value / Decimal("100"))
    else:
        dep = q2(biz.deposit_value)
    return min(max(dep, Decimal("0.00")), total)


def check_promo(promo, subtotal):
    """Return the discount for a promotion, or raise PromoError with a customer-friendly message."""
    if promo is None:
        return Decimal("0.00")
    if not promo.is_valid_now():
        raise PromoError("This promo code is not valid right now.")
    if subtotal < promo.min_total:
        raise PromoError(f"This code needs a booking of at least {promo.min_total}.")
    discount = q2(promo.discount_for(subtotal))
    if discount >= subtotal:
        raise PromoError("This code cannot cover the whole price.")
    return discount


def loyalty_discount_for(points, value_per_point, amount_after_promo):
    """Return (discount, points_actually_used) for a request to spend `points`."""
    if points <= 0 or value_per_point <= 0:
        return Decimal("0.00"), 0
    cap = q2(amount_after_promo * LOYALTY_MAX_SHARE)
    disc = min(q2(Decimal(points) * value_per_point), cap)
    used = min(points, math.ceil(disc / value_per_point))
    return disc, used


def quote(service, session, location, biz, promo=None, points=0):
    base = q2(service.price)
    night = q2(biz.night_surcharge) if session.is_night else Decimal("0.00")
    home = q2(biz.home_service_surcharge) if location == "HOME" else Decimal("0.00")
    subtotal = base + night + home
    discount = check_promo(promo, subtotal)
    loyalty, used = loyalty_discount_for(points, biz.loyalty_point_value_ghs, subtotal - discount)
    total = subtotal - discount - loyalty
    deposit = deposit_for(total, biz)
    return Quote(base, night, home, discount, total, deposit, total - deposit, promo.code if promo else "", loyalty, used)
