from django.contrib import messages
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render

from apps.payments.forms import ReasonForm, VerifyForm
from apps.payments.models import Payment
from apps.payments.services import PaymentError, reject_payment, request_info, verify_payment

from .permissions import staff_required


INFO_LABEL = "What do you need from the customer?"


def _info_form(*a):
    f = ReasonForm(*a)
    f.fields["reason"].label = INFO_LABEL
    return f


@staff_required
def home(request):
    from . import stats
    return render(request, "dashboard/home.html", {
        "s": stats.overview(),
        "chart_bookings": stats.bar_chart_svg(stats.bookings_per_day(30), "Bookings requested per day, last 30 days"),
        "chart_revenue": stats.bar_chart_svg(stats.revenue_per_month(6), "Verified revenue per month", money=True),
        "nav": "home"})


@staff_required
def payments_list(request):
    status = request.GET.get("status", "PENDING")
    q = request.GET.get("q", "").strip()[:60]
    qs = Payment.objects.select_related("booking__service", "booking__session")
    if status != "ALL":
        qs = qs.filter(status=status)
    if q:
        qs = qs.filter(Q(reference__icontains=q) | Q(booking__reference__icontains=q) | Q(booking__customer_name__icontains=q)
                       | Q(booking__customer_email__icontains=q) | Q(booking__customer_phone__icontains=q))
    tabs = [("PENDING", "Pending"), ("INFO_REQUESTED", "Info requested"), ("VERIFIED", "Verified"), ("REJECTED", "Rejected"), ("ALL", "All")]
    totals = dict(Payment.objects.values_list("status").annotate(n=Count("pk")))
    return render(request, "dashboard/payments_list.html", {
        "payments": qs.order_by("created_at")[:200] if status in ("PENDING", "INFO_REQUESTED") else qs.order_by("-created_at")[:200],
        "status": status, "q": q, "tabs": [(k, v, totals.get(k, sum(totals.values()) if k == "ALL" else 0)) for k, v in tabs], "nav": "payments"})


@staff_required
def payment_detail(request, pk):
    p = get_object_or_404(Payment.objects.select_related("booking__service", "booking__session", "verified_by"), pk=pk)
    b = p.booking
    verify_form = VerifyForm(initial={"amount": p.amount})
    reject_form, info_form = ReasonForm(), _info_form()
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "verify":
                verify_form = VerifyForm(request.POST)
                if verify_form.is_valid():
                    verify_payment(p, request.user, verify_form.cleaned_data["amount"], verify_form.cleaned_data["note"], request=request)
                    messages.success(request, "Payment verified." + (" The booking is now confirmed." if b.__class__.objects.get(pk=b.pk).status == "CONFIRMED" else ""))
                    return redirect("dashboard:payments")
            elif action in ("reject", "info"):
                form = ReasonForm(request.POST)
                if action == "reject":
                    reject_form = form
                else:
                    info_form = form
                    form.fields["reason"].label = INFO_LABEL
                if form.is_valid():
                    (reject_payment if action == "reject" else request_info)(p, request.user, form.cleaned_data["reason"], request=request)
                    messages.success(request, "Payment rejected and the customer was notified." if action == "reject" else "Information requested from the customer.")
                    return redirect("dashboard:payments")
        except PaymentError as e:
            messages.error(request, str(e))
            return redirect("dashboard:payment", pk=p.pk)
    return render(request, "dashboard/payment_detail.html", {
        "p": p, "b": b, "verify_form": verify_form, "reject_form": reject_form, "info_form": info_form,
        "history": p.verifications.select_related("admin"), "open": p.status in ("PENDING", "INFO_REQUESTED"), "nav": "payments"})
