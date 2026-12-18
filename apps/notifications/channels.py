"""Delivery channels. Email is live. WhatsApp and SMS are deliberately NOT implemented: they need a provider account.

To add one, write a function `send(notification)` that delivers the message or raises, and register it in CHANNELS.
Then list the channel in the NOTIFICATION_CHANNELS setting (env var NOTIFICATION_CHANNELS=EMAIL,WHATSAPP).
Every message is stored as a Notification row first, so a failed or unconfigured channel is visible in the admin and never
blocks a booking.
"""
import logging

from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone

log = logging.getLogger(__name__)


class ChannelNotConfigured(Exception):
    pass


def send_email(n):
    if not n.recipient_email:
        raise ChannelNotConfigured("No email address for this recipient")
    send_mail(n.subject, n.body, settings.DEFAULT_FROM_EMAIL, [n.recipient_email], fail_silently=False)


def send_whatsapp(n):
    # Integration point for the WhatsApp Business Cloud API (needs META access token and phone-number ID).
    # Not implemented or tested: add the HTTP call here once you have credentials.
    raise ChannelNotConfigured("WhatsApp delivery is not configured")


def send_sms(n):
    raise ChannelNotConfigured("SMS delivery is not configured")


CHANNELS = {"EMAIL": send_email, "WHATSAPP": send_whatsapp, "SMS": send_sms}


def dispatch(n):
    """Deliver one stored Notification through its channel and record the outcome. Never raises."""
    handler = CHANNELS.get(n.channel)
    try:
        if handler is None:
            raise ChannelNotConfigured(f"Unknown channel {n.channel}")
        handler(n)
        n.status, n.sent_at, n.error = "SENT", timezone.now(), ""
    except ChannelNotConfigured as exc:
        n.status, n.error = "FAILED", str(exc)[:250]
    except Exception as exc:
        log.exception("Notification delivery failed (%s)", n.channel)
        n.status, n.error = "FAILED", str(exc)[:250]
    n.save(update_fields=["status", "sent_at", "error"])
