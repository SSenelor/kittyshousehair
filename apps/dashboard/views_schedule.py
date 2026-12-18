import calendar
from datetime import date, timedelta

from django.contrib import messages
from django.shortcuts import redirect, render
from django.utils import timezone

from apps.bookings.models import Booking
from apps.core.models import BusinessSettings
from apps.scheduling import availability as av
from apps.scheduling.models import BookingSession, ScheduleBlock
from apps.scheduling.services import BlockError, create_block, reopen

from .forms import BlockForm
from .permissions import staff_required


def _parse(s, default):
    try:
        return date.fromisoformat(s)
    except (TypeError, ValueError):
        return default


def _load(resource, start, end, now):
    bookings = (Booking.objects.filter(resource=resource, date__range=(start, end)).filter(av.holder_q(now))
                .select_related("service", "session").order_by("session__sort_order"))
    blocks = list(ScheduleBlock.objects.filter(date_from__lte=end, date_to__gte=start).select_related("session"))
    by_slot = {(b.date, b.session.code): b for b in bookings}
    return by_slot, blocks


def _slot(day, sess, by_slot, blocks, biz, today):
    block = next((k for k in blocks if k.date_from <= day <= k.date_to and (k.session_id is None or k.session_id == sess.id)), None)
    return {"session": sess, "booking": by_slot.get((day, sess.code)), "block": block,
            "closed": not biz.is_open_weekday(day.weekday()), "past": day < today}


@staff_required
def schedule(request):
    now, biz = timezone.now(), BusinessSettings.load()
    today = timezone.localdate(now)
    view = request.GET.get("view", "month")
    view = view if view in ("month", "week", "day") else "month"
    anchor = _parse(request.GET.get("date"), today)
    resource, sessions = av.default_resource(), list(BookingSession.objects.order_by("sort_order"))

    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "block":
                f = BlockForm(request.POST)
                if f.is_valid():
                    d = f.cleaned_data
                    create_block(request.user, d["date_from"], d["date_to"], d["session"], d["reason"], request=request)
                    messages.success(request, "Blocked. Customers immediately see it as unavailable.")
                else:
                    messages.error(request, " ".join(e for errs in f.errors.values() for e in errs))
            elif action == "reopen":
                blk = ScheduleBlock.objects.filter(pk=request.POST.get("block_id")).first()
                if blk:
                    day = _parse(request.POST.get("day"), None)
                    reopen(request.user, blk, day, day, request=request)
                    messages.success(request, "Reopened. Customers can book it again.")
        except BlockError as e:
            messages.error(request, str(e))
        return redirect(request.get_full_path())

    ctx = {"view": view, "anchor": anchor, "today": today, "nav": "calendar", "sessions": sessions,
           "block_form": BlockForm(initial={"date_from": anchor, "date_to": anchor}),
           "no_resource": resource is None}
    if view == "month":
        first = anchor.replace(day=1)
        weeks_raw = calendar.Calendar(0).monthdatescalendar(first.year, first.month)
        start, end = weeks_raw[0][0], weeks_raw[-1][-1]
        by_slot, blocks = _load(resource, start, end, now)
        weeks = []
        for w in weeks_raw:
            row = []
            for day in w:
                slots = [_slot(day, s, by_slot, blocks, biz, today) for s in sessions]
                row.append({"date": day, "in_month": day.month == first.month, "today": day == today, "slots": slots,
                            "count": sum(1 for s in slots if s["booking"]), "closed": slots[0]["closed"],
                            "blocked_all": all(s["block"] for s in slots)})
            weeks.append(row)
        ctx.update(weeks=weeks, title=first.strftime("%B %Y"), prev=(first - timedelta(days=1)).replace(day=1),
                   next=(first.replace(day=28) + timedelta(days=4)).replace(day=1),
                   weekdays=["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"])
    else:
        if view == "week":
            start = anchor - timedelta(days=anchor.weekday()); days = [start + timedelta(days=i) for i in range(7)]
            title = f"Week of {start:%d %b %Y}"; prev, nxt = start - timedelta(days=7), start + timedelta(days=7)
        else:
            days = [anchor]; title = f"{anchor:%A %d %B %Y}"; prev, nxt = anchor - timedelta(days=1), anchor + timedelta(days=1)
        by_slot, blocks = _load(resource, days[0], days[-1], now)
        ctx.update(days=[{"date": d, "slots": [_slot(d, s, by_slot, blocks, biz, today) for s in sessions]} for d in days],
                   title=title, prev=prev, next=nxt)
        # rows by session for the week table
        ctx["rows"] = [{"session": s, "cells": [{"date": d["date"], **d["slots"][i]} for d in ctx["days"]]} for i, s in enumerate(sessions)]
    ctx["upcoming_blocks"] = ScheduleBlock.objects.filter(date_to__gte=today).select_related("session").order_by("date_from")[:30]
    return render(request, "dashboard/schedule.html", ctx)
