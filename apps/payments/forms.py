import re
from datetime import timedelta
from decimal import Decimal

from django import forms
from django.utils import timezone

from apps.core.images import sanitize_image
from apps.core.validators import validate_image_upload

from .models import Payment

REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 \-_/.]{3,39}$")


class PaymentSubmitForm(forms.Form):
    method = forms.ChoiceField(choices=[("MOMO", "Mobile Money"), ("BANK", "Bank transfer")], label="How did you pay?")
    amount = forms.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal("0.01"), label="Amount paid (GH₵)")
    reference = forms.CharField(max_length=40, label="Payment reference or transaction ID")
    payer_name = forms.CharField(max_length=120, required=False, label="Name on the payment (optional)")
    paid_at = forms.DateTimeField(label="When did you pay?", input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"],
                                  widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"))
    evidence = forms.ImageField(required=False, label="Screenshot or photo of the payment (optional)",
                                validators=[validate_image_upload], widget=forms.ClearableFileInput(attrs={"accept": "image/*"}))

    def clean_reference(self):
        ref = self.cleaned_data["reference"].strip()
        if not REF_RE.match(ref):
            raise forms.ValidationError("Enter the reference exactly as shown in your payment message (letters, numbers, - or /).")
        return ref.upper()

    def clean_paid_at(self):
        v = self.cleaned_data["paid_at"]
        if v > timezone.now() + timedelta(minutes=5):
            raise forms.ValidationError("The payment time cannot be in the future.")
        return v

    def clean_evidence(self):
        f = self.cleaned_data.get("evidence")
        return sanitize_image(f, "evidence.jpg") if f else None


class VerifyForm(forms.Form):
    amount = forms.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal("0.01"), label="Amount actually received (GH₵)")
    note = forms.CharField(required=False, max_length=500, label="Internal note (optional)")


class ReasonForm(forms.Form):
    reason = forms.CharField(max_length=500, label="Reason shown to the customer", widget=forms.Textarea(attrs={"rows": 3}))


class StaffPaymentForm(forms.Form):
    amount = forms.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal("0.01"), label="Amount received (GH₵)")
    method = forms.ChoiceField(choices=Payment.Method.choices)
    reference = forms.CharField(max_length=40, required=False, label="Reference (leave blank for cash)")
    note = forms.CharField(required=False, max_length=300, label="Note")

    def clean_reference(self):
        return self.cleaned_data["reference"].strip().upper()
