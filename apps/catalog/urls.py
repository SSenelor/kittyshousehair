from django.urls import path

from . import views

app_name = "catalog"
urlpatterns = [
    path("services/", views.service_list, name="list"),
    path("services/<slug:slug>/", views.service_detail, name="detail"),
    path("gallery/", views.gallery, name="gallery"),
]
