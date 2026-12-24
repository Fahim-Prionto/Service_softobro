from django.contrib.auth.models import AbstractUser, UserManager
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


def default_required_2fa_roles():
    return ["SUPER_ADMIN"]


def invalidate_user_sessions(user_id):
    from django.contrib.sessions.models import Session

    for session in Session.objects.all().iterator():
        if session.get_decoded().get("_auth_user_id") == str(user_id):
            session.delete()


class AppUserManager(UserManager):
    def create_superuser(self, username, email=None, password=None, **extra):
        extra.setdefault("role", "SUPER_ADMIN")
        return super().create_superuser(username, email, password, **extra)


class User(AbstractUser):
    class Role(models.TextChoices):
        SUPER_ADMIN = "SUPER_ADMIN", _("Super Admin")
        DIGITAL_MARKETER = "DIGITAL_MARKETER", _("Digital Marketer")
        DIV_MANAGER = "DIV_MANAGER", _("Divisional Manager")
        DIV_SALES = "DIV_SALES", _("Divisional Sales")
        DISTRICT_SALES = "DISTRICT_SALES", _("District Sales")
        UPAZILA_SALES = "UPAZILA_SALES", _("Upazila Sales")

    # Who may sit directly under whom.
    ALLOWED_PARENT = {
        Role.DIGITAL_MARKETER: [Role.SUPER_ADMIN],
        Role.DIV_MANAGER: [Role.SUPER_ADMIN],
        Role.DIV_SALES: [Role.DIV_MANAGER],
        Role.DISTRICT_SALES: [Role.DIV_SALES],
        Role.UPAZILA_SALES: [Role.DIV_SALES],   # reports directly to Divisional Sales
    }
    # Which roles each role may create.
    CREATABLE = {
        Role.SUPER_ADMIN: [Role.DIGITAL_MARKETER, Role.DIV_MANAGER, Role.DIV_SALES,
                           Role.DISTRICT_SALES, Role.UPAZILA_SALES],
        Role.DIV_MANAGER: [Role.DIV_SALES],
        Role.DIV_SALES: [Role.DISTRICT_SALES, Role.UPAZILA_SALES],
    }

    role = models.CharField(max_length=20, choices=Role.choices)
    phone = models.CharField(max_length=15, unique=True)
    nid = models.CharField("NID", max_length=20, blank=True)
    photo = models.ImageField(upload_to="profiles/", blank=True)
    address = models.TextField(blank=True)
    joining_date = models.DateField(null=True, blank=True)

    reports_to = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT,
                                   related_name="team", verbose_name="Reports to")
    # Materialized path like "1/4/9/": "everyone under me" = path__startswith (one indexed query).
    path = models.CharField(max_length=255, db_index=True, editable=False, default="")
    must_change_password = models.BooleanField(default=False)
    language = models.CharField(max_length=2, choices=(("en", _("English")), ("bn", "বাংলা")), default="en")
    sms_enabled = models.BooleanField(default=True)
    totp_secret = models.CharField(max_length=64, blank=True)
    totp_recovery_codes = models.JSONField(default=list, blank=True)
    two_factor_enabled = models.BooleanField(default=False)

    division = models.ForeignKey("geo.Division", null=True, blank=True, on_delete=models.PROTECT)
    managed_divisions = models.ManyToManyField(
        "geo.Division", blank=True, related_name="managers")
    assigned_divisions = models.ManyToManyField(
        "geo.Division", blank=True, related_name="assigned_marketers")
    district = models.ForeignKey("geo.District", null=True, blank=True, on_delete=models.PROTECT)
    upazila = models.ForeignKey("geo.Upazila", null=True, blank=True, on_delete=models.PROTECT)
    assigned_upazilas = models.ManyToManyField(
        "geo.Upazila", blank=True, related_name="assigned_sales_users")

    objects = AppUserManager()
    REQUIRED_FIELDS = ["phone"]

    def save(self, *args, **kwargs):
        old = None
        if self.pk:
            old = User.objects.filter(pk=self.pk).values("password", "is_active").first()
        super().save(*args, **kwargs)
        new_path = (self.reports_to.path if self.reports_to_id else "") + f"{self.pk}/"
        if new_path != self.path:
            self.path = new_path
            super().save(update_fields=["path"])
        update_fields = kwargs.get("update_fields")
        password_changed = old and old["password"] != self.password and (
            update_fields is None or "password" in update_fields)
        deactivated = old and old["is_active"] and not self.is_active and (
            update_fields is None or "is_active" in update_fields)
        if password_changed or deactivated:
            invalidate_user_sessions(self.pk)


    # ---- hierarchy helpers
    def visible_users(self):
        """Me + everyone below me (Super Admin: everyone)."""
        if self.role == self.Role.SUPER_ADMIN:
            return User.objects.all()
        return User.objects.filter(path__startswith=self.path)

    def creatable_roles(self):
        return self.CREATABLE.get(self.role, [])

    def valid_parents_for(self, role):
        return self.visible_users().filter(role__in=self.ALLOWED_PARENT.get(role, []), is_active=True)

    def divisions_managed(self):
        divisions = self.managed_divisions.all()
        if self.role == self.Role.DIV_MANAGER and not divisions.exists() and self.division_id:
            from apps.geo.models import Division

            return Division.objects.filter(pk=self.division_id)
        return divisions

    def can_manage(self, target):
        return self.pk != target.pk and (
            self.role == self.Role.SUPER_ADMIN or target.path.startswith(self.path))

    def scope(self, qs, field="user"):
        """Limit any queryset to records owned by me or my team (reusable permission filter)."""
        if self.role == self.Role.SUPER_ADMIN:
            return qs
        return qs.filter(**{f"{field}__path__startswith": self.path})

    @property
    def area_display(self):
        from django.utils.translation import get_language

        name_field = "name_bn" if get_language() == "bn" else "name_en"
        assigned_names = [
            getattr(upazila, name_field) for upazila in self.assigned_upazilas.all()
        ]
        parts = [", ".join(assigned_names)]
        if self.role == self.Role.DIV_MANAGER:
            divisions = list(self.divisions_managed())
            parts.extend(getattr(division, name_field) for division in divisions)
        elif self.role == self.Role.DIGITAL_MARKETER:
            parts.extend(
                self.assigned_divisions.values_list(name_field, flat=True)
            )
        else:
            parts.extend(
                getattr(place, name_field)
                for place in (self.upazila, self.district, self.division) if place
            )
        return ", ".join(part for part in parts if part) or "Bangladesh (all)"

    @property
    def display_name(self):
        return self.get_full_name() or self.username

    @property
    def requires_two_factor(self):
        from .two_factor import required_roles

        return self.role in required_roles()


class DeletionRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", _("Pending")
        APPROVED = "APPROVED", _("Approved")
        REJECTED = "REJECTED", _("Rejected")

    requester = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="deletion_requests")
    target_content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    target_object_id = models.CharField(max_length=100)
    target = GenericForeignKey("target_content_type", "target_object_id")
    target_label = models.CharField(max_length=300)
    reason = models.CharField(max_length=500, blank=True)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    reviewed_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["status", "-created_at"], name="deletion_status_created_idx"),
        ]

    def clean(self):
        if self.requester_id and self.requester.role == User.Role.SUPER_ADMIN:
            raise ValidationError(_("Super Admin deletion requests must be deleted directly."))

    def approve(self, reviewer):
        if reviewer.role != User.Role.SUPER_ADMIN or self.status != self.Status.PENDING:
            return False
        target = self.target
        if target is None:
            self.status = self.Status.APPROVED
            self.reviewed_by = reviewer
            self.reviewed_at = timezone.now()
            self.review_note = _("Target no longer exists.")
            self.save(update_fields=["status", "reviewed_by", "reviewed_at", "review_note"])
            return True
        target.delete()
        self.target = None
        self.status = self.Status.APPROVED
        self.reviewed_by = reviewer
        self.reviewed_at = timezone.now()
        self.save(update_fields=["status", "reviewed_by", "reviewed_at"])
        return True

    def reject(self, reviewer, note=""):
        if reviewer.role != User.Role.SUPER_ADMIN or self.status != self.Status.PENDING:
            return False
        self.status = self.Status.REJECTED
        self.reviewed_by = reviewer
        self.reviewed_at = timezone.now()
        self.review_note = str(note)[:500]
        self.save(update_fields=["status", "reviewed_by", "reviewed_at", "review_note"])
        return True


class LoginLockout(models.Model):
    username = models.CharField(max_length=150)
    ip_address = models.CharField(max_length=45)
    failed_attempts = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["username", "ip_address"], name="unique_login_lockout_identity_ip"),
        ]

    @property
    def is_locked(self):
        return bool(self.locked_until and self.locked_until > timezone.now())


class TwoFactorSettings(models.Model):
    enabled = models.BooleanField(default=True)
    required_roles = models.JSONField(default=default_required_2fa_roles)
    updated_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(pk=1)[0]

    def save(self, *args, **kwargs):
        if User.Role.SUPER_ADMIN not in self.required_roles:
            self.required_roles = [User.Role.SUPER_ADMIN, *self.required_roles]
        result = super().save(*args, **kwargs)
        return result
