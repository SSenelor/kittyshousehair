from decimal import Decimal, InvalidOperation

from django import template
from django.conf import settings

register = template.Library()


@register.filter
def money(value):
    """Format a number as Ghana Cedis, e.g. GH₵ 1,250.00 (drops .00 when whole is requested via money_short)."""
    try:
        d = Decimal(value)
    except (InvalidOperation, TypeError):
        return value
    return f"{settings.CURRENCY_SYMBOL} {d:,.2f}"


@register.filter
def money_short(value):
    try:
        d = Decimal(value)
    except (InvalidOperation, TypeError):
        return value
    return f"{settings.CURRENCY_SYMBOL} {d:,.0f}" if d == d.to_integral() else f"{settings.CURRENCY_SYMBOL} {d:,.2f}"


@register.filter
def stars(value):
    try:
        n = int(value)
    except (TypeError, ValueError):
        return ""
    return "★" * n + "☆" * (5 - n)
