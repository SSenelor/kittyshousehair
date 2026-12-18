"""Blocking and reopening dates. Blocks are created under the resource lock so they cannot race with new bookings."""
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.core.models import log_action

from . import availability as av
from .models import Resource, ScheduleBlock

MAX_BLOCK_DAYS = 400


class BlockError(Exception):
    pass


class BlockConflict(BlockError):
    def __init__(self, bookings):
        self.bookings = list(bookings)
        refs = ", ".join(f"{b.reference} ({b.date:%d %b}, {b.session.name})" for b in self.bookings[:6])
        more = f" and {len(self.bookings) - 6} more" if len(self.bookings) > 6 else ""
        super().__init__(f"Resolve these bookings first (cancel or reschedule them): {refs}{more}.")


@transaction.atomic
def create_block(actor, date_from, date_to, session=None, reason="", resource=None, request=None, now=None):
    from apps.bookings.models import Booking
    from apps.bookings.services import expire_stale_holds

    now = now or timezone.now()
    if date_to < date_from:
        raise BlockError("The end date cannot be before the start date.")
    if (date_to - date_from).days > MAX_BLOCK_DAYS:
        raise BlockError("Please block at most about a year at a time.")
    if date_to < timezone.localdate(now):
        raise BlockError("That period is entirely in the past.")
    resources = [resource] if resource else list(Resource.objects.filter(is_active=True))
    if not resources:
        raise BlockError("No bookable resource is configured.")
    for r in resources:
        Resource.objects.select_for_update().get(pk=r.pk)
        expire_stale_holds(now, r)
    qs = Booking.objects.filter(resource__in=resources, date__range=(date_from, date_to)).filter(av.holder_q(now))
    if session:
        qs = qs.filter(session=session)
    qs = qs.select_related("session").order_by("date", "session__sort_order")
    if qs.exists():
        raise BlockConflict(qs)
    block = ScheduleBlock.objects.create(date_from=date_from, date_to=date_to, session=session, resource=resource,
                                         reason=reason.strip()[:160], created_by=actor)
    log_action(actor, "schedule.block", block, f"Blocked {block}", request=request)
    return block


@transaction.atomic
def reopen(actor, block, day_from=None, day_to=None, request=None):
    """Reopen all of a block, or just day_from..day_to inside it (the block is split as needed)."""
    block = ScheduleBlock.objects.select_for_update().get(pk=block.pk)
    a, b = block.date_from, block.date_to
    x, y = max(day_from or a, a), min(day_to or b, b)
    if x > y:
        raise BlockError("Those dates are not part of this block.")
    desc = str(block)
    keep = []
    if x > a:
        keep.append((a, x - timedelta(days=1)))
    if y < b:
        keep.append((y + timedelta(days=1), b))
    block.delete()
    for lo, hi in keep:
        ScheduleBlock.objects.create(date_from=lo, date_to=hi, session=block.session, resource=block.resource,
                                     reason=block.reason, created_by=block.created_by)
    log_action(actor, "schedule.reopen", None, f"Reopened {x} to {y} of: {desc}", request=request)
