import secrets

from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.db import models
from django.db.models.functions import Lower


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create(self, email, password, **extra):
        if not email:
            raise ValueError("An email address is required")
        user = self.model(email=self.normalize_email(email).lower(), **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra):
        extra.setdefault("is_staff", False)
        extra.setdefault("is_superuser", False)
        return self._create(email, password, **extra)

    def create_superuser(self, email, password=None, **extra):
        extra.setdefault("is_staff", True)
        extra.setdefault("is_superuser", True)
        return self._create(email, password, **extra)


OWNER_GROUP = "Owner"


class User(AbstractUser):
    """Email-based login. Staff (is_staff) can reach the dashboard; customers cannot."""

    username = None
    email = models.EmailField("email address", unique=True)
    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["first_name", "last_name"]
    objects = UserManager()

    class Meta:
        constraints = [models.UniqueConstraint(Lower("email"), name="unique_user_email_ci")]

    def __str__(self):
        return self.get_full_name() or self.email

    def save(self, *args, **kwargs):
        if self.is_superuser:
            self.is_staff = True  # a superuser can always open the dashboard
        super().save(*args, **kwargs)

    @property
    def is_owner(self):
        """Owners can change settings, prices and see the audit log. Superusers are always owners."""
        return self.is_active and (self.is_superuser or self.groups.filter(name=OWNER_GROUP).exists())


def _new_referral_code():
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "KH" + "".join(secrets.choice(alphabet) for _ in range(6))


class CustomerProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    phone = models.CharField(max_length=20, blank=True)
    area = models.CharField(max_length=120, blank=True, help_text="Neighbourhood, for home service")
    address = models.CharField(max_length=255, blank=True)
    referral_code = models.CharField(max_length=10, unique=True, editable=False)
    referred_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="referrals")
    loyalty_balance = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Profile of {self.user}"

    def save(self, *args, **kwargs):
        if not self.referral_code:
            code = _new_referral_code()
            while CustomerProfile.objects.filter(referral_code=code).exists():
                code = _new_referral_code()
            self.referral_code = code
        super().save(*args, **kwargs)
