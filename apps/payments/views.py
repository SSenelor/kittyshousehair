from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404

from apps.bookings.models import Booking
from apps.bookings.views import _can_view

from .models import Payment
from .receipts import booking_confirmation_pdf, payment_receipt_pdf


def _owned_booking(request, reference):
    b = get_object_or_404(Booking.objects.select_related("service", "session"), reference=reference.upper())
    if not _can_view(request, b):
        raise Http404  # do not reveal that the booking exists
    return b


def evidence(request, pk):
    p = get_object_or_404(Payment.objects.select_related("booking"), pk=pk)
    if not p.evidence or not _can_view(request, p.booking):
        raise Http404
    resp = FileResponse(p.evidence.open("rb"), content_type="image/jpeg")
    resp["Content-Disposition"] = 'inline; filename="evidence.jpg"'
    resp["Cache-Control"] = "private, no-store"
    return resp


def receipt(request, reference, pk):
    b = _owned_booking(request, reference)
    p = get_object_or_404(Payment.objects.select_related("booking__service", "booking__session"), pk=pk, booking=b, status="VERIFIED")
    resp = HttpResponse(payment_receipt_pdf(p), content_type="application/pdf")
    resp["Content-Disposition"] = f'inline; filename="receipt-{p.receipt_number}.pdf"'
    return resp


def confirmation(request, reference):
    b = _owned_booking(request, reference)
    if b.status not in ("CONFIRMED", "COMPLETED"):
        raise Http404
    resp = HttpResponse(booking_confirmation_pdf(b), content_type="application/pdf")
    resp["Content-Disposition"] = f'inline; filename="booking-{b.reference}.pdf"'
    return resp
