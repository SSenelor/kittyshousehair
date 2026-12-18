from decimal import Decimal, InvalidOperation

from django import forms

from apps.core.validators import normalize_phone


class LocationForm(forms.Form):
    location = forms.ChoiceField(choices=[("SALON", "Salon service"), ("HOME", "Home service")], widget=forms.RadioSelect)
    home_address = forms.CharField(max_length=255, required=False, label="Residential address")
    home_area = forms.CharField(max_length=120, required=False, label="Area or neighbourhood")
    home_contact_phone = forms.CharField(max_length=20, required=False, label="Contact number at this address")
    home_directions = forms.CharField(required=False, max_length=600, label="Additional directions",
                                      widget=forms.Textarea(attrs={"rows": 3}))
    home_map_link = forms.URLField(required=False, max_length=500, label="Google Maps link (optional)")
    home_lat = forms.CharField(required=False, widget=forms.HiddenInput)
    home_lng = forms.CharField(required=False, widget=forms.HiddenInput)

    def clean_home_contact_phone(self):
        v = self.cleaned_data.get("home_contact_phone", "").strip()
        return normalize_phone(v) if v else ""

    def _coord(self, name, lo, hi):
        raw = (self.cleaned_data.get(name) or "").strip()
        if not raw:
            return None
        try:
            d = Decimal(raw)
        except InvalidOperation:
            raise forms.ValidationError("Invalid location pin.")
        if not (lo <= d <= hi):
            raise forms.ValidationError("Invalid location pin.")
        return d.quantize(Decimal("0.000001"))

    def clean_home_lat(self):
        return self._coord("home_lat", Decimal(-90), Decimal(90))

    def clean_home_lng(self):
        return self._coord("home_lng", Decimal(-180), Decimal(180))

    def clean(self):
        d = super().clean()
        if d.get("location") == "HOME":
            if not d.get("home_address", "").strip():
                self.add_error("home_address", "Please enter your address so the stylist can find you.")
            if not d.get("home_area", "").strip():
                self.add_error("home_area", "Please enter your area or neighbourhood.")
        else:
            for k in ("home_address", "home_area", "home_contact_phone", "home_directions", "home_map_link"):
                d[k] = ""
            d["home_lat"] = d["home_lng"] = None
        if d.get("location") == "HOME" and (d.get("home_lat") is None) != (d.get("home_lng") is None):
            d["home_lat"] = d["home_lng"] = None
        if d.get("location") == "HOME" and d.get("home_lat") is not None and not d.get("home_map_link"):
            d["home_map_link"] = f"https://www.google.com/maps?q={d['home_lat']},{d['home_lng']}"
        return d


class DetailsForm(forms.Form):
    name = forms.CharField(max_length=120, label="Full name")
    email = forms.EmailField(label="Email address")
    phone = forms.CharField(max_length=20, label="Phone number", help_text="We may call or WhatsApp this number about your appointment.")
    notes = forms.CharField(required=False, max_length=1000, label="Special requests or instructions",
                            widget=forms.Textarea(attrs={"rows": 4}))

    def clean_phone(self):
        return normalize_phone(self.cleaned_data["phone"])

    def clean_email(self):
        return self.cleaned_data["email"].strip().lower()


class LookupForm(forms.Form):
    reference = forms.CharField(max_length=20, label="Booking reference", help_text="For example KH-AB12CD3")
    contact = forms.CharField(max_length=254, label="Email or phone number used to book")

    def clean_reference(self):
        return self.cleaned_data["reference"].strip().upper()


class ChangeRequestForm(forms.Form):
    from apps.scheduling.models import BookingSession as _S
    date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"), label="Preferred new date")
    session = forms.ModelChoiceField(_S.objects.all(), empty_label=None, label="Preferred session")
    message = forms.CharField(required=False, max_length=500, label="Anything we should know?", widget=forms.Textarea(attrs={"rows": 3}))


class ReviewForm(forms.Form):
    rating = forms.TypedChoiceField(choices=[(i, f"{i} star{'s' if i > 1 else ''}") for i in range(5, 0, -1)], coerce=int, widget=forms.RadioSelect, label="Your rating")
    comment = forms.CharField(min_length=10, max_length=1000, label="Tell us about your visit", widget=forms.Textarea(attrs={"rows": 5}))
