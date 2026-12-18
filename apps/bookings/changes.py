"""Customer-initiated cancellations and change requests, governed by the salon's policy hours."""
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.core.models import BusinessSettings, log_action
from apps.notifications.services import notify_admins, notify_customer
from apps.scheduling import availability as av

from .models import BookingChangeRequest
from .services import BookingError, LIVE, cancel_booking, reschedule_booking, _locked


def hours_until(b, now=None):
    now = now or timezone.now()
    return (av.session_start(b.date, b.session) - now).total_seconds() / 3600


def has_open_payments(b):
    return b.payments.filter(status__in=["PENDING", "INFO_REQUESTED"]).exists()


def policy(b, now=None):
    """What the customer may do right now."""
    now = now or timezone.now()
    biz = BusinessSettings.load()
    live = b.status in LIVE
    h = hours_until(b, now)
    unpaid_hold = b.status == "RESERVED"
    direct = live and not has_open_payments(b) and (unpaid_hold or h >= biz.cancellation_hours)
    return {
        "live": live, "hours": h, "cancel_hours": biz.cancellation_hours, "reschedule_hours": biz.reschedule_hours,
        "can_cancel_now": direct,
        "can_request_cancel": live and not direct and h > 0,
        "can_request_reschedule": live and b.status != "RESERVED" and h >= biz.reschedule_hours,
        "within_window": h < biz.cancellation_hours,
    }


@transaction.atomic
def customer_cancel(b, user, reason="", now=None):
    """Cancel immediately if policy allows, otherwise file a request. Returns 'cancelled' or 'requested'."""
    now = now or timezone.now()
    b = _locked(b)
    pol = policy(b, now)
    if not pol["live"]:
        raise BookingError("This booking can no longer be cancelled.")
    if pol["can_cancel_now"]:
        cancel_booking(b, user, reason or "Cancelled by customer", now=now, by_customer=True)
        notify_admins("BOOKING_CANCELLED_BY_CUSTOMER", b, f"Customer cancelled {b.reference}",
                      f"{b.customer_name} cancelled their booking. Verified payments to date: GH₵ {b.amount_paid:,.2f}. Reason: {reason or 'none given'}.")
        return "cancelled"
    if not pol["can_request_cancel"]:
        raise BookingError("This appointment has already started or passed.")
    try:
        with transaction.atomic():
            BookingChangeRequest.objects.create(booking=b, kind="CANCEL", message=reason[:1000])
    except IntegrityError:
        raise BookingError("You already have a cancellation request waiting for review.")
    log_action(user, "request.cancel", b, f"Cancellation requested for {b.reference}")
    why = "has a payment awaiting verification" if has_open_payments(b) else f"is inside our {pol['cancel_hours']}-hour cancellation window"
    notify_admins("CANCEL_REQUESTED", b, f"Cancellation request: {b.reference}",
                  f"{b.customer_name} asks to cancel (booking {why}). Verified payments to date: GH₵ {b.amount_paid:,.2f}. Message: {reason or 'none'}.")
    notify_customer("CHANGE_REQUEST_RECEIVED", b, f"We received your cancellation request for {b.reference}",
                    "Your booking " + why + ", so Kitty will review your request and reply shortly. Your booking stays as it is until then.")
    return "requested"


@transaction.atomic
def request_reschedule(b, user, new_day, new_session, message="", now=None):
    now = now or timezone.now()
    b = _locked(b)
    pol = policy(b, now)
    if not pol["can_request_reschedule"]:
        raise BookingError(f"Changes must be requested at least {pol['reschedule_hours']} hours before your appointment. Please contact us.")
    if (b.date, b.session_id) == (new_day, new_session.pk):
        raise BookingError("That is your current date and session.")
    info = av.build_schedule(b.resource, new_day, new_day, now).get(new_day)
    if info is None or info.sessions.get(new_session.code) != av.AVAILABLE:
        raise BookingError("That date and session is not available. Please choose another.")
    try:
        with transaction.atomic():
            r = BookingChangeRequest.objects.create(booking=b, kind="RESCHEDULE", requested_date=new_day, requested_session=new_session, message=message[:1000])
    except IntegrityError:
        raise BookingError("You already have a change request waiting for review.")
    log_action(user, "request.reschedule", b, f"Reschedule requested for {b.reference}")
    notify_admins("RESCHEDULE_REQUESTED", b, f"Reschedule request: {b.reference}",
                  f"{b.customer_name} asks to move to {new_day:%A %d %B}, {new_session.name}. Message: {message or 'none'}.")
    notify_customer("CHANGE_REQUEST_RECEIVED", b, f"We received your change request for {b.reference}",
                    f"You asked to move to {new_day:%A %d %B}, {new_session.name}. We will confirm once Kitty has checked. "
                    f"Your current appointment stays in place until then.")
    return r


@transaction.atomic
def decide_request(req, admin, approve, response="", request=None, now=None):
    now = now or timezone.now()
    req = BookingChangeRequest.objects.select_for_update().select_related("booking", "requested_session").get(pk=req.pk)
    if req.state != BookingChangeRequest.State.OPEN:
        raise BookingError("This request has already been handled.")
    b = req.booking
    response = (response or "").strip()
    if not approve and not response:
        raise BookingError("Please tell the customer why the request was declined.")
    if approve:
        if req.kind == "CANCEL":
            cancel_booking(b, admin, req.message or "Cancellation approved", request=request, now=now, by_customer=True)
        else:
            reschedule_booking(b, admin, req.requested_date, req.requested_session, request=request, now=now)
    req.state = BookingChangeRequest.State.APPROVED if approve else BookingChangeRequest.State.DECLINED
    req.admin_response, req.handled_by = response, admin
    req.save()
    log_action(admin, "request.approve" if approve else "request.decline", b, f"{req.get_kind_display()} request on {b.reference}: {response}", request=request)
    b.refresh_from_db()
    if approve:
        if req.kind == "RESCHEDULE":
            pass  # reschedule_booking already emailed the new details
        else:
            pass  # cancel_booking already emailed
    else:
        notify_customer("CHANGE_REQUEST_DECLINED", b, f"About your request for {b.reference}",
                        f"We are sorry, we could not approve your {req.get_kind_display().lower()} request. {response}")
    return req
