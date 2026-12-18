"""Payment workflow. A customer-submitted reference never confirms anything: only an administrator's
VERIFY (or a payment recorded by staff) counts towards the balance, and only a verified deposit confirms."""
from datetime import timedelta
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.bookings.models import Booking
from apps.bookings.pricing import q2
from apps.core.models import BusinessSettings, log_action
from apps.notifications.services import notify_admins, notify_customer

from .models import Payment, PaymentVerification

OPEN = (Payment.Status.PENDING, Payment.Status.INFO_REQUESTED)


class PaymentError(Exception):
    """Safe-to-display reason a payment action was refused."""


def _ghs(x):
    return f"GH₵ {x:,.2f}"


def sync_booking(b, now=None):
    """Bring the booking status in line with its payments. Returns 'confirmed' on a new confirmation."""
    now = now or timezone.now()
    if b.status not in (Booking.Status.RESERVED, Booking.Status.PENDING_VERIFICATION):
        return None
    if b.deposit_satisfied:
        b.status, b.confirmed_at, b.reserved_until = Booking.Status.CONFIRMED, now, None
        b.save(update_fields=["status", "confirmed_at", "reserved_until", "updated_at"])
        return "confirmed"
    if b.payments.filter(status__in=OPEN).exists():
        b.status = Booking.Status.PENDING_VERIFICATION
        b.save(update_fields=["status", "updated_at"])
    else:  # nothing awaiting review and deposit still short: give the customer a fresh window to pay
        minutes = BusinessSettings.load().reservation_minutes
        b.status, b.reserved_until, b.expiry_warning_sent = Booking.Status.RESERVED, now + timedelta(minutes=minutes), False
        b.save(update_fields=["status", "reserved_until", "expiry_warning_sent", "updated_at"])
    return None


def accepts_payments(b, now):
    if b.status in ("PENDING_VERIFICATION", "CONFIRMED", "COMPLETED"):
        return True
    return b.status == "RESERVED" and bool(b.reserved_until and b.reserved_until > now)


@transaction.atomic
def submit_payment(*, booking, method, amount, reference, payer_name="", paid_at, evidence=None, existing=None, now=None):
    now = now or timezone.now()
    b = Booking.objects.select_for_update().select_related("service", "session").get(pk=booking.pk)
    if not accepts_payments(b, now):
        raise PaymentError("This booking is no longer accepting payments. Its payment window may have ended.")
    amount = q2(amount)
    remaining = b.total_amount - b.amount_paid
    if remaining <= 0:
        raise PaymentError("This booking is already paid in full.")
    if amount <= 0 or amount > remaining:
        raise PaymentError(f"The amount must be between GH₵ 0.01 and the remaining {_ghs(remaining)}.")

    if existing is None:
        if b.payments.filter(status=Payment.Status.PENDING).exists():
            raise PaymentError("You already have a payment waiting to be verified. We will update you shortly.")
        kind = Payment.Kind.BALANCE if b.deposit_satisfied else Payment.Kind.DEPOSIT
        p = Payment(booking=b, kind=kind)
    else:
        p = Payment.objects.select_for_update().get(pk=existing.pk, booking=b)
        if p.status != Payment.Status.INFO_REQUESTED:
            raise PaymentError("This payment is not waiting for more information.")
    p.method, p.amount, p.reference, p.payer_name, p.paid_at = method, amount, reference, payer_name.strip(), paid_at
    p.status = Payment.Status.PENDING
    if evidence is not None:
        p.evidence = evidence
    try:
        with transaction.atomic():
            p.save()
    except IntegrityError:
        raise PaymentError("That payment reference has already been submitted. Check it, or contact us if this is a mistake.")
    sync_booking(b, now)
    log_action(b.customer, "payment.submit", p, f"{b.reference}: {p.reference} {p.amount}")

    has_ev = " Payment evidence was uploaded." if p.evidence else ""
    notify_admins("PAYMENT_SUBMITTED", b, f"Payment to verify: {b.reference} ({_ghs(p.amount)})",
                  f"{b.customer_name} submitted payment reference {p.reference} for {_ghs(p.amount)} via "
                  f"{p.get_method_display()}.{has_ev} Please verify it in the dashboard.")
    notify_customer("PAYMENT_RECEIVED", b, f"We received your payment reference for {b.reference}",
                    f"Thank you. We received reference {p.reference} for {_ghs(p.amount)}. We will verify it and "
                    f"confirm your booking. Your slot stays held while we check.")
    return p


def _record(p, admin, action, reason="", amount=None):
    PaymentVerification.objects.create(payment=p, action=action, admin=admin, reason=reason, amount_confirmed=amount)


def _lock(payment):
    p = Payment.objects.select_for_update().get(pk=payment.pk)
    b = Booking.objects.select_for_update().select_related("service", "session").get(pk=p.booking_id)
    return p, b


@transaction.atomic
def verify_payment(payment, admin, amount_confirmed=None, note="", request=None, now=None):
    now = now or timezone.now()
    p, b = _lock(payment)
    if p.status not in OPEN:
        raise PaymentError("This payment has already been processed.")
    if b.status in (Booking.Status.CANCELLED, Booking.Status.EXPIRED):
        raise PaymentError(f"This booking is {b.get_status_display().lower()}. Resolve the booking before verifying money against it.")
    amt = q2(amount_confirmed if amount_confirmed is not None else p.amount)
    if amt <= 0:
        raise PaymentError("The confirmed amount must be greater than zero.")
    if b.amount_paid + amt > b.total_amount:
        raise PaymentError(f"That would exceed the booking total. At most {_ghs(b.total_amount - b.amount_paid)} can be verified.")
    p.status, p.verified_amount, p.verified_by, p.verified_at = Payment.Status.VERIFIED, amt, admin, now
    p.receipt_number = f"RC-{timezone.localtime(now):%Y%m%d}-{p.pk:05d}"
    p.admin_message = note
    p.save()
    _record(p, admin, PaymentVerification.Action.VERIFY, note, amt)
    log_action(admin, "payment.verify", p, f"{b.reference}: verified {amt} of declared {p.amount}",
               before={"status": "PENDING", "amount": str(p.amount)}, after={"status": "VERIFIED", "amount": str(amt)}, request=request)
    _notify_after_verification(b, p, amt, sync_booking(b, now))
    return p


def _notify_after_verification(b, p, amt, outcome):
    b.refresh_from_db()
    if outcome == "confirmed":
        notify_customer("BOOKING_CONFIRMED", b, f"Booking confirmed: {b.reference}",
                        f"Your payment of {_ghs(amt)} has been verified and your booking is confirmed. "
                        f"Receipt {p.receipt_number}. The balance is payable at your appointment.")
    elif b.deposit_satisfied:
        notify_customer("PAYMENT_VERIFIED", b, f"Payment received for {b.reference}",
                        f"We verified your payment of {_ghs(amt)}. Receipt {p.receipt_number}. "
                        + ("Your booking is now paid in full." if b.balance_due == 0 else f"Outstanding balance: {_ghs(b.balance_due)}."))
    else:
        short = b.deposit_required - b.amount_paid
        notify_customer("PAYMENT_VERIFIED", b, f"Part payment received for {b.reference}",
                        f"We verified {_ghs(amt)}, but the deposit of {_ghs(b.deposit_required)} is not yet complete. "
                        f"Please pay the remaining {_ghs(short)} and submit its reference"
                        + (f" before {timezone.localtime(b.reserved_until):%I:%M %p on %d %B}." if b.reserved_until else "."))


@transaction.atomic
def reject_payment(payment, admin, reason, request=None, now=None):
    now = now or timezone.now()
    reason = (reason or "").strip()
    if not reason:
        raise PaymentError("Please give a reason so the customer knows what to correct.")
    p, b = _lock(payment)
    if p.status not in OPEN:
        raise PaymentError("This payment has already been processed.")
    p.status, p.admin_message = Payment.Status.REJECTED, reason
    p.save()
    _record(p, admin, PaymentVerification.Action.REJECT, reason)
    log_action(admin, "payment.reject", p, f"{b.reference}: {reason}", request=request)
    sync_booking(b, now)
    b.refresh_from_db()
    tail = (f" Your slot is held until {timezone.localtime(b.reserved_until):%I:%M %p on %d %B}. You can submit a corrected "
            f"reference on your booking page.") if b.status == "RESERVED" else " You can submit a corrected reference on your booking page."
    notify_customer("PAYMENT_REJECTED", b, f"We could not verify your payment for {b.reference}",
                    f"We were unable to verify reference {p.reference}. Reason: {reason}.{tail}")
    return p


@transaction.atomic
def request_info(payment, admin, message, request=None):
    message = (message or "").strip()
    if not message:
        raise PaymentError("Please say what information you need.")
    p, b = _lock(payment)
    if p.status != Payment.Status.PENDING:
        raise PaymentError("Information can only be requested on a payment that is pending.")
    p.status, p.admin_message = Payment.Status.INFO_REQUESTED, message
    p.save()
    _record(p, admin, PaymentVerification.Action.REQUEST_INFO, message)
    log_action(admin, "payment.request_info", p, f"{b.reference}: {message}", request=request)
    notify_customer("PAYMENT_INFO_REQUESTED", b, f"More information needed for {b.reference}",
                    f"To verify reference {p.reference} we need: {message}. Please update it on your booking page. "
                    f"Your slot stays held in the meantime.")
    return p


@transaction.atomic
def record_staff_payment(booking, admin, amount, method, reference="", paid_at=None, payer_name="", note="", request=None, now=None):
    """Staff recorded a payment they have already received (cash, MoMo in hand, bank). Counts immediately."""
    now = now or timezone.now()
    b = Booking.objects.select_for_update().select_related("service", "session").get(pk=booking.pk)
    if b.status in (Booking.Status.CANCELLED, Booking.Status.EXPIRED):
        raise PaymentError(f"This booking is {b.get_status_display().lower()}.")
    amt = q2(amount)
    remaining = b.total_amount - b.amount_paid
    if amt <= 0 or amt > remaining:
        raise PaymentError(f"Enter an amount between GH₵ 0.01 and the remaining {_ghs(remaining)}.")
    kind = Payment.Kind.BALANCE if b.deposit_satisfied else Payment.Kind.DEPOSIT
    ref = (reference or "").strip().upper() or f"STAFF-{b.reference}-{b.payments.count() + 1}"
    p = Payment(booking=b, kind=kind, method=method, amount=amt, reference=ref, payer_name=payer_name or b.customer_name,
                paid_at=paid_at or now, status=Payment.Status.VERIFIED, verified_amount=amt, verified_by=admin,
                verified_at=now, recorded_by_staff=True, admin_message=note)
    try:
        with transaction.atomic():
            p.save()
    except IntegrityError:
        raise PaymentError("That payment reference is already in use.")
    p.receipt_number = f"RC-{timezone.localtime(now):%Y%m%d}-{p.pk:05d}"
    p.save(update_fields=["receipt_number"])
    _record(p, admin, PaymentVerification.Action.VERIFY, f"Recorded by staff. {note}".strip(), amt)
    log_action(admin, "payment.record", p, f"{b.reference}: staff recorded {amt} via {method}", request=request)
    _notify_after_verification(b, p, amt, sync_booking(b, now))
    return p
