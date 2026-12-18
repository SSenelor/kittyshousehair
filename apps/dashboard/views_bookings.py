from django.utils import timezone

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import DecimalField, F, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404, redirect, render

from apps.bookings.models import Booking
from apps.bookings.services import BookingError, cancel_booking, complete_booking, confirm_booking, reschedule_booking
from apps.core.models import log_action
from apps.payments.forms import StaffPaymentForm
from apps.payments.services import PaymentError, record_staff_payment

from .forms import BookingFilterForm, CancelForm, NoteForm, RescheduleForm
from .permissions import staff_required


def paginate(request, qs, per=25):
    page = Paginator(qs, per).get_page(request.GET.get("page"))
    qd = request.GET.copy(); qd.pop("page", None)
    return page, qd.urlencode()


def bookings_with_paid():
    paid = Coalesce(Sum(Coalesce("payments__verified_amount", "payments__amount"), filter=Q(payments__status="VERIFIED")),
                    Value(0), output_field=DecimalField(max_digits=12, decimal_places=2))
    return Booking.objects.select_related("service", "session").annotate(paid=paid)


@staff_required
def bookings_list(request):
    form = BookingFilterForm(request.GET or None)
    qs = bookings_with_paid()
    if form.is_valid():
        d = form.cleaned_data
        if d["q"]:
            t = d["q"].strip()
            qs = qs.filter(Q(reference__icontains=t) | Q(customer_name__icontains=t) | Q(customer_email__icontains=t)
                           | Q(customer_phone__icontains=t) | Q(service__name__icontains=t))
        if d["status"]:
            qs = qs.filter(status=d["status"])
        if d["service"]:
            qs = qs.filter(service=d["service"])
        if d["session"]:
            qs = qs.filter(session=d["session"])
        if d["date_from"]:
            qs = qs.filter(date__gte=d["date_from"])
        if d["date_to"]:
            qs = qs.filter(date__lte=d["date_to"])
        pay = d["payment"]
        if pay == "UNPAID":
            qs = qs.filter(paid=0)
        elif pay == "PART":
            qs = qs.filter(paid__gt=0, paid__lt=F("deposit_required"))
        elif pay == "DEPOSIT":
            qs = qs.filter(paid__gte=F("deposit_required"), paid__lt=F("total_amount"), paid__gt=0)
        elif pay == "PAID":
            qs = qs.filter(paid__gte=F("total_amount"), total_amount__gt=0)
    elif not request.GET:
        pass
    page, qs_string = paginate(request, qs.order_by("-date", "session__sort_order", "-pk"))
    return render(request, "dashboard/bookings_list.html", {"form": form, "page": page, "qs": qs_string, "nav": "bookings"})


@staff_required
def booking_detail(request, reference):
    b = get_object_or_404(Booking.objects.select_related("service", "session", "resource"), reference=reference.upper())
    pay_form = StaffPaymentForm(initial={"amount": b.balance_due, "method": "CASH"})
    cancel_form, resched_form = CancelForm(), RescheduleForm(initial={"date": b.date, "session": b.session})
    note_form = NoteForm(initial={"internal_notes": b.internal_notes})
    if request.method == "POST":
        a = request.POST.get("action")
        try:
            if a == "record":
                pay_form = StaffPaymentForm(request.POST)
                if pay_form.is_valid():
                    d = pay_form.cleaned_data
                    record_staff_payment(b, request.user, d["amount"], d["method"], d["reference"], note=d["note"], request=request)
                    messages.success(request, "Payment recorded.")
                    return redirect("dashboard:booking", reference=b.reference)
            elif a == "confirm":
                confirm_booking(b, request.user, request=request); messages.success(request, "Booking confirmed."); return redirect("dashboard:booking", reference=b.reference)
            elif a == "complete":
                complete_booking(b, request.user, request=request); messages.success(request, "Marked as completed."); return redirect("dashboard:booking", reference=b.reference)
            elif a == "cancel":
                cancel_form = CancelForm(request.POST)
                if cancel_form.is_valid():
                    cancel_booking(b, request.user, cancel_form.cleaned_data["reason"], request=request)
                    messages.success(request, "Booking cancelled, the slot was released and the customer was notified.")
                    return redirect("dashboard:booking", reference=b.reference)
            elif a == "reschedule":
                resched_form = RescheduleForm(request.POST)
                if resched_form.is_valid():
                    reschedule_booking(b, request.user, resched_form.cleaned_data["date"], resched_form.cleaned_data["session"], request=request)
                    messages.success(request, "Booking rescheduled and the customer was notified.")
                    return redirect("dashboard:booking", reference=b.reference)
            elif a == "note":
                note_form = NoteForm(request.POST)
                if note_form.is_valid():
                    old = b.internal_notes
                    b.internal_notes = note_form.cleaned_data["internal_notes"]; b.save(update_fields=["internal_notes", "updated_at"])
                    log_action(request.user, "booking.note", b, f"Notes updated on {b.reference}", before={"notes": old}, after={"notes": b.internal_notes}, request=request)
                    messages.success(request, "Notes saved."); return redirect("dashboard:booking", reference=b.reference)
        except (BookingError, PaymentError) as e:
            messages.error(request, str(e))
            if a not in ("record",):
                return redirect("dashboard:booking", reference=b.reference)
            pay_form.add_error(None, str(e))
    b.refresh_from_db()
    live = b.status in ("RESERVED", "PENDING_VERIFICATION", "CONFIRMED")
    return render(request, "dashboard/booking_detail.html", {
        "b": b, "payments": b.payments.select_related("verified_by").order_by("-created_at"), "form": pay_form, "cancel_form": cancel_form,
        "resched_form": resched_form, "note_form": note_form, "live": live,
        "can_confirm": b.status in ("RESERVED", "PENDING_VERIFICATION") and b.deposit_satisfied,
        "can_complete": b.status == "CONFIRMED" and b.date <= timezone.localdate(),
        "open_payments": b.payments.filter(status__in=["PENDING", "INFO_REQUESTED"]).count(),
        "change_requests": b.change_requests.all(), "nav": "bookings"})
