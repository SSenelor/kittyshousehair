"""Loyalty points: earn on completed appointments, referral bonuses, redeem at booking, refund on release."""
from django.db import IntegrityError, transaction
from django.db.models import F

from apps.accounts.models import CustomerProfile
from apps.core.models import BusinessSettings

from .models import LoyaltyTransaction


def _add(user, points, reason, booking=None, note=""):
    tx = LoyaltyTransaction.objects.create(user=user, booking=booking, points=points, reason=reason, note=note)
    CustomerProfile.objects.filter(user=user).update(loyalty_balance=F("loyalty_balance") + points)
    return tx


def redeem(user, booking, points):
    """Deduct points for a booking. Caller must hold a lock on the profile row. Returns False if balance is short."""
    profile = CustomerProfile.objects.select_for_update().get(user=user)
    if points <= 0 or profile.loyalty_balance < points:
        return False
    _add(user, -points, LoyaltyTransaction.Reason.REDEEMED, booking, f"Used on {booking.reference}")
    return True


def refund(booking):
    """Give redeemed points back once, when a booking is cancelled or its hold expires."""
    if not (booking.customer_id and booking.loyalty_points_used):
        return 0
    if LoyaltyTransaction.objects.filter(booking=booking, reason=LoyaltyTransaction.Reason.REFUND).exists():
        return 0
    _add(booking.customer, booking.loyalty_points_used, LoyaltyTransaction.Reason.REFUND, booking, f"Returned: {booking.reference} not completed")
    return booking.loyalty_points_used


@transaction.atomic
def award_for_completed(booking):
    """Points for a completed appointment (on verified money received) plus the one-time referral bonus."""
    from apps.bookings.models import Booking

    if not booking.customer_id:
        return 0
    biz = BusinessSettings.load()
    pts = int(booking.amount_paid * biz.loyalty_points_per_ghs)
    earned = 0
    if pts > 0:
        try:
            with transaction.atomic():
                _add(booking.customer, pts, LoyaltyTransaction.Reason.EARNED, booking, f"Completed {booking.reference}")
            earned = pts
        except IntegrityError:
            earned = 0  # already awarded for this booking
    referrer = getattr(booking.customer.profile, "referred_by", None)
    first = not Booking.objects.filter(customer=booking.customer, status="COMPLETED").exclude(pk=booking.pk).exists()
    if referrer and first and biz.referral_bonus_points > 0 and referrer.pk != booking.customer_id:
        try:
            with transaction.atomic():
                _add(referrer, biz.referral_bonus_points, LoyaltyTransaction.Reason.REFERRAL, booking,
                     f"{booking.customer.first_name or 'A friend'} completed their first appointment")
        except IntegrityError:
            pass
    return earned
