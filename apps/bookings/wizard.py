"""Booking wizard state lives in the session; every step re-validates what came before."""
from django.shortcuts import redirect

KEY = "booking_wizard"
STEPS = ["service", "location", "date", "session", "details", "summary"]
STEP_LABELS = {"service": "Service", "location": "Location", "date": "Date", "session": "Session",
               "details": "Your details", "summary": "Review"}
REQUIRES = {  # step -> keys that must exist before reaching it
    "location": ["service"],
    "date": ["service", "location"],
    "session": ["service", "location", "date"],
    "details": ["service", "location", "date", "session"],
    "summary": ["service", "location", "date", "session", "name", "email", "phone"],
}
FIRST_MISSING = {"service": "start", "location": "location", "date": "date", "session": "session",
                 "name": "details", "email": "details", "phone": "details"}


def get(request):
    return dict(request.session.get(KEY, {}))


def save(request, data):
    request.session[KEY] = data
    request.session.modified = True


def update(request, **kw):
    d = get(request)
    d.update(kw)
    save(request, d)
    return d


def reset(request):
    request.session.pop(KEY, None)


def guard(request, step):
    """Return (wizard_data, redirect) where redirect is set if an earlier step is incomplete."""
    d = get(request)
    if d.get("done"):
        return d, redirect("bookings:detail", reference=d["done"])
    for key in REQUIRES.get(step, []):
        if not d.get(key):
            return d, redirect(f"bookings:{FIRST_MISSING[key]}")
    return d, None
