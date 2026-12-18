from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET

from apps.catalog.models import GalleryImage, Service
from apps.marketing.models import Review


def home(request):
    active = Service.objects.filter(is_active=True).select_related("category")
    featured = list(active.filter(is_featured=True)[:6]) or list(active[:6])
    if len(featured) not in (3, 6):  # keep the 3-column grid free of orphans
        featured = featured[:6] if len(featured) > 6 else featured[: (len(featured) // 3) * 3 or len(featured)]
    popular = list(
        active.annotate(
            n=Count("bookings", filter=Q(bookings__status__in=["CONFIRMED", "COMPLETED"]))
        ).filter(n__gt=0).order_by("-n", "name")[:4]
    )
    ctx = {
        "featured_services": featured,
        "popular_services": popular,
        "gallery": GalleryImage.objects.filter(is_published=True, is_featured=True)[:6],
        "reviews": Review.objects.filter(is_published=True).select_related("user", "booking__service")[:6],
    }
    return render(request, "home.html", ctx)


@require_GET
def robots(request):
    body = "User-agent: *\nDisallow: /dashboard/\nDisallow: /account/\nDisallow: /payments/\nDisallow: /book/\nAllow: /\n"
    return HttpResponse(body, content_type="text/plain")


def _error(request, status, template):
    return render(request, template, status=status)


def error_403(request, exception=None):
    return _error(request, 403, "errors/403.html")


def error_404(request, exception=None):
    return _error(request, 404, "errors/404.html")


def error_500(request):
    return _error(request, 500, "errors/500.html")


def csrf_failure(request, reason=""):
    return render(request, "errors/csrf.html", status=403)
