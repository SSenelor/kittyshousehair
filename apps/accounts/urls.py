from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy

from . import views

app_name = "accounts"
urlpatterns = [
    path("login/", views.ThrottledLoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),  # POST only
    path("register/", views.register, name="register"),
    path("", views.account, name="account"),
    path("reset/", views.ThrottledPasswordResetView.as_view(), name="reset"),
    path("reset/sent/", auth_views.PasswordResetDoneView.as_view(template_name="accounts/reset_done.html"), name="reset_done"),
    path("reset/<uidb64>/<token>/", auth_views.PasswordResetConfirmView.as_view(
        template_name="accounts/reset_confirm.html", success_url=reverse_lazy("accounts:reset_complete")), name="password_reset_confirm"),
    path("reset/complete/", auth_views.PasswordResetCompleteView.as_view(template_name="accounts/reset_complete.html"), name="reset_complete"),
    path("password/", auth_views.PasswordChangeView.as_view(
        template_name="accounts/password_change.html", success_url=reverse_lazy("accounts:account")), name="password_change"),
]
