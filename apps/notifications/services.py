"""Notification dispatch. Email is the live channel; WhatsApp/SMS adapters can be added to CHANNELS later."""
import logging

from django.conf import settings
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.core.models import BusinessSettings

from .models import Notification

log = logging.getLogger(__name__)


def booking_lines(b):
    when = f"{b.date:%A %d %B %Y}, {b.session.name} from {b.session.start_time:%I:%M %p}"
    lines = [
        f"Booking reference: {b.reference}", f"Service: {b.service.name}", f"When: {when}",
        f"Where: {b.get_location_type_display()}",
        f"Total: GH₵ {b.total_amount:,.2f}", f"Deposit required: GH₵ {b.deposit_required:,.2f}",
        f"Paid and verified: GH₵ {b.amount_paid:,.2f}", f"Outstanding balance: GH₵ {b.balance_due:,.2f}",
        f"Booking status: {b.get_status_display()}",
    ]
    return "\n".join(lines)


def _deliver(pk):
    from .channels import dispatch
    dispatch(Notification.objects.get(pk=pk))


def notify_customer(event, booking, subject, intro):
    link = f"{settings.SITE_URL.rstrip('/')}{reverse('bookings:detail', args=[booking.reference])}"
    body = (f"Hello {booking.customer_name.split()[0]},\n\n{intro}\n\n{booking_lines(booking)}\n\n"
            f"View your booking: {link}\n\nKitty's House Beauty Services")
    first = None
    for channel in settings.NOTIFICATION_CHANNELS:
        n = Notification.objects.create(
            audience="CUSTOMER", recipient=booking.customer, recipient_email=booking.customer_email,
            recipient_phone=booking.customer_phone, channel=channel, event=event, booking=booking, subject=subject, body=body)
        transaction.on_commit(lambda pk=n.pk: _deliver(pk))
        first = first or n
    return first


def notify_admins(event, booking, subject, intro):
    body = f"{intro}\n\n{booking_lines(booking)}\nCustomer: {booking.customer_name} ({booking.customer_phone}, {booking.customer_email})"
    # One in-app item for the dashboard bell (Phase 5) ...
    Notification.objects.create(audience="ADMIN", channel="IN_APP", event=event, booking=booking, subject=subject,
                                body=body, status=Notification.Status.SENT, sent_at=timezone.now())
    # ... and an email to each staff address.
    addresses = set(User.objects.filter(is_staff=True, is_active=True).exclude(email="").values_list("email", flat=True))
    biz_email = BusinessSettings.load().email
    if biz_email:
        addresses.add(biz_email)
    for addr in sorted(addresses):
        n = Notification.objects.create(audience="ADMIN", recipient_email=addr, channel="EMAIL", event=event,
                                        booking=booking, subject=subject, body=body)
        transaction.on_commit(lambda pk=n.pk: _deliver(pk))
