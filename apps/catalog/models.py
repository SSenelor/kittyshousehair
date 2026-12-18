from decimal import Decimal

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils.text import slugify

from apps.core.validators import validate_image_upload


class FocusMixin(models.Model):
    """Which part of a photo stays visible when it is cropped into a card or tile (0-100 percent from the left/top)."""

    focus_x = models.PositiveSmallIntegerField(default=50, validators=[MaxValueValidator(100)], verbose_name="horizontal focus")
    focus_y = models.PositiveSmallIntegerField(default=50, validators=[MaxValueValidator(100)], verbose_name="vertical focus")

    class Meta:
        abstract = True

    @property
    def focus_css(self):
        return f"object-position: {int(self.focus_x)}% {int(self.focus_y)}%;"


class ServiceCategory(models.Model):
    name = models.CharField(max_length=80, unique=True)
    slug = models.SlugField(max_length=90, unique=True, blank=True)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "name"]
        verbose_name_plural = "service categories"

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)


class Service(FocusMixin):
    category = models.ForeignKey(ServiceCategory, on_delete=models.PROTECT, related_name="services")
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=130, unique=True, blank=True)
    description = models.TextField(blank=True)
    price = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    duration_minutes = models.PositiveIntegerField(default=120)
    image = models.ImageField(upload_to="services/", blank=True, validators=[validate_image_upload])
    is_active = models.BooleanField(default=True, help_text="Untick to hide from customers (keeps history).")
    is_featured = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["category__sort_order", "name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.name) or "service"
            slug, n = base, 2
            while Service.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug, n = f"{base}-{n}", n + 1
            self.slug = slug
        super().save(*args, **kwargs)

    @property
    def duration_display(self):
        h, m = divmod(self.duration_minutes, 60)
        if h and m:
            return f"{h} hr {m} min"
        return f"{h} hr" if h else f"{m} min"


class GalleryImage(FocusMixin):
    category = models.ForeignKey(ServiceCategory, null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name="gallery_images")
    image = models.ImageField(upload_to="gallery/", validators=[validate_image_upload])
    caption = models.CharField(max_length=140, blank=True)
    is_featured = models.BooleanField(default=False, help_text="Show on the homepage")
    is_published = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.caption or f"Gallery image {self.pk}"
