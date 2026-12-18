from django.apps import AppConfig


class AccountsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.accounts"
    label = "accounts"

    def ready(self):
        from django.db.models.signals import post_migrate

        from . import signals  # noqa: F401

        def make_owner_group(sender, **kw):
            from django.contrib.auth.models import Group
            Group.objects.get_or_create(name="Owner")

        post_migrate.connect(make_owner_group, sender=self)
