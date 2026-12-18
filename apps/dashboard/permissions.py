from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied


def staff_required(view):
    """Anonymous users go to login; signed-in customers get 403. Staff only otherwise."""
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        u = request.user
        if not u.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not (u.is_staff and u.is_active):
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return wrapper


def owner_required(view):
    """Owner-only pages: settings, pricing and audit log."""
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        u = request.user
        if not u.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not (u.is_staff and u.is_owner):
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return wrapper
