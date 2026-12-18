from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, PasswordResetView
from django.shortcuts import redirect, render
from django.urls import reverse, reverse_lazy
from django.utils.http import url_has_allowed_host_and_scheme

from apps.core import ratelimit

from .forms import EmailLoginForm, ProfileForm, RegisterForm

LOGIN_LIMIT, LOGIN_WINDOW = 5, 15 * 60
REGISTER_LIMIT, REGISTER_WINDOW = 10, 60 * 60


class ThrottledPasswordResetView(PasswordResetView):
    """Limits reset emails per IP so the form cannot be used to spam inboxes."""
    template_name = "accounts/reset_form.html"
    email_template_name = "accounts/reset_email.txt"
    subject_template_name = "accounts/reset_subject.txt"
    success_url = reverse_lazy("accounts:reset_done")

    def form_valid(self, form):
        ip = ratelimit.client_ip(self.request)
        if ratelimit.count("reset", ip) >= 5:
            form.add_error(None, "Too many requests. Please wait an hour and try again.")
            return self.form_invalid(form)
        ratelimit.hit("reset", ip, 3600)
        return super().form_valid(form)


class ThrottledLoginView(LoginView):
    form_class = EmailLoginForm
    template_name = "accounts/login.html"
    redirect_authenticated_user = True

    def post(self, request, *args, **kwargs):
        ip = ratelimit.client_ip(request)
        email = (request.POST.get("username") or "").strip().lower()[:254]
        if ratelimit.count("login-ip", ip) >= LOGIN_LIMIT * 4 or ratelimit.count("login-email", email) >= LOGIN_LIMIT:
            form = self.get_form()
            form.add_error(None, "Too many failed attempts. Please wait 15 minutes and try again.")
            return self.render_to_response(self.get_context_data(form=form), status=429)
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        email = (self.request.POST.get("username") or "").strip().lower()[:254]
        ratelimit.hit("login-ip", ratelimit.client_ip(self.request), LOGIN_WINDOW)
        ratelimit.hit("login-email", email, LOGIN_WINDOW)
        return super().form_invalid(form)

    def get_success_url(self):
        url = self.get_redirect_url()
        if url:
            return url
        return reverse("dashboard:home") if self.request.user.is_staff else reverse("home")

    def form_valid(self, form):
        ratelimit.reset("login-email", form.cleaned_data["username"])
        return super().form_valid(form)


def register(request):
    if request.user.is_authenticated:
        return redirect("accounts:account")
    ip = ratelimit.client_ip(request)
    form = RegisterForm(request.POST or None, initial={"referral_code": request.GET.get("ref", "")})
    if request.method == "POST":
        if ratelimit.count("register", ip) >= REGISTER_LIMIT:
            form.add_error(None, "Too many sign-ups from this connection. Please try again later.")
        elif form.is_valid():
            ratelimit.hit("register", ip, REGISTER_WINDOW)
            user = form.save()
            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
            messages.success(request, f"Welcome, {user.first_name}. Your account is ready.")
            nxt = request.POST.get("next") or request.GET.get("next") or ""
            if nxt and url_has_allowed_host_and_scheme(nxt, {request.get_host()}, request.is_secure()):
                return redirect(nxt)
            return redirect("accounts:account")
    return render(request, "accounts/register.html", {"form": form, "next": request.GET.get("next", "")})


@login_required
def account(request):
    from django.utils import timezone

    from apps.bookings.models import Booking
    from apps.core.models import BusinessSettings
    from apps.marketing.models import LoyaltyTransaction, Review
    from apps.payments.models import Payment

    u = request.user
    form = ProfileForm(request.POST or None, user=u, initial={
        "first_name": u.first_name, "last_name": u.last_name, "phone": u.profile.phone, "area": u.profile.area, "address": u.profile.address})
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Your details have been updated.")
        return redirect("accounts:account")
    today = timezone.localdate()
    mine = Booking.objects.filter(customer=u).select_related("service", "session")
    live = ["RESERVED", "PENDING_VERIFICATION", "CONFIRMED"]
    upcoming = [b for b in mine.filter(status__in=live, date__gte=today).order_by("date", "session__sort_order")
                if not (b.status == "RESERVED" and b.reserved_until and b.reserved_until <= timezone.now())]
    past = mine.exclude(status="EXPIRED").exclude(pk__in=[b.pk for b in upcoming]).order_by("-date")[:20]
    owing = [b for b in upcoming if b.balance_due > 0]
    reviewed = set(Review.objects.filter(user=u).values_list("booking_id", flat=True))
    biz = BusinessSettings.load()
    profile = u.profile
    return render(request, "accounts/account.html", {
        "form": form, "profile": profile, "upcoming": upcoming, "past": past, "owing": owing,
        "total_owing": sum((b.balance_due for b in owing), 0), "reviewed": reviewed,
        "payments": Payment.objects.filter(booking__customer=u).select_related("booking").order_by("-created_at")[:15],
        "loyalty": LoyaltyTransaction.objects.filter(user=u)[:8], "point_value": biz.loyalty_point_value_ghs,
        "points_worth": profile.loyalty_balance * biz.loyalty_point_value_ghs, "biz_ref_bonus": biz.referral_bonus_points})
