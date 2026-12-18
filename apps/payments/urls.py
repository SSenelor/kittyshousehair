from django.urls import path

from . import views

app_name = "payments"
urlpatterns = [
    path("evidence/<int:pk>/", views.evidence, name="evidence"),
    path("receipt/<str:reference>/<int:pk>/", views.receipt, name="receipt"),
    path("confirmation/<str:reference>/", views.confirmation, name="confirmation"),
]
