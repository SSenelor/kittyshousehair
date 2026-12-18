from django.contrib import admin

from .models import BookingSession, Branch, Resource, ScheduleBlock

admin.site.register(Branch)
admin.site.register(Resource)
admin.site.register(BookingSession)


@admin.register(ScheduleBlock)
class ScheduleBlockAdmin(admin.ModelAdmin):
    list_display = ("date_from", "date_to", "session", "resource", "reason")
    list_filter = ("session",)
