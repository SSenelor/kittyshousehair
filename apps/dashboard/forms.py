
from django import forms

from apps.catalog.models import GalleryImage, Service, ServiceCategory
from apps.core.images import sanitize_image
from apps.core.models import BusinessSettings
from apps.marketing.models import Promotion
from apps.core.validators import normalize_phone, validate_image_upload
from apps.scheduling.models import BookingSession

DATE = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


class BookingFilterForm(forms.Form):
    q = forms.CharField(required=False, label="Search", widget=forms.TextInput(attrs={"placeholder": "Reference, name, phone, email"}))
    status = forms.ChoiceField(required=False, choices=[("", "Any status"), ("RESERVED", "Temporarily reserved"),
                               ("PENDING_VERIFICATION", "Pending verification"), ("CONFIRMED", "Confirmed"), ("COMPLETED", "Completed"),
                               ("CANCELLED", "Cancelled"), ("EXPIRED", "Expired")])
    payment = forms.ChoiceField(required=False, label="Payment", choices=[("", "Any payment"), ("UNPAID", "Unpaid"), ("PART", "Part paid (below deposit)"),
                                ("DEPOSIT", "Deposit paid, balance due"), ("PAID", "Paid in full")])
    service = forms.ModelChoiceField(Service.objects.all(), required=False, empty_label="Any service")
    session = forms.ModelChoiceField(BookingSession.objects.all(), required=False, empty_label="Any session")
    date_from = forms.DateField(required=False, widget=DATE, label="From")
    date_to = forms.DateField(required=False, widget=DATE, label="To")


class CancelForm(forms.Form):
    reason = forms.CharField(max_length=255, label="Reason (shown to the customer)")


class RescheduleForm(forms.Form):
    date = forms.DateField(widget=DATE, label="New date")
    session = forms.ModelChoiceField(BookingSession.objects.all(), empty_label=None, label="New session")


class NoteForm(forms.Form):
    internal_notes = forms.CharField(required=False, label="Internal notes (never shown to the customer)", max_length=4000,
                                     widget=forms.Textarea(attrs={"rows": 4}))


class BlockForm(forms.Form):
    date_from = forms.DateField(widget=DATE, label="From")
    date_to = forms.DateField(widget=DATE, label="To (same day for one day)")
    session = forms.ModelChoiceField(BookingSession.objects.all(), required=False, empty_label="Whole day", label="Session")
    reason = forms.CharField(required=False, max_length=160, label="Reason (holiday, vacation...)")


SETTINGS_GROUPS = [
    ("Pricing and deposit", ["night_surcharge", "home_service_surcharge", "deposit_mode", "deposit_value"]),
    ("Booking policy", ["reservation_minutes", "cancellation_hours", "reschedule_hours", "reminder_hours_first", "reminder_hours_second",
                        "max_booking_days_ahead"]),
    ("Opening days (Sunday is always closed)", ["open_monday", "open_tuesday", "open_wednesday", "open_thursday", "open_friday", "open_saturday"]),
    ("Payment instructions shown to customers", ["momo_network", "momo_number", "momo_account_name", "bank_name", "bank_account_number",
                                                 "bank_account_name", "payment_instructions"]),
    ("Business contact", ["business_name", "tagline", "phone", "whatsapp_number", "email", "address", "google_maps_url"]),
    ("Social media", ["instagram_url", "facebook_url", "tiktok_url", "snapchat_url"]),
    ("Loyalty and referrals", ["loyalty_points_per_ghs", "loyalty_point_value_ghs", "referral_bonus_points"]),
]


class SettingsForm(forms.ModelForm):
    class Meta:
        model = BusinessSettings
        fields = [f for _, fs in SETTINGS_GROUPS for f in fs]
        widgets = {"payment_instructions": forms.Textarea(attrs={"rows": 3})}

    def clean_whatsapp_number(self):
        v = "".join(c for c in self.cleaned_data.get("whatsapp_number", "") if c.isdigit())
        return v

    def clean(self):
        d = super().clean()
        if d.get("reminder_hours_second") and d.get("reminder_hours_first") and d["reminder_hours_second"] >= d["reminder_hours_first"]:
            self.add_error("reminder_hours_second", "The second reminder must be closer to the appointment than the first.")
        if d.get("reservation_minutes") is not None and d["reservation_minutes"] < 10:
            self.add_error("reservation_minutes", "Allow at least 10 minutes for customers to pay.")
        return d


class SessionTimeForm(forms.ModelForm):
    class Meta:
        model = BookingSession
        fields = ["start_time"]
        widgets = {"start_time": forms.TimeInput(attrs={"type": "time"}, format="%H:%M")}


class BaseSessionFormSet(forms.BaseModelFormSet):
    def clean(self):
        super().clean()
        times = {f.instance.code: f.cleaned_data.get("start_time") for f in self.forms if f.cleaned_data}
        if len(times) == 3 and not (times["MORNING"] < times["AFTERNOON"] < times["NIGHT"]):
            raise forms.ValidationError("Sessions must start in order: morning, then afternoon, then night.")


SessionFormSet = forms.modelformset_factory(BookingSession, form=SessionTimeForm, formset=BaseSessionFormSet, extra=0)


FOCUS_WIDGET = {"focus_x": forms.NumberInput(attrs={"type": "range", "min": 0, "max": 100, "step": 1}),
                "focus_y": forms.NumberInput(attrs={"type": "range", "min": 0, "max": 100, "step": 1})}
FOCUS_LABELS = {"focus_x": "Move the visible part left or right", "focus_y": "Move the visible part up or down"}


class _FocusMixin:
    """Focus values are optional in a request: missing or blank keeps the current value (50 for a new photo)."""

    def _focus_init(self):
        for f in ("focus_x", "focus_y"):
            self.fields[f].required = False

    def _focus_value(self, name):
        v = self.cleaned_data.get(name)
        if v is None:
            return getattr(self.instance, name, None) if self.instance.pk else 50
        return v

    def clean_focus_x(self):
        return self._focus_value("focus_x")

    def clean_focus_y(self):
        return self._focus_value("focus_y")


class _ImageMixin:
    def clean_image(self):
        f = self.cleaned_data.get("image")
        if f and hasattr(f, "content_type"):  # a fresh upload, not the existing file
            return sanitize_image(f, "photo.jpg")
        return f


class ServiceForm(_FocusMixin, _ImageMixin, forms.ModelForm):
    image = forms.ImageField(required=False, validators=[validate_image_upload], label="Featured image")

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._focus_init()

    class Meta:
        model = Service
        fields = ["category", "name", "description", "price", "duration_minutes", "image", "focus_x", "focus_y", "is_active", "is_featured"]
        widgets = {"description": forms.Textarea(attrs={"rows": 4}), **FOCUS_WIDGET}
        labels = {"duration_minutes": "Estimated duration (minutes)", "price": "Price (GH₵)", "is_active": "Available to book",
                  "is_featured": "Feature on the homepage", **FOCUS_LABELS}


class CategoryForm(forms.ModelForm):
    class Meta:
        model = ServiceCategory
        fields = ["name", "sort_order"]


class GalleryForm(_FocusMixin, _ImageMixin, forms.ModelForm):
    image = forms.ImageField(validators=[validate_image_upload])

    class Meta:
        model = GalleryImage
        fields = ["image", "focus_x", "focus_y", "caption", "category", "is_featured", "is_published"]
        widgets = FOCUS_WIDGET
        labels = FOCUS_LABELS

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._focus_init()
        if self.instance.pk:
            self.fields["image"].required = False  # keep the current photo unless a new one is chosen


class CustomerForm(forms.Form):
    first_name = forms.CharField(max_length=60)
    last_name = forms.CharField(max_length=60)
    phone = forms.CharField(max_length=20, required=False)
    area = forms.CharField(max_length=120, required=False)
    address = forms.CharField(max_length=255, required=False)

    def clean_phone(self):
        v = self.cleaned_data.get("phone", "").strip()
        return normalize_phone(v) if v else ""


DT = forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M")


class PromotionForm(forms.ModelForm):
    class Meta:
        model = Promotion
        fields = ["code", "description", "kind", "value", "min_total", "starts_at", "ends_at", "max_uses", "is_active"]
        widgets = {"starts_at": DT, "ends_at": DT}
        labels = {"value": "Discount value (percent or GH₵ amount)", "min_total": "Minimum booking total (GH₵)", "is_active": "Active"}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        for f in ("starts_at", "ends_at"):
            self.fields[f].input_formats = ["%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S"]

    def clean_code(self):
        code = self.cleaned_data["code"].strip().upper()
        if not code.replace("-", "").replace("_", "").isalnum():
            raise forms.ValidationError("Use letters, numbers, - or _ only.")
        qs = Promotion.objects.filter(code=code).exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError("That code already exists.")
        return code

    def clean(self):
        d = super().clean()
        if d.get("kind") == "PERCENT" and d.get("value") and d["value"] >= 100:
            self.add_error("value", "A percentage must be below 100.")
        if d.get("ends_at") and d.get("starts_at") and d["ends_at"] <= d["starts_at"]:
            self.add_error("ends_at", "The end must be after the start.")
        return d


class DecisionForm(forms.Form):
    response = forms.CharField(required=False, max_length=500, label="Message to the customer",
                               widget=forms.Textarea(attrs={"rows": 2}))


class ReportRangeForm(forms.Form):
    date_from = forms.DateField(required=False, widget=DATE, label="From")
    date_to = forms.DateField(required=False, widget=DATE, label="To")


class ExportForm(forms.Form):
    kind = forms.ChoiceField(choices=[("bookings", "Bookings"), ("customers", "Customer records"), ("payments", "Payment report")])
    fmt = forms.ChoiceField(choices=[("csv", "CSV"), ("xlsx", "Excel (.xlsx)")], label="Format")
    date_from = forms.DateField(required=False, widget=DATE, label="From (optional)")
    date_to = forms.DateField(required=False, widget=DATE, label="To (optional)")
