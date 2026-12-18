from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, Q, Sum
from django.db.models.functions import Coalesce, TruncDate, TruncMonth
from django.utils import timezone
from django.utils.html import escape
from django.utils.safestring import mark_safe

from apps.accounts.models import User
from apps.bookings.models import Booking
from apps.payments.models import Payment

ZERO = Decimal("0.00")
VERIFIED_AMT = Coalesce("verified_amount", "amount")


def verified_sum(qs):
    return qs.filter(status="VERIFIED").aggregate(s=Sum(VERIFIED_AMT))["s"] or ZERO


def overview(now=None):
    now = now or timezone.now()
    today = timezone.localdate(now)
    live_hold = Q(status__in=["PENDING_VERIFICATION", "CONFIRMED", "COMPLETED"]) | Q(status="RESERVED", reserved_until__gt=now)
    real = Booking.objects.exclude(status="EXPIRED")
    owing = Booking.objects.filter(status__in=["CONFIRMED", "COMPLETED"])
    owed = (owing.aggregate(s=Sum("total_amount"))["s"] or ZERO) - verified_sum(Payment.objects.filter(booking__in=owing))
    return {
        "total": real.count(),
        "today": Booking.objects.filter(date=today).filter(live_hold).count(),
        "upcoming": Booking.objects.filter(date__gt=today).filter(live_hold).exclude(status="COMPLETED").count(),
        "pending": Booking.objects.filter(Q(status="PENDING_VERIFICATION") | Q(status="RESERVED", reserved_until__gt=now)).count(),
        "confirmed": Booking.objects.filter(status="CONFIRMED").count(),
        "cancelled": Booking.objects.filter(status="CANCELLED").count(),
        "to_verify": Payment.objects.filter(status__in=["PENDING", "INFO_REQUESTED"]).count(),
        "revenue": verified_sum(Payment.objects.all()),
        "outstanding": max(owed, ZERO),
        "recent_customers": User.objects.filter(is_staff=False).order_by("-date_joined").select_related("profile")[:6],
        "todays_bookings": Booking.objects.filter(date=today).filter(live_hold).select_related("service", "session").order_by("session__sort_order"),
        "overdue_verifications": Payment.objects.filter(status="PENDING", created_at__lte=now - timedelta(hours=12)).count(),
    }


def bookings_per_day(days=30, now=None):
    now = now or timezone.now()
    start = timezone.localdate(now) - timedelta(days=days - 1)
    rows = dict(Booking.objects.exclude(status="EXPIRED").filter(created_at__date__gte=start)
                .annotate(d=TruncDate("created_at")).values_list("d").annotate(n=Count("pk")))
    labels = [start + timedelta(days=i) for i in range(days)]
    return [(d.strftime("%d %b"), rows.get(d, 0)) for d in labels]


def revenue_per_month(months=6, now=None):
    now = now or timezone.now()
    first = timezone.localdate(now).replace(day=1)
    starts = []
    y, m = first.year, first.month
    for _ in range(months):
        starts.append(first.replace(year=y, month=m)); m -= 1
        if m == 0:
            y, m = y - 1, 12
    starts.reverse()
    rows = {}
    for r in (Payment.objects.filter(status="VERIFIED", verified_at__date__gte=starts[0])
              .annotate(mo=TruncMonth("verified_at")).values("mo").annotate(s=Sum(VERIFIED_AMT))):
        rows[r["mo"].date() if hasattr(r["mo"], "date") else r["mo"]] = r["s"]
    return [(s.strftime("%b %Y"), float(rows.get(s, 0) or 0)) for s in starts]


def _nice_max(value):
    """Round the axis top up so all four gridline labels are tidy whole numbers (4, 8, 20, 400...)."""
    import math
    step = math.ceil(value / 4)
    mag = 10 ** math.floor(math.log10(step)) if step > 0 else 1
    for m in (1, 2, 2.5, 5, 10):
        if step <= m * mag:
            return int(m * mag * 4) if m * mag >= 1 else m * mag * 4
    return step * 4


def bar_chart_svg(data, title, money=False, color="#7A5F00"):
    """Small dependency-free SVG bar chart. data = [(label, value)]."""
    w, h, pad_l, pad_b, pad_t = 640, 220, 44, 34, 18
    mx = _nice_max(max([v for _, v in data] + [1]))
    n = len(data)
    bw = (w - pad_l - 10) / n
    parts = [f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="{escape(title)}" class="chart" xmlns="http://www.w3.org/2000/svg">']
    for i in range(5):
        y = pad_t + (h - pad_b - pad_t) * i / 4
        val = mx * (4 - i) / 4
        parts.append(f'<line x1="{pad_l}" x2="{w}" y1="{y:.1f}" y2="{y:.1f}" stroke="#E8E0C9" stroke-width="1"/>')
        lab = f"{val:,.0f}"
        parts.append(f'<text x="{pad_l - 6}" y="{y + 4:.1f}" text-anchor="end" font-size="10" fill="#6B6458">{lab}</text>')
    step = max(1, n // 8)
    for i, (label, v) in enumerate(data):
        bh = (h - pad_b - pad_t) * (v / mx)
        x = pad_l + i * bw + bw * 0.15
        parts.append(f'<rect x="{x:.1f}" y="{h - pad_b - bh:.1f}" width="{bw * 0.7:.1f}" height="{bh:.1f}" rx="2" fill="{color}"><title>{escape(label)}: {v:,.0f}</title></rect>')
        if i % step == 0 or i == n - 1:
            parts.append(f'<text x="{x + bw * 0.35:.1f}" y="{h - 12}" text-anchor="middle" font-size="10" fill="#6B6458">{escape(label)}</text>')
    parts.append("</svg>")
    return mark_safe("".join(parts))
