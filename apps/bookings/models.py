import secrets
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import Q, Sum
from django.db.models.functions import Coalesce

from apps.core.models import TimeStamped


def new_booking_reference():
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "KH-" + "".join(secrets.choice(alphabet) for _ in range(7))


class Booking(TimeStamped):
    class Status(models.TextChoices):
        RESERVED = "RESERVED", "Temporarily reserved"
        PENDING_VERIFICATION = "PENDING_VERIFICATION", "Pending payment verification"
        CONFIRMED = "CONFIRMED", "Confirmed"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"
        EXPIRED = "EXPIRED", "Expired"

    class Location(models.TextChoices):
        SALON = "SALON", "Salon service"
        HOME = "HOME", "Home service"

    # Statuses that occupy a slot. Anything else frees it.
    SLOT_HOLDING = ("RESERVED", "PENDING_VERIFICATION", "CONFIRMED", "COMPLETED")

    reference = models.CharField(max_length=12, unique=True, default=new_booking_reference, editable=False)
    customer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name="bookings")
    # Contact details are copied onto the booking so history survives profile edits.
    customer_name = models.CharField(max_length=120)
    customer_email = models.EmailField()
    customer_phone = models.CharField(max_length=20)

    service = models.ForeignKey("catalog.Service", on_delete=models.PROTECT, related_name="bookings")
    resource = models.ForeignKey("scheduling.Resource", on_delete=models.PROTECT, related_name="bookings")
    session = models.ForeignKey("scheduling.BookingSession", on_delete=models.PROTECT, related_name="bookings")
    date = models.DateField(db_index=True)

    location_type = models.CharField(max_length=5, choices=Location.choices, default=Location.SALON)
    home_address = models.CharField(max_length=255, blank=True)
    home_area = models.CharField(max_length=120, blank=True)
    home_directions = models.TextField(blank=True)
    home_contact_phone = models.CharField(max_length=20, blank=True)
    home_map_link = models.URLField(blank=True, max_length=500)
    home_lat = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    home_lng = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)

    notes = models.TextField(blank=True, verbose_name="customer requests")
    internal_notes = models.TextField(blank=True)

    # Price snapshot: later price changes never alter an existing booking.
    base_price = models.DecimalField(max_digits=10, decimal_places=2)
    night_surcharge = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"))
    home_surcharge = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"))
    discount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"))
    total_amount = models.DecimalField(max_digits=10, decimal_places=2)
    deposit_required = models.DecimalField(max_digits=10, decimal_places=2)
    loyalty_points_used = models.PositiveIntegerField(default=0)
    promotion = models.ForeignKey("marketing.Promotion", null=True, blank=True, on_delete=models.SET_NULL,
                                  related_name="bookings")

    status = models.CharField(max_length=24, choices=Status.choices, default=Status.RESERVED, db_index=True)
    reserved_until = models.DateTimeField(null=True, blank=True, db_index=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancellation_reason = models.CharField(max_length=255, blank=True)
    reminder_first_sent = models.BooleanField(default=False)
    reminder_second_sent = models.BooleanField(default=False)
    expiry_warning_sent = models.BooleanField(default=False)

    class Meta:
        ordering = ["-date", "session__sort_order"]
        constraints = [
            # Database-level guarantee: one slot-holding booking per resource/date/session.
            models.UniqueConstraint(
                fields=["resource", "date", "session"],
                condition=Q(status__in=["RESERVED", "PENDING_VERIFICATION", "CONFIRMED", "COMPLETED"]),
                name="unique_active_slot",
            ),
            models.CheckConstraint(condition=Q(total_amount__gte=0), name="booking_total_non_negative"),
            models.CheckConstraint(condition=Q(deposit_required__lte=models.F("total_amount")),
                                   name="booking_deposit_within_total"),
        ]
        indexes = [models.Index(fields=["date", "status"]), models.Index(fields=["resource", "date"])]

    def __str__(self):
        return f"{self.reference} {self.customer_name} {self.date}"

    # --- money, always derived from verified payments only ------------------
    @property
    def amount_paid(self):
        # The administrator-confirmed amount counts, never what the customer merely declared.
        total = self.payments.filter(status="VERIFIED").aggregate(s=Sum(Coalesce("verified_amount", "amount")))["s"]
        return total or Decimal("0.00")

    @property
    def balance_due(self):
        return max(self.total_amount - self.amount_paid, Decimal("0.00"))

    @property
    def deposit_satisfied(self):
        return self.amount_paid >= self.deposit_required

    @property
    def payment_status(self):
        paid = self.amount_paid
        if paid <= 0:
            return "UNPAID"
        if paid >= self.total_amount:
            return "PAID_IN_FULL"
        return "DEPOSIT_PAID" if paid >= self.deposit_required else "PART_PAID"

    @property
    def holds_slot(self):
        return self.status in self.SLOT_HOLDING


class BookingChangeRequest(TimeStamped):
    """Customer requests to cancel or reschedule, reviewed by an administrator."""

    class Kind(models.TextChoices):
        CANCEL = "CANCEL", "Cancellation"
        RESCHEDULE = "RESCHEDULE", "Reschedule"

    class State(models.TextChoices):
        OPEN = "OPEN", "Open"
        APPROVED = "APPROVED", "Approved"
        DECLINED = "DECLINED", "Declined"

    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="change_requests")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    requested_date = models.DateField(null=True, blank=True)
    requested_session = models.ForeignKey("scheduling.BookingSession", null=True, blank=True,
                                          on_delete=models.SET_NULL)
    message = models.TextField(blank=True)
    state = models.CharField(max_length=10, choices=State.choices, default=State.OPEN)
    admin_response = models.TextField(blank=True)
    handled_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="handled_change_requests")

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["booking", "kind"], condition=Q(state="OPEN"), name="one_open_request_per_kind")]

    def __str__(self):
        return f"{self.get_kind_display()} request for {self.booking.reference}"
