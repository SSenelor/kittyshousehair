from django import forms
from django.contrib.auth import password_validation
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import ValidationError

from apps.core.validators import normalize_phone

from .models import CustomerProfile, User


class EmailLoginForm(AuthenticationForm):
    username = forms.EmailField(label="Email address", widget=forms.EmailInput(attrs={"autofocus": True, "autocomplete": "email"}))

    def clean_username(self):
        return self.cleaned_data["username"].strip().lower()


class RegisterForm(forms.Form):
    first_name = forms.CharField(max_length=60)
    last_name = forms.CharField(max_length=60)
    email = forms.EmailField()
    phone = forms.CharField(max_length=20, label="Phone number", help_text="Used to reach you about your appointment.")
    password1 = forms.CharField(label="Password", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))
    password2 = forms.CharField(label="Confirm password", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))
    referral_code = forms.CharField(max_length=10, required=False, label="Referral code (optional)")

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise ValidationError("An account with this email already exists. Try logging in.")
        return email

    def clean_phone(self):
        return normalize_phone(self.cleaned_data["phone"])

    def clean_referral_code(self):
        code = self.cleaned_data.get("referral_code", "").strip().upper()
        if not code:
            return ""
        if not CustomerProfile.objects.filter(referral_code=code).exists():
            raise ValidationError("We could not find that referral code.")
        return code

    def clean(self):
        data = super().clean()
        p1, p2 = data.get("password1"), data.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", "The two passwords do not match.")
        elif p1:
            candidate = User(email=data.get("email", ""), first_name=data.get("first_name", ""), last_name=data.get("last_name", ""))
            try:
                password_validation.validate_password(p1, candidate)
            except ValidationError as e:
                self.add_error("password1", e)
        return data

    def save(self):
        d = self.cleaned_data
        user = User.objects.create_user(d["email"], d["password1"], first_name=d["first_name"].strip(), last_name=d["last_name"].strip())
        profile = user.profile
        profile.phone = d["phone"]
        if d.get("referral_code"):
            referrer = CustomerProfile.objects.get(referral_code=d["referral_code"]).user
            if referrer.pk != user.pk:
                profile.referred_by = referrer
        profile.save()
        return user


class ProfileForm(forms.Form):
    first_name = forms.CharField(max_length=60)
    last_name = forms.CharField(max_length=60)
    phone = forms.CharField(max_length=20)
    area = forms.CharField(max_length=120, required=False, label="Area or neighbourhood")
    address = forms.CharField(max_length=255, required=False, label="Home address (for home service)")

    def __init__(self, *args, user, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_phone(self):
        return normalize_phone(self.cleaned_data["phone"])

    def save(self):
        d, u = self.cleaned_data, self.user
        u.first_name, u.last_name = d["first_name"].strip(), d["last_name"].strip()
        u.save(update_fields=["first_name", "last_name"])
        p = u.profile
        p.phone, p.area, p.address = d["phone"], d["area"].strip(), d["address"].strip()
        p.save()
        return u
