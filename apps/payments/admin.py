from django.contrib import admin

from .models import Payment, PaymentVerification


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ("reference", "booking", "amount", "status", "paid_at", "verified_by")
    list_filter = ("status", "method", "kind")
    search_fields = ("reference", "booking__reference")


admin.site.register(PaymentVerification)
