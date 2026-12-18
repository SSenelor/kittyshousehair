from django.contrib import admin

from .models import LoyaltyTransaction, Promotion, Review


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    list_display = ("user", "rating", "is_published", "created_at")
    list_filter = ("is_published", "rating")
    actions = ["publish"]

    @admin.action(description="Publish selected reviews")
    def publish(self, request, queryset):
        queryset.update(is_published=True)


admin.site.register(Promotion)
admin.site.register(LoyaltyTransaction)
