"""Single source of truth for what can be booked. Used by the wizard UI and by the booking engine."""
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from django.db.models import Q
from django.utils import timezone

from apps.core.models import BusinessSettings

from .models import BookingSession, Resource, ScheduleBlock

# Slot states
AVAILABLE, HELD, BOOKED, BLOCKED, PAST, CLOSED = "AVAILABLE", "HELD", "BOOKED", "BLOCKED", "PAST", "CLOSED"
# Day states
DAY_AVAILABLE, DAY_FULL, DAY_BLOCKED, DAY_PAST, DAY_CLOSED, DAY_TOO_FAR = (
    "AVAILABLE", "FULL", "BLOCKED", "PAST", "CLOSED", "TOO_FAR")

STATE_LABELS = {
    AVAILABLE: "Available", HELD: "Held for another customer", BOOKED: "Booked", BLOCKED: "Unavailable",
    PAST: "Time has passed", CLOSED: "Closed",
}


@dataclass
class DayInfo:
    day: date
    status: str
    sessions: dict = field(default_factory=dict)  # session code -> slot state

    @property
    def bookable(self):
        return self.status == DAY_AVAILABLE


def default_resource():
    return Resource.objects.filter(is_active=True, branch__is_active=True).order_by("pk").first()


def holder_q(now=None):
    """Bookings that currently occupy a slot. Expired RESERVED holds do not count."""
    now = now or timezone.now()
    return (Q(status__in=["PENDING_VERIFICATION", "CONFIRMED", "COMPLETED"])
            | Q(status="RESERVED") & (Q(reserved_until__isnull=True) | Q(reserved_until__gt=now)))


def closed_reason(day, today, biz):
    if day < today:
        return DAY_PAST
    if not biz.is_open_weekday(day.weekday()):
        return DAY_CLOSED
    if day > today + timedelta(days=biz.max_booking_days_ahead):
        return DAY_TOO_FAR
    return None


def session_start(day, session):
    return timezone.make_aware(datetime.combine(day, session.start_time), timezone.get_current_timezone())


def build_schedule(resource, start, end, now=None, biz=None, sessions=None):
    """Return {date: DayInfo} for start..end inclusive, using live data."""
    from apps.bookings.models import Booking  # local import avoids an import cycle

    now = now or timezone.now()
    biz = biz or BusinessSettings.load()
    sessions = sessions or list(BookingSession.objects.order_by("sort_order"))
    today = timezone.localdate(now)

    blocks = list(ScheduleBlock.objects.filter(date_from__lte=end, date_to__gte=start)
                  .filter(Q(resource__isnull=True) | Q(resource=resource)))
    holders = {}
    for row in (Booking.objects.filter(resource=resource, date__range=(start, end)).filter(holder_q(now))
                .values("date", "session_id", "status")):
        holders[(row["date"], row["session_id"])] = row["status"]

    out = {}
    day = start
    while day <= end:
        reason = closed_reason(day, today, biz)
        info = DayInfo(day=day, status=reason or DAY_AVAILABLE)
        if reason:
            for s in sessions:
                info.sessions[s.code] = PAST if reason == DAY_PAST else CLOSED
        else:
            day_blocks = [b for b in blocks if b.date_from <= day <= b.date_to]
            whole_day = any(b.session_id is None for b in day_blocks)
            blocked_ids = {b.session_id for b in day_blocks if b.session_id}
            for s in sessions:
                held = holders.get((day, s.id))
                if whole_day or s.id in blocked_ids:
                    state = BLOCKED
                elif held in ("CONFIRMED", "COMPLETED"):
                    state = BOOKED
                elif held:
                    state = HELD
                elif session_start(day, s) <= now:
                    state = PAST
                else:
                    state = AVAILABLE
                info.sessions[s.code] = state
            states = set(info.sessions.values())
            if AVAILABLE in states:
                info.status = DAY_AVAILABLE
            elif states & {BOOKED, HELD}:
                info.status = DAY_FULL
            elif BLOCKED in states:
                info.status = DAY_BLOCKED
            else:
                info.status = DAY_PAST
        out[day] = info
        day += timedelta(days=1)
    return out


def slot_state(resource, day, session, now=None):
    return build_schedule(resource, day, day, now)[day].sessions[session.code]
