from django.contrib import admin

from .models import Notification


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("created_at", "audience", "event", "recipient_email", "channel", "status")
    list_filter = ("audience", "channel", "status", "event")
