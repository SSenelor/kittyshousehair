import calendar
from datetime import date, timedelta

from django.contrib import messages
from django.db import OperationalError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from apps.catalog.models import Service, ServiceCategory
from apps.core import ratelimit
from apps.core.models import BusinessSettings
from apps.core.validators import normalize_phone
from apps.marketing.models import Promotion
from apps.scheduling import availability as av
from apps.scheduling.models import BookingSession

from . import pricing, wizard
from .forms import DetailsForm, LocationForm, LookupForm
from .models import Booking
from .services import BookingError, SlotUnavailable, create_reservation


def _service(d):
    return Service.objects.filter(slug=d.get("service"), is_active=True).select_related("category").first()


def _session_obj(d):
    return BookingSession.objects.filter(code=d.get("session")).first()


def _parse_day(s):
    try:
        return date.fromisoformat(s)
    except (TypeError, ValueError):
        return None


def _promo(d):
    code = d.get("promo")
    return Promotion.objects.filter(code=code).first() if code else None


def _ctx(request, step, d, **extra):
    """Shared context: stepper and running summary."""
    biz = BusinessSettings.load()
    service, sess = _service(d), _session_obj(d)
    q = None
    pts = int(d.get("points") or 0) if request.user.is_authenticated else 0
    if service and d.get("location") and sess:
        try:
            q = pricing.quote(service, sess, d["location"], biz, _promo(d), pts)
        except pricing.PromoError:
            q = pricing.quote(service, sess, d["location"], biz, None, pts)
    idx = wizard.STEPS.index(step)
    ctx = {
        "step": step, "stepper": [(i + 1, wizard.STEP_LABELS[s], i < idx, i == idx) for i, s in enumerate(wizard.STEPS)],
        "wiz": d, "service": service, "sess": sess, "chosen_day": _parse_day(d.get("date")), "quote": q,
    }
    ctx.update(extra)
    return ctx


# ---- Step 1: service ------------------------------------------------------
def start(request):
    slug = request.GET.get("service")
    if slug:
        s = Service.objects.filter(slug=slug, is_active=True).first()
        if s:
            wizard.reset(request)
            wizard.save(request, {"service": s.slug})
            return redirect("bookings:location")
    d = wizard.get(request)
    if d.get("done"):
        wizard.reset(request)
        d = {}
    if request.method == "POST":
        s = Service.objects.filter(slug=request.POST.get("service"), is_active=True).first()
        if not s:
            messages.error(request, "Please choose one of the services.")
        else:
            wizard.update(request, service=s.slug)
            return redirect("bookings:location")
    cats = ServiceCategory.objects.filter(services__is_active=True).distinct().prefetch_related("services")
    for c in cats:
        c.active_services = [s for s in c.services.all() if s.is_active]
    return render(request, "bookings/step_service.html", _ctx(request, "service", d, categories=cats))


# ---- Step 2: location -----------------------------------------------------
def location(request):
    d, back = wizard.guard(request, "location")
    if back:
        return back
    initial = {"location": d.get("location", "SALON"), "home_address": d.get("home_address", ""),
               "home_area": d.get("home_area", ""), "home_directions": d.get("home_directions", ""),
               "home_map_link": d.get("home_map_link", ""), "home_contact_phone": d.get("home_contact_phone", ""),
               "home_lat": d.get("home_lat", ""), "home_lng": d.get("home_lng", "")}
    if request.user.is_authenticated and not initial["home_address"]:
        p = request.user.profile
        initial.update(home_address=p.address, home_area=p.area, home_contact_phone=p.phone)
    form = LocationForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        c = form.cleaned_data
        wizard.update(request, location=c["location"], home_address=c["home_address"].strip(), home_area=c["home_area"].strip(),
                      home_directions=c["home_directions"].strip(), home_map_link=c["home_map_link"],
                      home_contact_phone=c["home_contact_phone"],
                      home_lat=str(c["home_lat"]) if c["home_lat"] is not None else "",
                      home_lng=str(c["home_lng"]) if c["home_lng"] is not None else "")
        return redirect("bookings:date")
    biz = BusinessSettings.load()
    return render(request, "bookings/step_location.html", _ctx(request, "location", d, form=form, biz_home_fee=biz.home_service_surcharge))


# ---- Step 3: date (server-rendered calendar) ------------------------------
def date_step(request):
    d, back = wizard.guard(request, "date")
    if back:
        return back
    biz = BusinessSettings.load()
    resource = av.default_resource()
    today = timezone.localdate()
    if request.method == "POST":
        day = _parse_day(request.POST.get("date"))
        info = av.build_schedule(resource, day, day)[day] if day and resource else None
        if info is None or not info.bookable:
            messages.error(request, "That date is not available. Please pick one of the open dates.")
        else:
            if d.get("date") != day.isoformat():
                d.pop("session", None)
            d["date"] = day.isoformat()
            wizard.save(request, d)
            return redirect("bookings:session")
    last_day = today + timedelta(days=biz.max_booking_days_ahead)
    try:
        y, m = (int(x) for x in request.GET.get("m", "").split("-"))
        month_start = date(y, m, 1)
    except ValueError:
        chosen = _parse_day(d.get("date"))
        month_start = (chosen or today).replace(day=1)
    month_start = min(max(month_start, today.replace(day=1)), last_day.replace(day=1))
    weeks_raw = calendar.Calendar(firstweekday=0).monthdatescalendar(month_start.year, month_start.month)
    sched = av.build_schedule(resource, weeks_raw[0][0], weeks_raw[-1][-1]) if resource else {}
    weeks = []
    for w in weeks_raw:
        row = []
        for day in w:
            info = sched.get(day)
            row.append({"date": day, "in_month": day.month == month_start.month, "status": info.status if info else "CLOSED",
                        "bookable": bool(info and info.bookable), "selected": d.get("date") == day.isoformat()})
        weeks.append(row)
    prev_m = (month_start.replace(day=1) - timedelta(days=1)).replace(day=1)
    next_m = (month_start.replace(day=28) + timedelta(days=4)).replace(day=1)
    return render(request, "bookings/step_date.html", _ctx(
        request, "date", d, weeks=weeks, month_start=month_start,
        prev_month=prev_m if prev_m >= today.replace(day=1) else None,
        next_month=next_m if next_m <= last_day.replace(day=1) else None,
        weekdays=["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"], no_resource=resource is None))


# ---- Step 4: session ------------------------------------------------------
def session_step(request):
    d, back = wizard.guard(request, "session")
    if back:
        return back
    day, service, biz, resource = _parse_day(d["date"]), _service(d), BusinessSettings.load(), av.default_resource()
    if not (day and service and resource):
        return redirect("bookings:date")
    info = av.build_schedule(resource, day, day)[day]
    if request.method == "POST":
        code = request.POST.get("session")
        if info.sessions.get(code) == av.AVAILABLE:
            wizard.update(request, session=code)
            return redirect("bookings:details")
        messages.error(request, "That session is not available. Please choose another.")
        info = av.build_schedule(resource, day, day)[day]
    cards = []
    for s in BookingSession.objects.order_by("sort_order"):
        state = info.sessions.get(s.code, av.CLOSED)
        q = pricing.quote(service, s, d["location"], biz)
        cards.append({"s": s, "state": state, "label": av.STATE_LABELS[state], "ok": state == av.AVAILABLE, "quote": q,
                      "selected": d.get("session") == s.code})
    if not any(c["ok"] for c in cards):
        messages.error(request, "That date has just filled up. Please choose another date.")
        return redirect("bookings:date")
    return render(request, "bookings/step_session.html", _ctx(request, "session", d, cards=cards))


# ---- Step 5: customer details --------------------------------------------
def details(request):
    d, back = wizard.guard(request, "details")
    if back:
        return back
    initial = {"name": d.get("name", ""), "email": d.get("email", ""), "phone": d.get("phone", ""), "notes": d.get("notes", "")}
    if request.user.is_authenticated:
        u = request.user
        initial = {"name": initial["name"] or u.get_full_name(), "email": initial["email"] or u.email,
                   "phone": initial["phone"] or u.profile.phone, "notes": initial["notes"]}
    form = DetailsForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        wizard.update(request, **form.cleaned_data)
        return redirect("bookings:summary")
    return render(request, "bookings/step_details.html", _ctx(request, "details", d, form=form))


# ---- Step 6: summary and confirm -----------------------------------------
def summary(request):
    d, back = wizard.guard(request, "summary")
    if back:
        return back
    biz = BusinessSettings.load()
    promo_error = points_error = ""
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "promo":
            code = (request.POST.get("promo") or "").strip().upper()
            promo = Promotion.objects.filter(code=code).first() if code else None
            try:
                if code and promo is None:
                    raise pricing.PromoError("That promo code was not found.")
                pricing.quote(_service(d), _session_obj(d), d["location"], biz, promo)
                wizard.update(request, promo=code)
                if code:
                    messages.success(request, "Promo code applied.")
            except pricing.PromoError as e:
                promo_error = str(e)
            d = wizard.get(request)
        elif action == "remove_promo":
            d.pop("promo", None)
            wizard.save(request, d)
        elif action == "points" and request.user.is_authenticated:
            try:
                want = max(0, int(request.POST.get("points") or 0))
            except ValueError:
                want = 0
            have = request.user.profile.loyalty_balance
            if want > have:
                points_error = f"You only have {have} points."
            else:
                wizard.update(request, points=want)
            d = wizard.get(request)
        elif action == "remove_points":
            d.pop("points", None)
            wizard.save(request, d)
        elif action == "confirm":
            return _confirm(request, d)
    balance = request.user.profile.loyalty_balance if request.user.is_authenticated else 0
    return render(request, "bookings/step_summary.html", _ctx(request, "summary", d, promo_error=promo_error, points_error=points_error, biz=biz,
                                                              points_balance=balance, point_value=biz.loyalty_point_value_ghs))


def _confirm(request, d):
    service, sess, day = _service(d), _session_obj(d), _parse_day(d.get("date"))
    if not (service and sess and day):
        return redirect("bookings:start")
    home = {"address": d.get("home_address", ""), "area": d.get("home_area", ""), "directions": d.get("home_directions", ""),
            "map_link": d.get("home_map_link", ""), "contact_phone": d.get("home_contact_phone", ""),
            "lat": d.get("home_lat") or None, "lng": d.get("home_lng") or None}
    try:
        booking = create_reservation(service=service, session=sess, day=day, location=d["location"], name=d["name"],
                                     email=d["email"], phone=d["phone"], user=request.user, notes=d.get("notes", ""),
                                     home=home, promo_code=d.get("promo", ""), points=int(d.get("points") or 0))
    except SlotUnavailable as e:
        messages.error(request, str(e))
        d.pop("session", None)
        wizard.save(request, d)
        return redirect("bookings:date")
    except BookingError as e:
        messages.error(request, str(e))
        return redirect("bookings:summary")
    except OperationalError:  # database busy under heavy load: nothing was saved, safe to retry
        messages.error(request, "We are very busy right now. Please try again in a moment.")
        return redirect("bookings:summary")
    refs = request.session.get("booking_refs", [])
    request.session["booking_refs"] = refs + [booking.reference]
    wizard.save(request, {"done": booking.reference})  # a repeated submit lands on the same booking
    return redirect("bookings:detail", reference=booking.reference)


# ---- Booking page and lookup ---------------------------------------------
def _can_view(request, b):
    u = request.user
    return bool(u.is_authenticated and (u.is_staff or b.customer_id == u.pk)) or b.reference in request.session.get("booking_refs", [])


def detail(request, reference):
    b = get_object_or_404(Booking.objects.select_related("service", "session", "resource"), reference=reference.upper())
    if not _can_view(request, b):
        return redirect(f"{reverse('bookings:lookup')}?ref={b.reference}")
    from apps.payments.forms import PaymentSubmitForm
    from apps.payments.models import Payment
    from apps.payments.services import PaymentError, accepts_payments, submit_payment

    biz, now = BusinessSettings.load(), timezone.now()
    info_payment = b.payments.filter(status=Payment.Status.INFO_REQUESTED).first()
    can_pay = accepts_payments(b, now) and b.balance_due > 0 and not b.payments.filter(status=Payment.Status.PENDING).exists()
    remaining_deposit = max(b.deposit_required - b.amount_paid, 0)
    default_amount = info_payment.amount if info_payment else (remaining_deposit or b.balance_due)
    form = None
    if can_pay:
        initial = {"amount": default_amount, "paid_at": timezone.localtime(now).strftime("%Y-%m-%dT%H:%M")}
        if info_payment:
            initial.update(method=info_payment.method, reference=info_payment.reference, payer_name=info_payment.payer_name,
                           paid_at=timezone.localtime(info_payment.paid_at).strftime("%Y-%m-%dT%H:%M"))
        form = PaymentSubmitForm(request.POST or None, request.FILES or None, initial=initial)
        if request.method == "POST":
            key = f"{ratelimit.client_ip(request)}:{b.pk}"
            if ratelimit.count("pay", key) >= 6:
                form.add_error(None, "Too many attempts. Please wait a while or contact us on WhatsApp.")
            elif form.is_valid():
                ratelimit.hit("pay", key, 3600)
                d = form.cleaned_data
                try:
                    submit_payment(booking=b, method=d["method"], amount=d["amount"], reference=d["reference"],
                                   payer_name=d["payer_name"], paid_at=d["paid_at"], evidence=d["evidence"], existing=info_payment)
                    messages.success(request, "Thank you. We received your payment details and will verify them shortly.")
                    return redirect("bookings:detail", reference=b.reference)
                except PaymentError as e:
                    form.add_error(None, str(e))
    elif request.method == "POST":
        messages.error(request, "This booking cannot accept a payment right now.")
        return redirect("bookings:detail", reference=b.reference)
    b.refresh_from_db()
    holding = b.status == "RESERVED" and b.reserved_until and b.reserved_until > now
    lapsed = b.status == "EXPIRED" or (b.status == "RESERVED" and not holding)
    return render(request, "bookings/detail.html", {
        "b": b, "biz": biz, "holding": holding, "lapsed": lapsed, "pay_form": form, "info_payment": info_payment,
        "payments": b.payments.order_by("-created_at"), "default_amount": default_amount,
        "awaiting": b.status == "PENDING_VERIFICATION" and not info_payment,
        "pol": changes.policy(b, now), "open_requests": b.change_requests.filter(state="OPEN")})


def lookup(request):
    form = LookupForm(request.POST or None, initial={"reference": request.GET.get("ref", "")})
    ip = ratelimit.client_ip(request)
    if request.method == "POST" and form.is_valid():
        if ratelimit.count("lookup", ip) >= 10:
            form.add_error(None, "Too many attempts. Please wait 15 minutes and try again.")
        else:
            ref, contact = form.cleaned_data["reference"], form.cleaned_data["contact"].strip()
            b = Booking.objects.filter(reference=ref).first()
            try:
                phone = normalize_phone(contact)
            except Exception:
                phone = None
            if b and (b.customer_email.lower() == contact.lower() or (phone and b.customer_phone == phone)):
                if request.user.is_authenticated and b.customer_id is None:
                    Booking.objects.filter(pk=b.pk, customer__isnull=True).update(customer=request.user)  # proven by reference + contact
                request.session["booking_refs"] = request.session.get("booking_refs", []) + [b.reference]
                return redirect("bookings:detail", reference=b.reference)
            ratelimit.hit("lookup", ip, 15 * 60)
            form.add_error(None, "We could not find a booking matching those details.")  # same message either way
    return render(request, "bookings/lookup.html", {"form": form})


# ---- Customer self-service: cancel, change requests, reviews ---------------
from apps.marketing.models import Review  # noqa: E402

from . import changes  # noqa: E402
from .forms import ChangeRequestForm, ReviewForm  # noqa: E402


def _mine(request, reference):
    b = get_object_or_404(Booking.objects.select_related("service", "session", "resource"), reference=reference.upper())
    return b, _can_view(request, b)


def cancel(request, reference):
    b, ok = _mine(request, reference)
    if not ok:
        return redirect(f"{reverse('bookings:lookup')}?ref={b.reference}")
    pol = changes.policy(b)
    if request.method == "POST":
        try:
            outcome = changes.customer_cancel(b, request.user, request.POST.get("reason", "").strip()[:500])
            messages.success(request, "Your booking has been cancelled." if outcome == "cancelled" else
                             "Your request was sent. We will reply shortly and your booking stays as it is until then.")
            return redirect("bookings:detail", reference=b.reference)
        except BookingError as e:
            messages.error(request, str(e))
    return render(request, "bookings/cancel.html", {"b": b, "pol": pol, "paid": b.amount_paid})


def change(request, reference):
    b, ok = _mine(request, reference)
    if not ok:
        return redirect(f"{reverse('bookings:lookup')}?ref={b.reference}")
    pol = changes.policy(b)
    form = ChangeRequestForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            changes.request_reschedule(b, request.user, d["date"], d["session"], d["message"])
            messages.success(request, "Your request was sent. We will confirm once it has been reviewed.")
            return redirect("bookings:detail", reference=b.reference)
        except BookingError as e:
            form.add_error(None, str(e))
    return render(request, "bookings/change.html", {"b": b, "pol": pol, "form": form,
                                                    "open_request": b.change_requests.filter(kind="RESCHEDULE", state="OPEN").first()})


def review(request, reference):
    b, ok = _mine(request, reference)
    if not ok:
        return redirect(f"{reverse('bookings:lookup')}?ref={b.reference}")
    if not request.user.is_authenticated or b.customer_id != request.user.pk:
        messages.error(request, "Please log in to the account you booked with to leave a review.")
        return redirect(f"{reverse('accounts:login')}?next={request.path}")
    if b.status != "COMPLETED":
        messages.error(request, "You can review an appointment once it has been completed.")
        return redirect("bookings:detail", reference=b.reference)
    if Review.objects.filter(booking=b).exists():
        messages.info(request, "Thank you, you have already reviewed this appointment.")
        return redirect("accounts:account")
    form = ReviewForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        from apps.notifications.services import notify_admins
        Review.objects.create(booking=b, user=request.user, rating=form.cleaned_data["rating"], comment=form.cleaned_data["comment"])
        notify_admins("NEW_REVIEW", b, f"New review to moderate ({form.cleaned_data['rating']} stars)", f"{b.customer_name} left a review for {b.reference}.")
        messages.success(request, "Thank you. Your review will appear once it has been approved.")
        return redirect("accounts:account")
    return render(request, "bookings/review.html", {"b": b, "form": form})
