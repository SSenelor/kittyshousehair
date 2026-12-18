from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.db.models.functions import Upper

from apps.core.models import TimeStamped
from apps.core.validators import validate_image_upload

from .storage import evidence_upload_to, private_storage


class Payment(TimeStamped):
    """One payment attempt against a booking. Only VERIFIED rows count towards the balance."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending verification"
        VERIFIED = "VERIFIED", "Verified"
        REJECTED = "REJECTED", "Rejected"
        INFO_REQUESTED = "INFO_REQUESTED", "More information requested"

    class Method(models.TextChoices):
        MOMO = "MOMO", "Mobile Money"
        BANK = "BANK", "Bank transfer"
        CASH = "CASH", "Cash"
        OTHER = "OTHER", "Other"

    class Kind(models.TextChoices):
        DEPOSIT = "DEPOSIT", "Deposit"
        BALANCE = "BALANCE", "Balance payment"

    booking = models.ForeignKey("bookings.Booking", on_delete=models.PROTECT, related_name="payments")
    kind = models.CharField(max_length=8, choices=Kind.choices, default=Kind.DEPOSIT)
    method = models.CharField(max_length=8, choices=Method.choices, default=Method.MOMO)
    amount = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))],
                                 help_text="Amount declared by the customer, or recorded by staff")
    reference = models.CharField(max_length=60, help_text="MoMo transaction ID or bank reference")
    payer_name = models.CharField(max_length=120, blank=True)
    paid_at = models.DateTimeField(help_text="When the customer says they paid")
    evidence = models.ImageField(upload_to=evidence_upload_to, storage=private_storage, blank=True,
                                 validators=[validate_image_upload])
    admin_message = models.TextField(blank=True, help_text="Latest reason or question from the administrator")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    verified_amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    verified_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="verified_payments")
    verified_at = models.DateTimeField(null=True, blank=True)
    recorded_by_staff = models.BooleanField(default=False)
    receipt_number = models.CharField(max_length=20, blank=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["booking", "status"]), models.Index(fields=["status", "created_at"])]
        constraints = [
            # The same reference cannot be reused while pending or verified (case-insensitive).
            models.UniqueConstraint(
                Upper("reference"), condition=Q(status__in=["PENDING", "VERIFIED", "INFO_REQUESTED"]),
                name="unique_live_payment_reference",
            ),
        ]

    def __str__(self):
        return f"{self.reference} GH₵{self.amount} ({self.status})"

    def save(self, *args, **kwargs):
        self.reference = self.reference.strip().upper()
        super().save(*args, **kwargs)

    @property
    def counted_amount(self):
        """What this payment contributes to the balance (zero unless verified)."""
        if self.status != self.Status.VERIFIED:
            return Decimal("0.00")
        return self.verified_amount if self.verified_amount is not None else self.amount


class PaymentVerification(models.Model):
    """Every administrator decision on a payment: who, what, when, why."""

    class Action(models.TextChoices):
        VERIFY = "VERIFY", "Verified"
        REJECT = "REJECT", "Rejected"
        REQUEST_INFO = "REQUEST_INFO", "Requested more information"

    payment = models.ForeignKey(Payment, on_delete=models.CASCADE, related_name="verifications")
    action = models.CharField(max_length=14, choices=Action.choices)
    admin = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL,
                              related_name="payment_decisions")
    reason = models.TextField(blank=True)
    amount_confirmed = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_action_display()} {self.payment.reference}"
