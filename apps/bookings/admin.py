from django.contrib import admin

from .models import Booking, BookingChangeRequest


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = ("reference", "customer_name", "service", "date", "session", "status", "total_amount")
    list_filter = ("status", "session", "location_type")
    search_fields = ("reference", "customer_name", "customer_email", "customer_phone")
    date_hierarchy = "date"


admin.site.register(BookingChangeRequest)
