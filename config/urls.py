from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

from apps.core import views as core_views

# The Django admin is a break-glass tool: superusers only, at a URL you can change in .env.
admin.site.has_permission = lambda request: bool(request.user.is_active and request.user.is_superuser)
handler403 = "apps.core.views.error_403"
handler404 = "apps.core.views.error_404"
handler500 = "apps.core.views.error_500"

urlpatterns = [
    path("", core_views.home, name="home"),
    path("", include("apps.catalog.urls")),
    path("account/", include("apps.accounts.urls")),
    path("payments/", include("apps.payments.urls")),
    path("dashboard/", include("apps.dashboard.urls")),
    path("book/", include("apps.bookings.urls")),
    path("robots.txt", core_views.robots, name="robots"),
    path(settings.ADMIN_URL, admin.site.urls),
]
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
