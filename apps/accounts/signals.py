from django.contrib.auth.signals import user_logged_in, user_login_failed
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import CustomerProfile, User


@receiver(post_save, sender=User)
def create_profile(sender, instance, created, **kwargs):
    if created:
        CustomerProfile.objects.get_or_create(user=instance)


@receiver(user_logged_in)
def audit_login(sender, request, user, **kwargs):
    from apps.core.models import log_action
    if user.is_staff:  # staff sign-ins are always recorded; customer sign-ins are not (privacy, volume)
        log_action(user, "auth.login", user, f"Staff sign-in {user.email}", request=request)


@receiver(user_login_failed)
def audit_login_failed(sender, credentials, request=None, **kwargs):
    from apps.core.models import log_action
    email = str(credentials.get("username") or credentials.get("email") or "")[:120]  # never the password
    log_action(None, "auth.login_failed", None, f"Failed sign-in for {email}", request=request)
