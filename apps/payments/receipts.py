"""PDF receipts and booking confirmations (ReportLab). Standard PDF fonts lack the cedi sign, so amounts use 'GHS'."""
import io
from pathlib import Path

from django.conf import settings
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from apps.core.models import BusinessSettings

GOLD = colors.HexColor("#7A5F00")
LINE = colors.HexColor("#E8E0C9")
WASH = colors.HexColor("#F7F1DE")
LOGO = Path(settings.BASE_DIR) / "static" / "img" / "logo-full.png"


def money(x):
    return f"GHS {x:,.2f}"


def _styles():
    ss = getSampleStyleSheet()
    return {
        "h": ParagraphStyle("h", parent=ss["Title"], fontName="Times-Roman", fontSize=24, leading=30, textColor=GOLD, alignment=0, spaceAfter=6),
        "sub": ParagraphStyle("sub", parent=ss["Normal"], fontSize=9.5, textColor=colors.HexColor("#6B6458")),
        "n": ParagraphStyle("n", parent=ss["Normal"], fontSize=10.5, leading=14),
        "small": ParagraphStyle("small", parent=ss["Normal"], fontSize=8.5, textColor=colors.HexColor("#6B6458"), leading=11),
    }


def _header(biz, title, st):
    items = []
    if LOGO.exists():
        img = Image(str(LOGO), width=46 * mm, height=46 * mm * 1152 / 1864)
        img.hAlign = "LEFT"
        items.append(img)
    items += [Spacer(1, 6 * mm), Paragraph(title, st["h"])]
    contact = " | ".join(x for x in [biz.address, biz.phone, biz.email] if x)
    if contact:
        items.append(Paragraph(contact, st["sub"]))
    items.append(Spacer(1, 6 * mm))
    return items


def _kv(rows, st):
    data = [[Paragraph(f"<font color='#6B6458'>{k}</font>", st["n"]), Paragraph(v, st["n"])] for k, v in rows]
    t = Table(data, colWidths=[48 * mm, 118 * mm])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE),
                           ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    return t


def _money_table(b):
    rows = [["Description", "Amount"], [b.service.name, money(b.base_price)]]
    if b.night_surcharge:
        rows.append(["Night session surcharge", money(b.night_surcharge)])
    if b.home_surcharge:
        rows.append(["Home service fee", money(b.home_surcharge)])
    if b.discount:
        rows.append(["Discount", "- " + money(b.discount)])
    rows.append(["Total", money(b.total_amount)])
    t = Table(rows, colWidths=[116 * mm, 50 * mm])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), WASH), ("TEXTCOLOR", (0, 0), (-1, 0), GOLD),
                           ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                           ("ALIGN", (1, 0), (1, -1), "RIGHT"), ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE),
                           ("FONTSIZE", (0, 0), (-1, -1), 10), ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    return t


def _build(story):
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=22 * mm, rightMargin=22 * mm, topMargin=18 * mm, bottomMargin=18 * mm,
                      title="Kitty's House", author="Kitty's House Beauty Services").build(story)
    return buf.getvalue()


def _when(b):
    return f"{b.date:%A, %d %B %Y}, {b.session.name} from {b.session.start_time:%I:%M %p}"


def payment_receipt_pdf(payment):
    b, biz, st = payment.booking, BusinessSettings.load(), _styles()
    amt = payment.counted_amount
    story = _header(biz, "Payment receipt", st) + [_kv([
        ("Receipt number", payment.receipt_number), ("Date verified", f"{timezone.localtime(payment.verified_at):%d %B %Y, %I:%M %p}"),
        ("Received from", b.customer_name), ("Booking reference", b.reference), ("Service", b.service.name), ("Appointment", _when(b)),
        ("Payment method", payment.get_method_display()), ("Payment reference", payment.reference),
        ("Amount received", f"<b>{money(amt)}</b>")], st), Spacer(1, 8 * mm), _money_table(b), Spacer(1, 5 * mm),
        _kv([("Paid and verified to date", money(b.amount_paid)), ("Outstanding balance", f"<b>{money(b.balance_due)}</b>")], st),
        Spacer(1, 10 * mm), Paragraph("Thank you for choosing Kitty's House Beauty Services. Your hair fantasy is my art.", st["small"])]
    return _build(story)


def booking_confirmation_pdf(b):
    biz, st = BusinessSettings.load(), _styles()
    rows = [("Booking reference", f"<b>{b.reference}</b>"), ("Status", b.get_status_display()), ("Name", b.customer_name),
            ("Contact", f"{b.customer_email}, {b.customer_phone}"), ("Service", f"{b.service.name} (about {b.service.duration_display})"),
            ("Appointment", _when(b)),
            ("Location", f"Home service: {b.home_address}, {b.home_area}" if b.location_type == "HOME" else "At the salon" + (f", {biz.address}" if biz.address else ""))]
    story = _header(biz, "Booking confirmation", st) + [_kv(rows, st), Spacer(1, 8 * mm), _money_table(b), Spacer(1, 5 * mm), _kv([
        ("Deposit required", money(b.deposit_required)), ("Paid and verified", money(b.amount_paid)),
        ("Outstanding balance", f"<b>{money(b.balance_due)}</b>")], st), Spacer(1, 8 * mm),
        Paragraph(f"Cancellations and changes: please contact us at least {biz.cancellation_hours} hours before your appointment.", st["small"])]
    return _build(story)
