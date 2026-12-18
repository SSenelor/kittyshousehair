"""Timed jobs: expire lapsed holds, warn about expiring holds, send appointment reminders."""
from datetime import timedelta

from django.utils import timezone

from apps.core.models import BusinessSettings
from apps.notifications.services import notify_admins, notify_customer
from apps.scheduling.availability import session_start

from .models import Booking
from .services import expire_stale_holds

EXPIRY_WARNING_MINUTES = 10


def send_expiry_warnings(now=None):
    now = now or timezone.now()
    due = Booking.objects.filter(status="RESERVED", expiry_warning_sent=False, reserved_until__gt=now,
                                 reserved_until__lte=now + timedelta(minutes=EXPIRY_WARNING_MINUTES)).select_related("service", "session")
    n = 0
    for b in due:
        if not Booking.objects.filter(pk=b.pk, expiry_warning_sent=False).update(expiry_warning_sent=True):
            continue  # another worker got it
        left = max(1, int((b.reserved_until - now).total_seconds() // 60))
        notify_customer("HOLD_EXPIRING", b, f"Your slot for {b.reference} expires soon",
                        f"Your slot will be released in about {left} minutes unless we receive your payment reference. "
                        f"Please pay the deposit and submit your reference on your booking page.")
        notify_admins("HOLD_EXPIRING", b, f"Payment window ending: {b.reference}", f"The payment reservation for {b.customer_name} ends in about {left} minutes.")
        n += 1
    return n


def send_reminders(now=None):
    now = now or timezone.now()
    biz = BusinessSettings.load()
    first, second = biz.reminder_hours_first, biz.reminder_hours_second
    sent = 0
    qs = Booking.objects.filter(status="CONFIRMED", date__gte=timezone.localdate(now), date__lte=timezone.localdate(now) + timedelta(days=3)
                                ).select_related("service", "session").filter(reminder_second_sent=False)
    for b in qs:
        hours = (session_start(b.date, b.session) - now).total_seconds() / 3600
        if hours <= 0:
            continue
        due = f"Balance due at your appointment: GH₵ {b.balance_due:,.2f}." if b.balance_due > 0 else "Your booking is paid in full."
        if not b.reminder_first_sent and hours <= first:
            Booking.objects.filter(pk=b.pk).update(reminder_first_sent=True)
            if hours > second:  # booked late? skip the long-range reminder, the short one will follow
                notify_customer("REMINDER", b, f"Reminder: your appointment on {b.date:%A %d %B}",
                                f"This is a reminder of your upcoming appointment. {due}")
                notify_admins("BOOKING_APPROACHING", b, f"Upcoming: {b.reference} on {b.date:%a %d %b}", "An appointment is approaching.")
                sent += 1
        if not b.reminder_second_sent and hours <= second:
            Booking.objects.filter(pk=b.pk).update(reminder_first_sent=True, reminder_second_sent=True)
            notify_customer("REMINDER", b, f"Today: your appointment at {b.session.start_time:%I:%M %p}",
                            f"Your appointment starts soon. {due}")
            sent += 1
    return sent


def run_all(now=None):
    now = now or timezone.now()
    return {"expired": expire_stale_holds(now), "warnings": send_expiry_warnings(now), "reminders": send_reminders(now)}
