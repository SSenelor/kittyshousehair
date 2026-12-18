from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models


class TimeStamped(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class BusinessSettings(models.Model):
    """Singleton row holding every owner-configurable business rule."""

    class DepositMode(models.TextChoices):
        PERCENT = "PERCENT", "Percentage of total"
        FIXED = "FIXED", "Fixed amount"

    # Contact & branding
    business_name = models.CharField(max_length=120, default="Kitty's House Beauty Services")
    tagline = models.CharField(max_length=160, default="Your hair fantasy is my art")
    phone = models.CharField(max_length=30, blank=True)
    whatsapp_number = models.CharField(
        max_length=20, blank=True, help_text="International format without +, e.g. 233241234567"
    )
    email = models.EmailField(blank=True)
    address = models.CharField(max_length=255, blank=True)
    google_maps_url = models.URLField(blank=True)
    instagram_url = models.URLField(blank=True)
    facebook_url = models.URLField(blank=True)
    tiktok_url = models.URLField(blank=True)
    snapchat_url = models.URLField(blank=True)

    # Pricing rules (GHS)
    night_surcharge = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("30.00"),
                                          validators=[MinValueValidator(0)])
    home_service_surcharge = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("50.00"),
                                                 validators=[MinValueValidator(0)])
    deposit_mode = models.CharField(max_length=8, choices=DepositMode.choices, default=DepositMode.PERCENT)
    deposit_value = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("30.00"), validators=[MinValueValidator(0)],
        help_text="Percent (0-100) if mode is percentage, otherwise an amount in GHS.",
    )

    # Booking policy
    reservation_minutes = models.PositiveIntegerField(
        default=60, help_text="How long a slot is held while the customer pays.")
    cancellation_hours = models.PositiveIntegerField(
        default=48, help_text="Customers can cancel up to this many hours before the appointment.")
    reschedule_hours = models.PositiveIntegerField(
        default=48, help_text="Customers can request a reschedule up to this many hours before.")
    reminder_hours_first = models.PositiveIntegerField(default=24)
    reminder_hours_second = models.PositiveIntegerField(default=3)
    max_booking_days_ahead = models.PositiveIntegerField(default=90)

    # Opening days: Monday=0 ... Sunday=6. Sunday is always closed (enforced in code).
    open_monday = models.BooleanField(default=True)
    open_tuesday = models.BooleanField(default=True)
    open_wednesday = models.BooleanField(default=True)
    open_thursday = models.BooleanField(default=True)
    open_friday = models.BooleanField(default=True)
    open_saturday = models.BooleanField(default=True)

    # Payment instructions shown to customers
    momo_network = models.CharField(max_length=40, blank=True, default="MTN Mobile Money")
    momo_number = models.CharField(max_length=20, blank=True)
    momo_account_name = models.CharField(max_length=120, blank=True)
    bank_name = models.CharField(max_length=120, blank=True)
    bank_account_number = models.CharField(max_length=40, blank=True)
    bank_account_name = models.CharField(max_length=120, blank=True)
    payment_instructions = models.TextField(
        blank=True, help_text="Extra instructions, e.g. use your booking reference as the payment narration.")

    # Loyalty
    loyalty_points_per_ghs = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("0.10"))
    loyalty_point_value_ghs = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("1.00"))
    referral_bonus_points = models.PositiveIntegerField(default=20)

    class Meta:
        verbose_name = "Business settings"
        verbose_name_plural = "Business settings"

    def __str__(self):
        return "Business settings"

    def clean(self):
        if self.deposit_mode == self.DepositMode.PERCENT and not (0 <= self.deposit_value <= 100):
            raise ValidationError({"deposit_value": "A percentage must be between 0 and 100."})

    def save(self, *args, **kwargs):
        self.pk = 1  # singleton
        super().save(*args, **kwargs)
        from .middleware import request_cache
        cache = request_cache()
        if cache is not None:
            cache.pop("business_settings", None)

    @classmethod
    def load(cls):
        """Fetch the singleton. Memoised for the duration of one web request."""
        from .middleware import request_cache
        cache = request_cache()
        if cache is not None and "business_settings" in cache:
            return cache["business_settings"]
        obj, _ = cls.objects.get_or_create(pk=1)
        if cache is not None:
            cache["business_settings"] = obj
        return obj

    def is_open_weekday(self, weekday: int) -> bool:
        """weekday follows date.weekday(): Monday=0 ... Sunday=6. Sunday is never open."""
        if weekday == 6:
            return False
        return bool(getattr(self, ("open_monday", "open_tuesday", "open_wednesday", "open_thursday",
                                   "open_friday", "open_saturday")[weekday]))

    @property
    def whatsapp_link(self):
        return f"https://wa.me/{self.whatsapp_number}" if self.whatsapp_number else ""


class AuditLog(models.Model):
    """Append-only record of administrative and payment actions."""

    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                              related_name="audit_entries")
    action = models.CharField(max_length=60, db_index=True)
    object_type = models.CharField(max_length=60, blank=True)
    object_id = models.CharField(max_length=40, blank=True)
    summary = models.CharField(max_length=255, blank=True)
    before = models.JSONField(null=True, blank=True)
    after = models.JSONField(null=True, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} {self.action} {self.object_type}#{self.object_id}"

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Audit log entries cannot be modified.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Audit log entries cannot be deleted.")


def log_action(actor, action, obj=None, summary="", before=None, after=None, request=None):
    ip = None
    if request is not None:
        fwd = request.META.get("HTTP_X_FORWARDED_FOR")
        ip = (fwd.split(",")[0].strip() if fwd else request.META.get("REMOTE_ADDR")) or None
    return AuditLog.objects.create(
        actor=actor if getattr(actor, "pk", None) else None,
        action=action,
        object_type=obj.__class__.__name__ if obj is not None else "",
        object_id=str(obj.pk) if obj is not None else "",
        summary=summary[:255], before=before, after=after, ip_address=ip,
    )
