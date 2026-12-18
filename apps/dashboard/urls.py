from django.urls import path

from . import views, views_bookings as vb, views_manage as vm, views_ops as vo, views_schedule as vs

app_name = "dashboard"
urlpatterns = [
    path("", views.home, name="home"),
    path("bookings/", vb.bookings_list, name="bookings"),
    path("bookings/<str:reference>/", vb.booking_detail, name="booking"),
    path("calendar/", vs.schedule, name="calendar"),
    path("payments/", views.payments_list, name="payments"),
    path("payments/<int:pk>/", views.payment_detail, name="payment"),
    path("customers/", vm.customers, name="customers"),
    path("customers/<int:pk>/", vm.customer_detail, name="customer"),
    path("services/", vm.services, name="services"),
    path("services/new/", vm.service_edit, name="service_new"),
    path("services/<int:pk>/edit/", vm.service_edit, name="service_edit"),
    path("services/<int:pk>/action/", vm.service_action, name="service_action"),
    path("categories/<int:pk>/action/", vm.category_action, name="category_action"),
    path("gallery/", vm.gallery, name="gallery"),
    path("gallery/<int:pk>/", vm.gallery_edit, name="gallery_edit"),
    path("requests/", vo.requests_view, name="requests"),
    path("reviews/", vo.reviews_view, name="reviews"),
    path("promotions/", vo.promotions, name="promotions"),
    path("promotions/new/", vo.promotion_edit, name="promotion_new"),
    path("promotions/<int:pk>/edit/", vo.promotion_edit, name="promotion_edit"),
    path("reports/", vo.reports_view, name="reports"),
    path("export/", vo.export_view, name="export"),
    path("notifications/", vm.notifications, name="notifications"),
    path("settings/", vm.settings_view, name="settings"),
    path("audit/", vm.audit, name="audit"),
]
