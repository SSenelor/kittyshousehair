from django.urls import path

from . import views

app_name = "bookings"
urlpatterns = [
    path("", views.start, name="start"),
    path("location/", views.location, name="location"),
    path("date/", views.date_step, name="date"),
    path("session/", views.session_step, name="session"),
    path("details/", views.details, name="details"),
    path("review/", views.summary, name="summary"),
    path("find/", views.lookup, name="lookup"),
    path("<str:reference>/cancel/", views.cancel, name="cancel"),
    path("<str:reference>/change/", views.change, name="change"),
    path("<str:reference>/review/", views.review, name="review"),
    path("<str:reference>/", views.detail, name="detail"),
]
