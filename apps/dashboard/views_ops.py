from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render

from apps.bookings.changes import decide_request
from apps.bookings.models import BookingChangeRequest
from apps.bookings.services import BookingError
from apps.core.models import log_action
from apps.marketing.models import Promotion, Review

from . import exports, reports
from .forms import ExportForm, PromotionForm, ReportRangeForm
from .permissions import owner_required, staff_required


@staff_required
def requests_view(request):
    if request.method == "POST":
        req = get_object_or_404(BookingChangeRequest, pk=request.POST.get("id"))
        approve = request.POST.get("decision") == "approve"
        try:
            decide_request(req, request.user, approve, request.POST.get("response", ""), request=request)
            messages.success(request, "Request approved and the customer was notified." if approve else "Request declined and the customer was notified.")
        except BookingError as e:
            messages.error(request, str(e))
        return redirect("dashboard:requests")
    qs = BookingChangeRequest.objects.select_related("booking__service", "booking__session", "requested_session", "handled_by")
    return render(request, "dashboard/requests.html", {"open": qs.filter(state="OPEN").order_by("created_at"),
                                                       "recent": qs.exclude(state="OPEN").order_by("-updated_at")[:15], "nav": "requests"})


@staff_required
def reviews_view(request):
    if request.method == "POST":
        r = get_object_or_404(Review, pk=request.POST.get("id"))
        a = request.POST.get("action")
        if a == "delete":
            r.delete()
        elif a in ("publish", "unpublish"):
            r.is_published = a == "publish"; r.save(update_fields=["is_published"])
            log_action(request.user, f"review.{a}", r, f"Review {r.pk} {a}ed", request=request)
        return redirect("dashboard:reviews")
    qs = Review.objects.select_related("user", "booking__service")
    return render(request, "dashboard/reviews.html", {"pending": qs.filter(is_published=False), "published": qs.filter(is_published=True), "nav": "reviews"})


@owner_required
def promotions(request):
    if request.method == "POST":
        p = get_object_or_404(Promotion, pk=request.POST.get("id"))
        a = request.POST.get("action")
        if a == "toggle":
            p.is_active = not p.is_active; p.save(update_fields=["is_active"])
        elif a == "delete":
            if p.times_used or p.bookings.exists():
                messages.error(request, "This code has been used. Deactivate it instead of deleting.")
            else:
                p.delete(); messages.success(request, "Promotion deleted.")
        return redirect("dashboard:promotions")
    return render(request, "dashboard/promotions.html", {"promos": Promotion.objects.all(), "nav": "promotions"})


@owner_required
def promotion_edit(request, pk=None):
    obj = get_object_or_404(Promotion, pk=pk) if pk else None
    form = PromotionForm(request.POST or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        p = form.save(); log_action(request.user, "promotion.save", p, f"Promotion {p.code}", request=request)
        messages.success(request, "Promotion saved."); return redirect("dashboard:promotions")
    return render(request, "dashboard/promotion_form.html", {"form": form, "obj": obj, "nav": "promotions"})


@owner_required
def reports_view(request):
    d0, d1 = reports.default_range()
    form = ReportRangeForm(request.GET or None)
    if form.is_valid():
        d0, d1 = form.cleaned_data["date_from"] or d0, form.cleaned_data["date_to"] or d1
    from . import stats
    data = reports.build(d0, d1)
    charts = {"revenue": stats.bar_chart_svg(data["monthly"] or [("-", 0)], "Verified revenue by month", money=True),
              "customers": stats.bar_chart_svg(data["new_by_month"] or [("-", 0)], "New customers by month")}
    return render(request, "dashboard/reports.html", {"d": data, "d0": d0, "d1": d1, "form": form, "charts": charts, "nav": "reports"})


@owner_required
def export_view(request):
    form = ExportForm(request.GET or None)
    if request.GET and form.is_valid():
        c = form.cleaned_data
        resp, n = exports.render(c["kind"], c["fmt"], c["date_from"], c["date_to"])
        log_action(request.user, "export", None, f"Exported {n} {c['kind']} rows as {c['fmt']}", request=request)
        return resp
    return render(request, "dashboard/export.html", {"form": form, "nav": "export"})
