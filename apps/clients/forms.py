import re
from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _
from .models import Client, ClientContact

PHONE = re.compile(r"^[0-9+\-\s]{6,16}$")


def clean_phone_value(v, required=False):
    v = (v or "").strip()
    if v and not PHONE.match(v):
        raise ValidationError(_("Enter a valid phone number."))
    return v


class ClientForm(forms.ModelForm):
    class Meta:
        model = Client
        fields = ["name", "client_type", "phone", "address", "division", "district", "upazila",
                  "service_interest", "status"]
        labels = {
            "name": _("Name"), "client_type": _("Type"), "phone": _("Phone"),
            "address": _("Address"), "division": _("Division"), "district": _("District"),
            "upazila": _("Upazila"), "service_interest": _("Service interest"), "status": _("Status"),
        }
        widgets = {"address": forms.Textarea(attrs={"rows": 2})}

    def clean_phone(self):
        return clean_phone_value(self.cleaned_data.get("phone"))

    def clean(self):
        d = super().clean()
        div, dist, upa = d.get("division"), d.get("district"), d.get("upazila")
        if div and dist and dist.division_id != div.id:
            self.add_error("district", _("This district is not in the chosen division."))
        if dist and upa and upa.district_id != dist.id:
            self.add_error("upazila", _("This upazila is not in the chosen district."))
        return d


class ContactForm(forms.ModelForm):
    class Meta:
        model = ClientContact
        fields = ["name", "designation", "phone", "email"]
        labels = {
            "name": _("Name"), "designation": _("Designation"),
            "phone": _("Phone"), "email": _("Email"),
        }

    def clean_phone(self):
        return clean_phone_value(self.cleaned_data.get("phone"))
