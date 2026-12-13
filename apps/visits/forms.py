import re
from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.clients.models import Client
from .models import Visit
from .utils import in_bangladesh


def check_geo(form, lat_f, lng_f):
    d = form.cleaned_data
    lat, lng = d.get(lat_f), d.get(lng_f)
    if lat is None or lng is None:
        form.add_error(None, _("Location was not captured. Allow location access in your browser and press Retry."))
    elif not in_bangladesh(lat, lng):
        form.add_error(None, _("The location is outside Bangladesh and cannot be accepted."))


def geo_widgets(prefix):
    return {f"{prefix}_lat": forms.HiddenInput(attrs={"data-geo": "lat"}),
            f"{prefix}_lng": forms.HiddenInput(attrs={"data-geo": "lng"})}


class VisitStartForm(forms.ModelForm):
    class Meta:
        model = Visit
        fields = ["client", "purpose", "met_person_name", "met_person_designation", "met_person_phone",
                  "check_in_lat", "check_in_lng", "check_in_accuracy"]
        labels = {
            "client": _("Client"), "purpose": _("Purpose"), "met_person_name": _("Person met"),
            "met_person_designation": _("Designation"), "met_person_phone": _("Phone"),
        }
        widgets = {**geo_widgets("check_in"),
                   "check_in_accuracy": forms.HiddenInput(attrs={"data-geo": "acc"})}

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["client"].queryset = user.scope(Client.objects.all(), "owner").order_by("name")
        for f in ("check_in_lat", "check_in_lng", "check_in_accuracy"):
            self.fields[f].required = False

    def clean_met_person_phone(self):
        v = self.cleaned_data["met_person_phone"].strip()
        if not re.match(r"^[0-9+\-\s]{6,16}$", v):
            raise ValidationError(_("Enter a valid phone number."))
        return v

    def clean(self):
        super().clean()
        check_geo(self, "check_in_lat", "check_in_lng")
        return self.cleaned_data


class VisitCheckoutForm(forms.ModelForm):
    class Meta:
        model = Visit
        fields = ["notes", "outcome", "next_action", "next_followup_date", "check_out_lat", "check_out_lng"]
        labels = {
            "notes": _("Discussion"), "outcome": _("Outcome"), "next_action": _("Next action"),
            "next_followup_date": _("Next follow-up"),
        }
        widgets = {**geo_widgets("check_out"),
                   "notes": forms.Textarea(attrs={"rows": 3}),
                   "next_followup_date": forms.DateInput(attrs={"type": "date"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["notes"].required = True
        self.fields["outcome"].required = True
        for f in ("check_out_lat", "check_out_lng"):
            self.fields[f].required = False

    def clean_next_followup_date(self):
        d = self.cleaned_data.get("next_followup_date")
        if d and d < timezone.localdate():
            raise ValidationError(_("Follow-up date cannot be in the past."))
        return d

    def clean(self):
        super().clean()
        check_geo(self, "check_out_lat", "check_out_lng")
        return self.cleaned_data


class VisitCorrectionForm(forms.ModelForm):
    class Meta:
        model = Visit
        fields = ["met_person_name", "met_person_designation", "met_person_phone", "notes", "outcome",
                  "next_action", "last_correction_reason"]
        labels = {
            "met_person_name": _("Person met"), "met_person_designation": _("Designation"),
            "met_person_phone": _("Phone"), "notes": _("Discussion"), "outcome": _("Outcome"),
            "next_action": _("Next action"), "last_correction_reason": _("Correction reason"),
        }
        widgets = {"notes": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["last_correction_reason"] = ""
        self.fields["last_correction_reason"].required = True
        self.fields["notes"].required = True
        self.fields["outcome"].required = True

    def clean_met_person_phone(self):
        v = self.cleaned_data["met_person_phone"].strip()
        if not re.match(r"^[0-9+\-\s]{6,16}$", v):
            raise ValidationError(_("Enter a valid phone number."))
        return v
