"""Analytics. Definitions are stated on the page so the numbers are never ambiguous."""
from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, Q, Sum
from django.db.models.functions import Coalesce, TruncMonth
from django.utils import timezone

from apps.accounts.models import User
from apps.bookings.models import Booking
from apps.payments.models import Payment

REAL = ["PENDING_VERIFICATION", "CONFIRMED", "COMPLETED"]  # bookings that really happened or will
ZERO = Decimal("0.00")


def default_range(today=None):
    today = today or timezone.localdate()
    return today - timedelta(days=89), today


def _pct(a, b):
    return round(100 * a / b, 1) if b else 0.0


def build(date_from, date_to):
    bk = Booking.objects.filter(date__range=(date_from, date_to))
    counted = bk.filter(Q(status__in=REAL) | Q(status="RESERVED"))
    pay = Payment.objects.filter(status="VERIFIED", verified_at__date__range=(date_from, date_to))
    amount = Coalesce("verified_amount", "amount")

    popular = list(counted.values("service__name").annotate(n=Count("pk")).order_by("-n", "service__name")[:8])
    profitable = list(Payment.objects.filter(status="VERIFIED", booking__date__range=(date_from, date_to))
                      .values("booking__service__name").annotate(total=Sum(amount), n=Count("booking", distinct=True)).order_by("-total")[:8])
    monthly = [(r["m"].strftime("%b %Y"), float(r["t"])) for r in
               pay.annotate(m=TruncMonth("verified_at")).values("m").annotate(t=Sum(amount)).order_by("m")]
    new_by_month = [(r["m"].strftime("%b %Y"), r["n"]) for r in
                    User.objects.filter(is_staff=False, date_joined__date__range=(date_from, date_to))
                    .annotate(m=TruncMonth("date_joined")).values("m").annotate(n=Count("pk")).order_by("m")]
    sessions = {r["session__name"]: r["n"] for r in counted.values("session__name").annotate(n=Count("pk"))}
    locations = {r["location_type"]: r["n"] for r in counted.values("location_type").annotate(n=Count("pk"))}
    loc_rev = {r["booking__location_type"]: r["t"] for r in Payment.objects.filter(status="VERIFIED", booking__date__range=(date_from, date_to))
               .values("booking__location_type").annotate(t=Sum(amount))}

    cancelled = bk.filter(status="CANCELLED").count()
    considered = bk.exclude(status__in=["EXPIRED", "RESERVED"]).count()
    # Repeat rate: of customers (by email) with a confirmed/completed booking in range, how many have 2 or more (all time)
    emails = list(bk.filter(status__in=["CONFIRMED", "COMPLETED"]).values_list("customer_email", flat=True).distinct())
    lower = {e.lower() for e in emails}
    repeat = 0
    if lower:
        counts = (Booking.objects.filter(status__in=["CONFIRMED", "COMPLETED"]).values("customer_email").annotate(n=Count("pk")))
        per = {}
        for r in counts:
            per[r["customer_email"].lower()] = per.get(r["customer_email"].lower(), 0) + r["n"]
        repeat = sum(1 for e in lower if per.get(e, 0) >= 2)
    return {
        "popular": popular, "profitable": profitable, "monthly": monthly, "new_by_month": new_by_month,
        "new_total": sum(n for _, n in new_by_month), "sessions": sessions, "locations": locations,
        "loc_rev": {k: v or ZERO for k, v in loc_rev.items()}, "revenue": pay.aggregate(s=Sum(amount))["s"] or ZERO,
        "cancelled": cancelled, "considered": considered, "cancel_rate": _pct(cancelled, considered),
        "customers": len(lower), "repeat": repeat, "repeat_rate": _pct(repeat, len(lower)),
    }
