"""CSV and Excel exports. Cells that could be run as spreadsheet formulas are neutralised."""
import csv
import io

from django.db.models import Count, Q
from django.http import HttpResponse
from django.utils import timezone

from apps.accounts.models import User
from apps.bookings.models import Booking
from apps.payments.models import Payment

DANGEROUS = ("=", "+", "-", "@", "\t", "\r")


def safe(v):
    if v is None:
        return ""
    if isinstance(v, str) and v.startswith(DANGEROUS):
        return "'" + v
    return v


def _dt(v):
    return timezone.localtime(v).strftime("%Y-%m-%d %H:%M") if v else ""


def bookings_rows(d_from, d_to):
    qs = Booking.objects.select_related("service", "session").order_by("date", "session__sort_order")
    if d_from:
        qs = qs.filter(date__gte=d_from)
    if d_to:
        qs = qs.filter(date__lte=d_to)
    head = ["Reference", "Date", "Session", "Status", "Customer", "Email", "Phone", "Service", "Location", "Area", "Base price", "Night surcharge",
            "Home fee", "Discount", "Total", "Deposit required", "Paid (verified)", "Balance", "Created"]
    return head, [[b.reference, b.date.isoformat(), b.session.name, b.get_status_display(), b.customer_name, b.customer_email, b.customer_phone,
                   b.service.name, b.get_location_type_display(), b.home_area, b.base_price, b.night_surcharge, b.home_surcharge, b.discount,
                   b.total_amount, b.deposit_required, b.amount_paid, b.balance_due, _dt(b.created_at)] for b in qs]


def customers_rows(d_from, d_to):
    qs = User.objects.filter(is_staff=False).select_related("profile").annotate(
        n=Count("bookings", filter=Q(bookings__status__in=["CONFIRMED", "COMPLETED"]), distinct=True)).order_by("date_joined")
    if d_from:
        qs = qs.filter(date_joined__date__gte=d_from)
    if d_to:
        qs = qs.filter(date_joined__date__lte=d_to)
    head = ["Name", "Email", "Phone", "Area", "Joined", "Confirmed/completed bookings", "Repeat customer", "Loyalty points", "Referral code"]
    return head, [[u.get_full_name(), u.email, u.profile.phone, u.profile.area, _dt(u.date_joined), u.n, "Yes" if u.n >= 2 else "No",
                   u.profile.loyalty_balance, u.profile.referral_code] for u in qs]


def payments_rows(d_from, d_to):
    qs = Payment.objects.select_related("booking__service", "verified_by").order_by("paid_at")
    if d_from:
        qs = qs.filter(paid_at__date__gte=d_from)
    if d_to:
        qs = qs.filter(paid_at__date__lte=d_to)
    head = ["Receipt", "Booking", "Customer", "Service", "Payment reference", "Method", "Kind", "Declared", "Verified amount", "Status", "Paid at",
            "Verified at", "Verified by", "Recorded by staff"]
    return head, [[p.receipt_number, p.booking.reference, p.booking.customer_name, p.booking.service.name, p.reference, p.get_method_display(),
                   p.get_kind_display(), p.amount, p.verified_amount if p.verified_amount is not None else "", p.get_status_display(), _dt(p.paid_at),
                   _dt(p.verified_at), str(p.verified_by or ""), "Yes" if p.recorded_by_staff else "No"] for p in qs]


BUILDERS = {"bookings": bookings_rows, "customers": customers_rows, "payments": payments_rows}


def render(kind, fmt, d_from, d_to):
    head, rows = BUILDERS[kind](d_from, d_to)
    rows = [[safe(c) for c in r] for r in rows]
    stamp = timezone.localdate().strftime("%Y%m%d")
    name = f"kittys-house-{kind}-{stamp}.{fmt}"
    if fmt == "csv":
        buf = io.StringIO()
        def cell(c):
            return f"{c:.2f}" if hasattr(c, "as_tuple") else c
        w = csv.writer(buf); w.writerow(head); w.writerows([[cell(c) for c in r] for r in rows])
        resp = HttpResponse("\ufeff" + buf.getvalue(), content_type="text/csv; charset=utf-8")  # BOM so Excel reads UTF-8
    else:
        from openpyxl import Workbook
        from openpyxl.styles import Font
        wb = Workbook(); ws = wb.active; ws.title = kind.capitalize()
        ws.append(head)
        for c in ws[1]:
            c.font = Font(bold=True)
        for r in rows:
            ws.append([float(c) if hasattr(c, "as_tuple") else c for c in r])
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = min(40, max(10, max(len(str(c.value or "")) for c in col) + 2))
        buf = io.BytesIO(); wb.save(buf)
        resp = HttpResponse(buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="{name}"'
    return resp, len(rows)
