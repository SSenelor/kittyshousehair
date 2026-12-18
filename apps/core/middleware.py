"""Security and performance middleware."""
import threading

from django.conf import settings

_local = threading.local()


def request_cache():
    """Per-request memo dict (None outside a request)."""
    return getattr(_local, "cache", None)


class RequestCacheMiddleware:
    """Lets BusinessSettings.load() hit the database once per request instead of several times."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        _local.cache = {}
        try:
            return self.get_response(request)
        finally:
            _local.cache = None


CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
       "font-src 'self' https://fonts.gstatic.com; img-src 'self' data: blob: https://maps.gstatic.com https://maps.googleapis.com; "
       "connect-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'self'; object-src 'none'")
PRIVATE_PREFIXES = ("/dashboard/", "/account/", "/book/", "/payments/")


class SecurityHeadersMiddleware:
    """CSP, Permissions-Policy, and no-store caching for pages that contain personal data."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.setdefault("Content-Security-Policy", CSP)
        response.setdefault("Permissions-Policy", "camera=(), microphone=(), payment=(), usb=(), geolocation=(self)")
        path = request.path
        if path.startswith(PRIVATE_PREFIXES):
            response["Cache-Control"] = "private, no-store"
        if path.startswith("/dashboard/"):
            response["X-Robots-Tag"] = "noindex, nofollow"
        return response


class StaffSessionTimeoutMiddleware:
    """Staff sessions expire after a short idle period; customers keep the normal long session."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated and user.is_staff:
            request.session.set_expiry(settings.STAFF_SESSION_IDLE_SECONDS)
        return self.get_response(request)
