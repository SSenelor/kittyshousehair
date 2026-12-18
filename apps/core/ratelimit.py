"""Small cache-based throttle for login, registration and other sensitive endpoints."""
from django.core.cache import cache


def client_ip(request):
    fwd = request.META.get("HTTP_X_FORWARDED_FOR")
    return (fwd.split(",")[0].strip() if fwd else request.META.get("REMOTE_ADDR")) or "unknown"


def _k(scope, ident):
    return f"rl:{scope}:{ident}"


def hit(scope, ident, window):
    key = _k(scope, ident)
    if cache.add(key, 1, window):
        return 1
    try:
        return cache.incr(key)
    except ValueError:
        cache.set(key, 1, window)
        return 1


def count(scope, ident):
    return cache.get(_k(scope, ident), 0)


def reset(scope, ident):
    cache.delete(_k(scope, ident))
