from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone


class Promotion(models.Model):
    class Kind(models.TextChoices):
        PERCENT = "PERCENT", "Percentage off"
        FIXED = "FIXED", "Fixed amount off"

    code = models.CharField(max_length=30, unique=True)
    description = models.CharField(max_length=160, blank=True)
    kind = models.CharField(max_length=8, choices=Kind.choices, default=Kind.PERCENT)
    value = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    min_total = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"))
    starts_at = models.DateTimeField(default=timezone.now)
    ends_at = models.DateTimeField(null=True, blank=True)
    max_uses = models.PositiveIntegerField(null=True, blank=True, help_text="Leave empty for unlimited")
    times_used = models.PositiveIntegerField(default=0, editable=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-starts_at"]

    def __str__(self):
        return self.code

    def save(self, *args, **kwargs):
        self.code = self.code.strip().upper()
        super().save(*args, **kwargs)

    def is_valid_now(self):
        now = timezone.now()
        if not self.is_active or now < self.starts_at:
            return False
        if self.ends_at and now > self.ends_at:
            return False
        return self.max_uses is None or self.times_used < self.max_uses

    def discount_for(self, total):
        if self.kind == self.Kind.PERCENT:
            amt = (total * min(self.value, Decimal("100")) / 100).quantize(Decimal("0.01"))
        else:
            amt = self.value
        return min(amt, total)


class LoyaltyTransaction(models.Model):
    class Reason(models.TextChoices):
        EARNED = "EARNED", "Earned from booking"
        REDEEMED = "REDEEMED", "Redeemed"
        REFERRAL = "REFERRAL", "Referral bonus"
        REFUND = "REFUND", "Points returned"
        ADJUSTMENT = "ADJUSTMENT", "Manual adjustment"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="loyalty_transactions")
    booking = models.ForeignKey("bookings.Booking", null=True, blank=True, on_delete=models.SET_NULL)
    points = models.IntegerField(help_text="Positive to add, negative to redeem")
    reason = models.CharField(max_length=12, choices=Reason.choices)
    note = models.CharField(max_length=160, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["user", "booking", "reason"], condition=models.Q(reason__in=["EARNED", "REFERRAL"]),
                                               name="unique_loyalty_award")]

    def __str__(self):
        return f"{self.user} {self.points:+d} ({self.reason})"


class Review(models.Model):
    booking = models.OneToOneField("bookings.Booking", on_delete=models.CASCADE, related_name="review")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="reviews")
    rating = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])
    comment = models.TextField(max_length=1000)
    is_published = models.BooleanField(default=False, help_text="Moderation: only published reviews are shown")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.rating}★ by {self.user}"
