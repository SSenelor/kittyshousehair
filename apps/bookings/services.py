"""Booking engine: the only code path that creates or releases reservations.

Double-booking protection, in layers:
  1. Resource row lock (select_for_update) serialises concurrent attempts on PostgreSQL.
     SQLite uses BEGIN IMMEDIATE (see settings) so writers queue instead.
  2. Availability is re-checked inside the lock, after stale holds are expired.
  3. A partial unique database constraint on (resource, date, session) is the final backstop.
"""
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F, Q
from django.utils import timezone

from apps.core.models import BusinessSettings, log_action
from apps.marketing import loyalty
from apps.marketing.models import Promotion
from apps.notifications.services import notify_admins, notify_customer
from apps.scheduling import availability as av
from apps.scheduling.models import Resource

from . import pricing
from .pricing import deposit_for
from .models import Booking


class BookingError(Exception):
    """A rule was broken; the message is safe to show the customer."""


class SlotUnavailable(BookingError):
    pass


def release_promo(booking):
    if booking.promotion_id:
        Promotion.objects.filter(pk=booking.promotion_id, times_used__gt=0).update(times_used=F("times_used") - 1)
    loyalty.refund(booking)


def expire_booking(booking):
    """Flip one stale RESERVED booking to EXPIRED and release its promo use. Caller holds the lock."""
    if booking.status != Booking.Status.RESERVED:
        return False
    booking.status = Booking.Status.EXPIRED
    booking.save(update_fields=["status", "updated_at"])
    release_promo(booking)
    return True


def expire_stale_holds(now=None, resource=None, day=None):
    """Release RESERVED bookings whose payment window has lapsed. Returns how many were released."""
    now = now or timezone.now()
    qs = Booking.objects.filter(status="RESERVED", reserved_until__lte=now)
    if resource is not None:
        qs = qs.filter(resource=resource)
    if day is not None:
        qs = qs.filter(date=day)
    n = 0
    for pk in list(qs.values_list("pk", flat=True)):
        with transaction.atomic():
            b = Booking.objects.select_for_update().get(pk=pk)
            if b.status == "RESERVED" and b.reserved_until and b.reserved_until <= now:
                n += expire_booking(b)
    return n


def _active_holds(email, phone, now):
    return Booking.objects.filter(status="RESERVED", reserved_until__gt=now).filter(
        Q(customer_email__iexact=email) | Q(customer_phone=phone)).count()


@transaction.atomic
def create_reservation(*, service, session, day, location, name, email, phone, user=None, notes="",
                       home=None, promo_code="", resource=None, now=None, points=0):
    """Validate everything server-side and create a RESERVED booking. Raises BookingError subclasses."""
    now = now or timezone.now()
    biz = BusinessSettings.load()
    resource = resource or av.default_resource()
    if resource is None:
        raise BookingError("Online booking is not available right now. Please contact us.")
    Resource.objects.select_for_update().get(pk=resource.pk)  # layer 1: serialise per resource

    if not service.is_active:
        raise BookingError("This service is no longer available.")
    if location == "HOME" and not (home and home.get("address") and home.get("area")):
        raise BookingError("Please give your home address and area for home service.")

    expire_stale_holds(now, resource, day)  # frees expired holds so layer 3 cannot trip on them

    info = av.build_schedule(resource, day, day, now)[day]  # layer 2: authoritative re-check
    state = info.sessions.get(session.code)
    if state != av.AVAILABLE:
        if info.status == av.DAY_CLOSED:
            raise SlotUnavailable("We are closed on that day. Please choose another date.")
        if info.status == av.DAY_PAST or state == av.PAST:
            raise SlotUnavailable("That date or time has already passed.")
        if info.status == av.DAY_TOO_FAR:
            raise SlotUnavailable("That date is too far ahead to book yet.")
        raise SlotUnavailable("Sorry, that session has just been taken. Please choose another.")

    if _active_holds(email, phone, now) >= settings.MAX_ACTIVE_HOLDS_PER_CUSTOMER:
        raise BookingError("You already have several unpaid reservations. Please pay for or cancel one first.")

    promo = None
    if promo_code:
        promo = Promotion.objects.select_for_update().filter(code=promo_code.strip().upper()).first()
        if promo is None:
            raise BookingError("That promo code was not found.")
    is_user = bool(getattr(user, "is_authenticated", False))
    points = int(points or 0) if is_user else 0
    if points:
        from apps.accounts.models import CustomerProfile
        balance = CustomerProfile.objects.select_for_update().get(user=user).loyalty_balance
        if points > balance:
            raise BookingError("You do not have that many loyalty points.")
    try:
        q = pricing.quote(service, session, location, biz, promo, points)
    except pricing.PromoError as e:
        raise BookingError(str(e))

    home = home or {}
    try:
        with transaction.atomic():  # savepoint, so an IntegrityError leaves the outer transaction usable
            booking = Booking.objects.create(
                customer=user if getattr(user, "is_authenticated", False) else None,
                customer_name=name.strip(), customer_email=email.strip().lower(), customer_phone=phone,
                service=service, resource=resource, session=session, date=day, location_type=location,
                home_address=home.get("address", ""), home_area=home.get("area", ""),
                home_directions=home.get("directions", ""), home_map_link=home.get("map_link", ""),
                home_lat=home.get("lat"), home_lng=home.get("lng"), home_contact_phone=home.get("contact_phone", ""),
                notes=notes, base_price=q.base, night_surcharge=q.night, home_surcharge=q.home,
                discount=q.total_discount, loyalty_points_used=q.points_used, total_amount=q.total, deposit_required=q.deposit, promotion=promo,
                status=Booking.Status.CONFIRMED if q.deposit == 0 else Booking.Status.RESERVED,
                confirmed_at=now if q.deposit == 0 else None,
                reserved_until=None if q.deposit == 0 else now + timedelta(minutes=biz.reservation_minutes))
    except IntegrityError:  # layer 3: the database refused a second holder
        raise SlotUnavailable("Sorry, that session has just been taken. Please choose another.")

    if promo:
        Promotion.objects.filter(pk=promo.pk).update(times_used=F("times_used") + 1)
    if q.points_used:
        loyalty.redeem(user, booking, q.points_used)
    log_action(user, "booking.create", booking, f"Reserved {booking.reference}")
    if booking.status == Booking.Status.CONFIRMED:
        notify_customer("BOOKING_CONFIRMED", booking, f"Your booking {booking.reference} is confirmed",
                        "Your booking is confirmed. No deposit is required.")
    else:
        notify_customer("BOOKING_RECEIVED", booking, f"We received your booking request {booking.reference}",
                        f"Thank you for choosing Kitty's House. Your slot is held until "
                        f"{timezone.localtime(booking.reserved_until):%I:%M %p on %d %B}. "
                        f"Please pay the deposit and submit your payment reference before then to secure it.")
    notify_admins("NEW_BOOKING", booking, f"New booking {booking.reference}", "A new booking request was submitted.")
    return booking


# ---------------------------------------------------------------------------
# Administrative actions on existing bookings
# ---------------------------------------------------------------------------


def _locked(booking):
    Resource.objects.select_for_update().get(pk=booking.resource_id)
    return Booking.objects.select_for_update().select_related("service", "session", "resource").get(pk=booking.pk)


LIVE = (Booking.Status.RESERVED, Booking.Status.PENDING_VERIFICATION, Booking.Status.CONFIRMED)


@transaction.atomic
def confirm_booking(booking, actor, request=None, now=None):
    now = now or timezone.now()
    b = _locked(booking)
    if b.status not in (Booking.Status.RESERVED, Booking.Status.PENDING_VERIFICATION):
        raise BookingError("Only an unconfirmed booking can be confirmed.")
    if not b.deposit_satisfied:
        raise BookingError("The deposit has not been verified yet. Verify or record the payment first.")
    b.status, b.confirmed_at, b.reserved_until = Booking.Status.CONFIRMED, now, None
    b.save(update_fields=["status", "confirmed_at", "reserved_until", "updated_at"])
    log_action(actor, "booking.confirm", b, f"Confirmed {b.reference}", request=request)
    notify_customer("BOOKING_CONFIRMED", b, f"Booking confirmed: {b.reference}", "Your booking is confirmed.")
    return b


@transaction.atomic
def cancel_booking(booking, actor, reason, request=None, now=None, by_customer=False):
    now = now or timezone.now()
    reason = (reason or "").strip()
    if not by_customer and not reason:
        raise BookingError("Please give a reason for the cancellation.")
    b = _locked(booking)
    if b.status not in LIVE:
        raise BookingError(f"A {b.get_status_display().lower()} booking cannot be cancelled.")
    paid = b.amount_paid
    b.status, b.cancelled_at, b.cancellation_reason, b.reserved_until = Booking.Status.CANCELLED, now, reason[:255], None
    b.save(update_fields=["status", "cancelled_at", "cancellation_reason", "reserved_until", "updated_at"])
    release_promo(b)
    log_action(actor, "booking.cancel", b, f"Cancelled {b.reference}: {reason}", request=request)
    refund = (f" You have paid GH₵ {paid:,.2f} towards this booking; we will contact you about it in line with our "
              f"cancellation policy.") if paid > 0 else ""
    notify_customer("BOOKING_CANCELLED", b, f"Booking cancelled: {b.reference}",
                    "Your booking has been cancelled." + (f" Reason: {reason}." if reason else "") + refund)
    return b


@transaction.atomic
def reschedule_booking(booking, actor, new_day, new_session, request=None, now=None):
    now = now or timezone.now()
    biz = BusinessSettings.load()
    b = _locked(booking)
    if b.status not in LIVE:
        raise BookingError(f"A {b.get_status_display().lower()} booking cannot be rescheduled.")
    if (b.date, b.session_id) == (new_day, new_session.pk):
        raise BookingError("That is the same date and session as now.")
    expire_stale_holds(now, b.resource, new_day)
    info = av.build_schedule(b.resource, new_day, new_day, now)[new_day]
    if info.sessions.get(new_session.code) != av.AVAILABLE:
        raise SlotUnavailable("That date and session is not available.")
    old_day, old_session = b.date, b.session
    b.date, b.session = new_day, new_session
    # The night surcharge follows the session: add it moving to night, remove it moving away.
    if old_session.is_night != new_session.is_night:
        b.night_surcharge = pricing.q2(biz.night_surcharge) if new_session.is_night else pricing.q2(0)
        b.total_amount = b.base_price + b.night_surcharge + b.home_surcharge - b.discount
        if b.status == Booking.Status.CONFIRMED:
            b.deposit_required = min(b.deposit_required, b.total_amount)
        else:
            b.deposit_required = deposit_for(b.total_amount, biz)
    b.reminder_first_sent = b.reminder_second_sent = False
    try:
        with transaction.atomic():
            b.save()
    except IntegrityError:
        raise SlotUnavailable("That date and session has just been taken.")
    log_action(actor, "booking.reschedule", b, f"{b.reference}: {old_day} {old_session.code} -> {new_day} {new_session.code}",
               before={"date": str(old_day), "session": old_session.code}, after={"date": str(new_day), "session": new_session.code}, request=request)
    extra = ""
    if b.amount_paid > b.total_amount:
        extra = " Note: you have paid more than the new total, we will contact you about the difference."
    notify_customer("BOOKING_RESCHEDULED", b, f"Booking rescheduled: {b.reference}",
                    f"Your appointment has moved from {old_day:%A %d %B}, {old_session.name} to the time below.{extra}")
    return b


@transaction.atomic
def complete_booking(booking, actor, request=None, now=None):
    now = now or timezone.now()
    b = _locked(booking)
    if b.status != Booking.Status.CONFIRMED:
        raise BookingError("Only a confirmed booking can be marked completed.")
    if b.date > timezone.localdate(now):
        raise BookingError("The appointment has not happened yet.")
    b.status = Booking.Status.COMPLETED
    b.save(update_fields=["status", "updated_at"])
    loyalty.award_for_completed(b)
    log_action(actor, "booking.complete", b, f"Completed {b.reference}", request=request)
    return b
