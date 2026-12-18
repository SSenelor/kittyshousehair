def dashboard(request):
    u = getattr(request, "user", None)
    if u is None or not u.is_authenticated or not u.is_staff or not request.path.startswith("/dashboard/"):
        return {}
    from apps.notifications.models import Notification
    from apps.bookings.models import BookingChangeRequest
    from apps.marketing.models import Review
    return {"dash_requests": BookingChangeRequest.objects.filter(state="OPEN").count(),
            "dash_reviews": Review.objects.filter(is_published=False).count(),
            "dash_unread": Notification.objects.filter(audience="ADMIN", channel="IN_APP", read_at__isnull=True).count(),
            "dash_owner": u.is_owner}
