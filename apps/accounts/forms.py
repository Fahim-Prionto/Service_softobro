import re
import ipaddress
import logging
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm
from django import forms
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.contrib.auth.password_validation import validate_password

from .backends import user_for_identifier
from .models import TwoFactorSettings, User
from apps.geo.models import Division, Upazila

R = User.Role
BD_PHONE = re.compile(r"(?:\+?88)?(01[3-9]\d{8})")
security_logger = logging.getLogger("security")


class ProtectedAuthenticationForm(AuthenticationForm):
    MAX_ATTEMPTS = 5
    LOCKOUT_DURATION = timedelta(minutes=30)

    def _identity(self):
        raw_username = (self.data.get(self.username_field.name) or "").strip()
        if not raw_username:
            return "", "unknown"
        user = user_for_identifier(raw_username)
        username = (user.username if user else raw_username).casefold()
        raw_ip = self.request.META.get("REMOTE_ADDR", "")
        if getattr(settings, "USE_X_FORWARDED_FOR", False):
            forwarded = self.request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[0].strip()
            raw_ip = forwarded or raw_ip
        try:
            ip = str(ipaddress.ip_address(raw_ip))
        except ValueError:
            ip = "unknown"
        return username, ip

    def _record_failure(self, username, ip):
        from apps.audit.services import log
        from .models import LoginLockout

        with transaction.atomic():
            record, _ = LoginLockout.objects.get_or_create(username=username, ip_address=ip)
            record = LoginLockout.objects.select_for_update().get(pk=record.pk)
            now = timezone.now()
            if record.locked_until and record.locked_until <= now:
                record.failed_attempts = 0
                record.locked_until = None
            record.failed_attempts += 1
            newly_locked = record.failed_attempts >= self.MAX_ATTEMPTS
            if newly_locked:
                record.locked_until = now + self.LOCKOUT_DURATION
            record.save(update_fields=["failed_attempts", "locked_until", "updated_at"])
            if newly_locked:
                log(None, "LOGIN_LOCKED", record, "Repeated failed logins locked an account",
                    username=username, attempts=record.failed_attempts, locked_until=record.locked_until,
                    _request=self.request)
                security_logger.warning(
                    "Login lockout username=%s ip=%s", username, ip,
                )
            return record

    def clean(self):
        username, ip = self._identity()
        from .models import LoginLockout

        record = LoginLockout.objects.filter(username=username, ip_address=ip).first() if username else None
        if record and record.is_locked:
            raise ValidationError(_("Too many attempts. Try again later."))
        try:
            cleaned_data = super().clean()
        except ValidationError:
            if username:
                record = self._record_failure(username, ip)
                if record.is_locked:
                    raise ValidationError(_("Too many attempts. Try again later."))
            raise
        if username:
            LoginLockout.objects.filter(username=username, ip_address=ip).delete()
        return cleaned_data


class OnboardingPasswordChangeForm(PasswordChangeForm):
    def save(self, commit=True):
        user = super().save(commit=False)
        user.must_change_password = False
        if commit:
            user.save(update_fields=["password", "must_change_password"])
        return user


class PhoneMixin:
    def clean_phone(self):
        m = BD_PHONE.fullmatch(re.sub(r"[\s-]", "", self.cleaned_data["phone"]))
        if not m:
            raise ValidationError(_("Enter a valid Bangladesh mobile number (01XXXXXXXXX)."))
        phone = m.group(1)
        if User.objects.filter(phone=phone).exclude(pk=self.instance.pk).exists() or \
           User.objects.filter(username=phone).exclude(pk=self.instance.pk).exists():
            raise ValidationError(_("This phone number is already used."))
        return phone

    def clean_email(self):
        email = (self.cleaned_data.get("email") or "").strip()
        if email:
            email_exists = User.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists()
            if email_exists:
                raise ValidationError(_("This email address is already used."))
        return email


class UserCreateForm(PhoneMixin, forms.ModelForm):
    password = forms.CharField(widget=forms.PasswordInput, min_length=8,
                               help_text=_("Initial password (min 8 characters). The user can change it."))
    managed_divisions = forms.ModelMultipleChoiceField(
        queryset=Division.objects.all(), required=False, label=_("Managed divisions"),
        help_text=_("Choose one or more divisions for this manager."),
        widget=forms.CheckboxSelectMultiple,
    )
    assigned_divisions = forms.ModelMultipleChoiceField(
        queryset=Division.objects.all(), required=False, label=_("Assigned divisions"),
        help_text=_("Choose one or more divisions for this digital marketer."),
        widget=forms.CheckboxSelectMultiple,
    )
    assigned_upazilas = forms.ModelMultipleChoiceField(
        queryset=Upazila.objects.none(), required=False, label=_("Assigned upazilas"),
        help_text=_("Choose a division or district first, then add one or more upazilas."),
        widget=forms.SelectMultiple(attrs={"size": 8}),
    )

    class Meta:
        model = User
        fields = ["first_name", "last_name", "phone", "email", "nid", "address", "joining_date",
                  "photo", "role", "reports_to", "division", "managed_divisions", "assigned_divisions",
                  "district", "upazila", "assigned_upazilas"]
        labels = {
            "first_name": _("First name"), "last_name": _("Last name"), "phone": _("Phone"),
            "email": _("Email"), "nid": _("NID"), "address": _("Address"),
            "joining_date": _("Joining date"), "photo": _("Profile photo"),
            "role": _("Role"), "reports_to": _("Reports to"), "division": _("Division"),
            "district": _("District"), "upazila": _("Upazila"),
        }
        widgets = {"joining_date": forms.DateInput(attrs={"type": "date"}),
                   "address": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, creator, **kwargs):
        super().__init__(*args, **kwargs)
        self.creator = creator
        self.fields["role"].choices = [(r.value, r.label) for r in creator.creatable_roles()]
        self.fields["reports_to"].queryset = creator.visible_users().filter(is_active=True)
        self.fields["reports_to"].required = True
        self.fields["first_name"].required = True
        for f in ("division", "district", "upazila"):
            self.fields[f].required = False
        role = self.data.get("role") if self.is_bound else self.initial.get("role")
        if creator.role == R.DIV_MANAGER:
            self.fields["division"].queryset = creator.divisions_managed()
        division_id = self.data.get("division") if self.is_bound else self.initial.get("division")
        district_id = self.data.get("district") if self.is_bound else self.initial.get("district")
        try:
            division_id = int(getattr(division_id, "pk", division_id))
        except (TypeError, ValueError):
            division_id = None
        try:
            district_id = int(getattr(district_id, "pk", district_id))
        except (TypeError, ValueError):
            district_id = None
        if role == R.DIV_SALES and division_id:
            self.fields["assigned_upazilas"].queryset = Upazila.objects.filter(
                district__division_id=division_id)
        elif role == R.DISTRICT_SALES and district_id:
            self.fields["assigned_upazilas"].queryset = Upazila.objects.filter(
                district_id=district_id)

    def clean_password(self):
        password = self.cleaned_data["password"]
        validate_password(password, self.instance)
        return password

    def clean(self):
        d = super().clean()
        role, parent = d.get("role"), d.get("reports_to")
        if not role:
            return d
        if parent and not self.creator.valid_parents_for(role).filter(pk=parent.pk).exists():
            self.add_error("reports_to", _("This person cannot be the manager for the chosen role."))
        div, dist, upa = d.get("division"), d.get("district"), d.get("upazila")
        managed_divisions = list(d.get("managed_divisions", Division.objects.none()))
        assigned_divisions = list(d.get("assigned_divisions", Division.objects.none()))
        assigned_upazilas = d.get("assigned_upazilas")
        if role not in (R.DIV_SALES, R.DISTRICT_SALES):
            assigned_upazilas = Upazila.objects.none()
        if role == R.DIV_MANAGER:
            if not managed_divisions and div:
                managed_divisions = [div]
            if not managed_divisions:
                self.add_error("managed_divisions", _("Choose at least one division."))
            div = managed_divisions[0] if managed_divisions else None
            dist = upa = None
            assigned_divisions = []
        elif role == R.DIGITAL_MARKETER:
            if not assigned_divisions:
                self.add_error("assigned_divisions", _("Choose at least one division."))
            div = dist = upa = None
            managed_divisions = []
        else:
            managed_divisions = []
            assigned_divisions = []
            if role == R.DIV_SALES:
                if not div:
                    self.add_error("division", _("Division is required for this role."))
                dist = upa = None
            elif role == R.DISTRICT_SALES:
                if not dist:
                    self.add_error("district", _("District is required for this role."))
                else:
                    div, upa = dist.division, None
            elif role == R.UPAZILA_SALES:
                if not upa:
                    self.add_error("upazila", _("Upazila is required for this role."))
                else:
                    dist = upa.district
                    div = dist.division
        if parent and div:
            if parent.role == R.DIV_MANAGER:
                if not parent.divisions_managed().filter(pk=div.pk).exists():
                    self.add_error("reports_to", _("The area must be inside the manager's divisions."))
            elif parent.division_id and parent.division_id != div.id:
                self.add_error("reports_to", _("The area must be inside the manager's division."))
        d.update(
            division=div, managed_divisions=managed_divisions,
            assigned_divisions=assigned_divisions,
            district=dist, upazila=upa, assigned_upazilas=assigned_upazilas,
        )
        return d

    def save(self, commit=True):
        user = super().save(commit=False)
        user.username = user.phone
        user.set_password(self.cleaned_data["password"])
        user.must_change_password = True
        user.save()
        user.managed_divisions.set(self.cleaned_data["managed_divisions"])
        user.assigned_divisions.set(self.cleaned_data["assigned_divisions"])
        user.assigned_upazilas.set(self.cleaned_data["assigned_upazilas"])
        return user


class UserEditForm(PhoneMixin, forms.ModelForm):
    new_password = forms.CharField(widget=forms.PasswordInput, min_length=8, required=False,
                                   help_text="Leave empty to keep the current password.")

    class Meta:
        model = User
        fields = ["first_name", "last_name", "phone", "email", "nid", "address",
                  "joining_date", "photo", "is_active"]
        labels = {
            "first_name": _("First name"), "last_name": _("Last name"), "phone": _("Phone"),
            "email": _("Email"), "nid": _("NID"), "address": _("Address"),
            "joining_date": _("Joining date"), "photo": _("Profile photo"),
            "is_active": _("Active"),
        }
        widgets = {"joining_date": forms.DateInput(attrs={"type": "date"}),
                   "address": forms.Textarea(attrs={"rows": 2})}

    def clean_new_password(self):
        password = self.cleaned_data.get("new_password")
        if password:
            validate_password(password, self.instance)
        return password

    def save(self, commit=True):
        user = super().save(commit=False)
        user.username = user.phone
        if self.cleaned_data.get("new_password"):
            user.set_password(self.cleaned_data["new_password"])
            user.must_change_password = True
        user.save()
        return user


class ProfilePreferencesForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["language", "sms_enabled"]
        labels = {"language": _("Language"), "sms_enabled": _("SMS notifications enabled")}


class TwoFactorCodeForm(forms.Form):
    code = forms.CharField(max_length=32, label=_("Authenticator or recovery code"))


class TwoFactorPolicyForm(forms.Form):
    required_roles = forms.MultipleChoiceField(
        choices=User.Role.choices, required=False, label=_("Roles required to use two-factor login"))

    def __init__(self, *args, instance=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance = instance or TwoFactorSettings(required_roles=["SUPER_ADMIN"])
        selected = self.instance.required_roles
        self.initial["required_roles"] = [role for role in selected if role != "SUPER_ADMIN"]

    def clean_required_roles(self):
        return ["SUPER_ADMIN", *self.cleaned_data["required_roles"]]
