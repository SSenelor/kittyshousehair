from django.contrib import admin

from .models import GalleryImage, Service, ServiceCategory


@admin.register(ServiceCategory)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "sort_order")
    prepopulated_fields = {"slug": ("name",)}


@admin.register(Service)
class ServiceAdmin(admin.ModelAdmin):
    list_display = ("name", "category", "price", "duration_minutes", "is_active", "is_featured")
    list_filter = ("category", "is_active", "is_featured")
    search_fields = ("name",)


@admin.register(GalleryImage)
class GalleryAdmin(admin.ModelAdmin):
    list_display = ("__str__", "category", "is_featured", "is_published")
    list_filter = ("category", "is_featured", "is_published")
