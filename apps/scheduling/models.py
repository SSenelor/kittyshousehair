from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q


class Branch(models.Model):
    name = models.CharField(max_length=120, default="Main Salon")
    address = models.CharField(max_length=255, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name_plural = "branches"

    def __str__(self):
        return self.name


class Resource(models.Model):
    """A bookable chair / stylist. One row today; add rows for more staff or branches later."""

    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="resources")
    name = models.CharField(max_length=120, default="Kitty")
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return f"{self.name} ({self.branch})"


class BookingSession(models.Model):
    class Code(models.TextChoices):
        MORNING = "MORNING", "Morning Service"
        AFTERNOON = "AFTERNOON", "Afternoon Service"
        NIGHT = "NIGHT", "Night Service"

    code = models.CharField(max_length=10, choices=Code.choices, unique=True)
    name = models.CharField(max_length=40)
    start_time = models.TimeField()
    is_night = models.BooleanField(default=False, help_text="Night surcharge applies")
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort_order"]

    def __str__(self):
        return f"{self.name} ({self.start_time:%I:%M %p})"


class ScheduleBlock(models.Model):
    """Admin-blocked dates. session=None blocks the whole day. resource=None blocks every resource."""

    date_from = models.DateField()
    date_to = models.DateField()
    session = models.ForeignKey(BookingSession, null=True, blank=True, on_delete=models.CASCADE,
                                related_name="blocks", help_text="Leave empty to block the whole day")
    resource = models.ForeignKey(Resource, null=True, blank=True, on_delete=models.CASCADE,
                                 related_name="blocks", help_text="Leave empty to block all")
    reason = models.CharField(max_length=160, blank=True, help_text="e.g. Public holiday, vacation")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["date_from", "session__sort_order"]
        constraints = [
            models.CheckConstraint(condition=Q(date_to__gte=models.F("date_from")), name="block_range_valid"),
        ]
        indexes = [models.Index(fields=["date_from", "date_to"])]

    def __str__(self):
        scope = self.session.name if self.session else "Whole day"
        span = str(self.date_from) if self.date_from == self.date_to else f"{self.date_from} to {self.date_to}"
        return f"{scope}: {span}"

    def clean(self):
        if self.date_from and self.date_to and self.date_to < self.date_from:
            raise ValidationError({"date_to": "End date cannot be before the start date."})
