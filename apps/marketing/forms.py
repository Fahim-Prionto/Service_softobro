from django import forms
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import User

from .constants import CRM_ASSIGNABLE_ROLES
from .models import Lead, LeadActivity, LeadCategory


class CRMUserChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return obj.display_name


class LeadCategoryForm(forms.ModelForm):
    class Meta:
        model = LeadCategory
        fields = ["name"]
        labels = {"name": _("Category name")}


class LeadCreateForm(forms.ModelForm):
    assigned_to = CRMUserChoiceField(
        queryset=User.objects.none(), required=False, label=_("Assign to"))
    next_follow_up = forms.DateField(
        required=False, widget=forms.DateInput(attrs={"type": "date"}), label=_("Next follow-up"))

    class Meta:
        model = Lead
        fields = ["name", "phone", "source", "category", "assigned_to", "next_follow_up"]

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["category"].queryset = LeadCategory.objects.all()
        self.fields["assigned_to"].queryset = assignable_users(user)
        self.initial.setdefault("next_follow_up", timezone.localdate())
        if user.role in CRM_ASSIGNABLE_ROLES:
            self.initial.setdefault("assigned_to", user.pk)

    def clean_phone(self):
        phone = self.cleaned_data["phone"].strip()
        if Lead.objects.filter(phone__iexact=phone).exists():
            raise forms.ValidationError(_("A lead with this phone number already exists."))
        return phone


class LeadUpdateForm(forms.ModelForm):
    assigned_to = CRMUserChoiceField(
        queryset=User.objects.none(), required=False, label=_("Assigned to"))
    next_follow_up = forms.DateField(
        required=False, widget=forms.DateInput(attrs={"type": "date"}), label=_("Next follow-up"))

    class Meta:
        model = Lead
        fields = ["status", "assigned_to", "next_follow_up"]

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["assigned_to"].queryset = assignable_users(user)


def assignable_users(user):
    users = User.objects.filter(
        role__in=CRM_ASSIGNABLE_ROLES, is_active=True
    ).order_by("first_name", "last_name")
    if user.role == User.Role.SUPER_ADMIN:
        return users
    if user.role == User.Role.DIGITAL_MARKETER:
        return users.filter(role=User.Role.DIGITAL_MARKETER)
    return users.filter(path__startswith=user.path)


class LeadNoteForm(forms.ModelForm):
    class Meta:
        model = LeadActivity
        fields = ["note"]
        widgets = {"note": forms.Textarea(attrs={"rows": 3})}
        labels = {"note": _("Follow-up note")}
