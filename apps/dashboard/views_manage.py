from django.contrib import messages
from django.db.models import Count, Q
from django.db.models.deletion import ProtectedError
from django.shortcuts import get_object_or_404, redirect, render

from apps.accounts.models import User
from apps.bookings.models import Booking
from apps.catalog.models import GalleryImage, Service, ServiceCategory
from apps.core.models import AuditLog, BusinessSettings, log_action
from apps.notifications.models import Notification
from apps.payments.models import Payment
from apps.scheduling.models import BookingSession

from .forms import (SETTINGS_GROUPS, CategoryForm, CustomerForm, GalleryForm, ServiceForm, SessionFormSet, SettingsForm)
from .permissions import owner_required, staff_required
from .views_bookings import paginate


# ---- Settings (owner) ------------------------------------------------------
@owner_required
def settings_view(request):
    biz = BusinessSettings.load()
    form = SettingsForm(request.POST or None, instance=biz)
    formset = SessionFormSet(request.POST or None, queryset=BookingSession.objects.order_by("sort_order"))
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        before = {k: str(v) for k, v in form.initial.items() if k in form.changed_data}
        form.save()
        times_before = {s.code: s.start_time.strftime("%H:%M") for s in BookingSession.objects.all()}
        formset.save()
        times_after = {s.code: s.start_time.strftime("%H:%M") for s in BookingSession.objects.all()}
        after = {k: str(form.cleaned_data[k]) for k in form.changed_data}
        if times_before != times_after:
            before["session_times"], after["session_times"] = str(times_before), str(times_after)
        if before or after:
            log_action(request.user, "settings.update", biz, "Business settings changed", before=before, after=after, request=request)
        messages.success(request, "Settings saved. Changes apply to new bookings straight away.")
        return redirect("dashboard:settings")
    groups = [(title, [form[f] for f in fields]) for title, fields in SETTINGS_GROUPS]
    return render(request, "dashboard/settings.html", {"form": form, "groups": groups, "formset": formset, "nav": "settings"})


# ---- Services (owner) ------------------------------------------------------
@owner_required
def services(request):
    cat_form = CategoryForm()
    if request.method == "POST" and request.POST.get("action") == "category":
        cat_form = CategoryForm(request.POST)
        if cat_form.is_valid():
            c = cat_form.save(); log_action(request.user, "category.create", c, f"Added category {c.name}", request=request)
            messages.success(request, "Category added."); return redirect("dashboard:services")
    cats = ServiceCategory.objects.annotate(n=Count("services")).order_by("sort_order", "name")
    items = Service.objects.select_related("category").annotate(booked=Count("bookings")).order_by("category__sort_order", "name")
    return render(request, "dashboard/services.html", {"services": items, "categories": cats, "cat_form": cat_form, "nav": "services"})


@owner_required
def service_edit(request, pk=None):
    obj = get_object_or_404(Service, pk=pk) if pk else None
    before = {"price": str(obj.price), "active": obj.is_active, "duration": obj.duration_minutes} if obj else None
    form = ServiceForm(request.POST or None, request.FILES or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        s = form.save()
        log_action(request.user, "service.update" if obj else "service.create", s, f"{s.name} @ {s.price}", before=before,
                   after={"price": str(s.price), "active": s.is_active, "duration": s.duration_minutes}, request=request)
        messages.success(request, "Service saved."); return redirect("dashboard:services")
    return render(request, "dashboard/service_form.html", {"form": form, "obj": obj, "nav": "services"})


@owner_required
def service_action(request, pk):
    s = get_object_or_404(Service, pk=pk)
    if request.method == "POST":
        a = request.POST.get("action")
        if a == "toggle":
            s.is_active = not s.is_active; s.save(update_fields=["is_active"])
            log_action(request.user, "service.toggle", s, f"{s.name} active={s.is_active}", request=request)
            messages.success(request, f"{s.name} is now {'available' if s.is_active else 'hidden from customers'}.")
        elif a == "delete":
            if s.bookings.exists():
                messages.error(request, f"{s.name} has booking history, so it cannot be deleted. Deactivate it instead.")
            else:
                name = s.name; s.delete(); log_action(request.user, "service.delete", None, f"Deleted {name}", request=request)
                messages.success(request, "Service deleted.")
    return redirect("dashboard:services")


@owner_required
def category_action(request, pk):
    c = get_object_or_404(ServiceCategory, pk=pk)
    if request.method == "POST" and request.POST.get("action") == "delete":
        try:
            c.delete(); messages.success(request, "Category deleted.")
        except ProtectedError:
            messages.error(request, "Move or delete the services in this category first.")
    return redirect("dashboard:services")


# ---- Gallery (owner) -------------------------------------------------------
@owner_required
def gallery(request):
    form = GalleryForm(request.POST or None, request.FILES or None)
    if request.method == "POST":
        a = request.POST.get("action")
        if a in ("feature", "publish", "delete"):
            g = get_object_or_404(GalleryImage, pk=request.POST.get("id"))
            if a == "delete":
                g.delete()
            else:
                f = "is_featured" if a == "feature" else "is_published"; setattr(g, f, not getattr(g, f)); g.save(update_fields=[f])
            return redirect("dashboard:gallery")
        if form.is_valid():
            form.save(); messages.success(request, "Photo added."); return redirect("dashboard:gallery")
    return render(request, "dashboard/gallery.html", {"form": form, "images": GalleryImage.objects.select_related("category"), "nav": "services"})


@owner_required
def gallery_edit(request, pk):
    obj = get_object_or_404(GalleryImage, pk=pk)
    form = GalleryForm(request.POST or None, request.FILES or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        g = form.save()
        log_action(request.user, "gallery.update", g, f"Gallery photo {g.pk} adjusted", after={"focus": [g.focus_x, g.focus_y]}, request=request)
        messages.success(request, "Photo updated."); return redirect("dashboard:gallery")
    return render(request, "dashboard/gallery_edit.html", {"form": form, "obj": obj, "nav": "services"})


# ---- Customers (staff) -----------------------------------------------------
@staff_required
def customers(request):
    q = request.GET.get("q", "").strip()[:60]
    only_repeat = request.GET.get("repeat") == "1"
    qs = User.objects.filter(is_staff=False).select_related("profile").annotate(
        n_bookings=Count("bookings", filter=Q(bookings__status__in=["CONFIRMED", "COMPLETED", "PENDING_VERIFICATION", "RESERVED"]), distinct=True),
        n_done=Count("bookings", filter=Q(bookings__status__in=["CONFIRMED", "COMPLETED"]), distinct=True))
    if q:
        qs = qs.filter(Q(email__icontains=q) | Q(first_name__icontains=q) | Q(last_name__icontains=q) | Q(profile__phone__icontains=q))
    if only_repeat:
        qs = qs.filter(n_done__gte=2)
    page, qs_string = paginate(request, qs.order_by("-date_joined"))
    return render(request, "dashboard/customers.html", {"page": page, "qs": qs_string, "q": q, "repeat": only_repeat, "nav": "customers"})


@staff_required
def customer_detail(request, pk):
    u = get_object_or_404(User.objects.select_related("profile"), pk=pk, is_staff=False)
    p = u.profile
    form = CustomerForm(request.POST or None, initial={"first_name": u.first_name, "last_name": u.last_name, "phone": p.phone, "area": p.area, "address": p.address})
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        before = {"name": u.get_full_name(), "phone": p.phone}
        u.first_name, u.last_name = d["first_name"], d["last_name"]; u.save(update_fields=["first_name", "last_name"])
        p.phone, p.area, p.address = d["phone"], d["area"], d["address"]; p.save()
        log_action(request.user, "customer.update", u, f"Updated {u.email}", before=before, after={"name": u.get_full_name(), "phone": p.phone}, request=request)
        messages.success(request, "Customer details updated."); return redirect("dashboard:customer", pk=u.pk)
    bookings = Booking.objects.filter(customer=u).select_related("service", "session").order_by("-date")
    payments = Payment.objects.filter(booking__customer=u).select_related("booking").order_by("-created_at")
    paid = sum((x.counted_amount for x in payments), 0)
    done = bookings.filter(status__in=["CONFIRMED", "COMPLETED"]).count()
    return render(request, "dashboard/customer_detail.html", {"c": u, "p": p, "form": form, "bookings": bookings, "payments": payments,
                                                              "paid": paid, "repeat": done >= 2, "nav": "customers"})


# ---- Notifications and audit ----------------------------------------------
@staff_required
def notifications(request):
    if request.method == "POST":
        qs = Notification.objects.filter(audience="ADMIN", channel="IN_APP", read_at__isnull=True)
        if request.POST.get("action") == "read" and request.POST.get("id"):
            qs = qs.filter(pk=request.POST["id"])
        from django.utils import timezone
        qs.update(read_at=timezone.now())
        return redirect("dashboard:notifications")
    page, qs_string = paginate(request, Notification.objects.filter(audience="ADMIN", channel="IN_APP").select_related("booking"), 30)
    return render(request, "dashboard/notifications.html", {"page": page, "qs": qs_string, "nav": "notifications"})


@owner_required
def audit(request):
    qs = AuditLog.objects.select_related("actor")
    action = request.GET.get("action", "").strip()
    if action:
        qs = qs.filter(action__startswith=action)
    page, qs_string = paginate(request, qs, 50)
    return render(request, "dashboard/audit.html", {"page": page, "qs": qs_string, "action": action,
                                                    "actions": AuditLog.objects.order_by().values_list("action", flat=True).distinct(), "nav": "audit"})
