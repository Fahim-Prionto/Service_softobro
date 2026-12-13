from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from apps.visits.utils import in_bangladesh

from .models import AttendanceRecord, AttendanceSettings, LeaveRequest


class AttendanceLocationForm(forms.Form):
    lat = forms.DecimalField(max_digits=9, decimal_places=6, required=True,
                             widget=forms.HiddenInput(attrs={"data-geo": "lat"}))
    lng = forms.DecimalField(max_digits=9, decimal_places=6, required=True,
                             widget=forms.HiddenInput(attrs={"data-geo": "lng"}))
    accuracy = forms.IntegerField(min_value=1, max_value=100000, required=True,
                                  widget=forms.HiddenInput(attrs={"data-geo": "acc"}))

    def clean(self):
        cleaned = super().clean()
        lat, lng = cleaned.get("lat"), cleaned.get("lng")
        if lat is not None and lng is not None and not in_bangladesh(lat, lng):
            raise ValidationError(_("The location is outside Bangladesh and cannot be accepted."))
        return cleaned


class AttendanceCorrectionForm(forms.ModelForm):
    check_in_at = forms.DateTimeField(
        input_formats=["%Y-%m-%dT%H:%M"],
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
    )
    check_out_at = forms.DateTimeField(
        input_formats=["%Y-%m-%dT%H:%M"], required=False,
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
    )

    reason = forms.CharField(max_length=250, widget=forms.Textarea(attrs={"rows": 2}))

    class Meta:
        model = AttendanceRecord
        fields = ["check_in_at", "check_out_at"]
        labels = {"check_in_at": _("Check in"), "check_out_at": _("Check out")}
        widgets = {
            "check_in_at": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
            "check_out_at": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.initial["check_in_at"] = self.instance.check_in_at
            self.initial["check_out_at"] = self.instance.check_out_at
        self.fields["check_out_at"].required = False

    def clean_reason(self):
        reason = self.cleaned_data["reason"].strip()
        if not reason:
            raise ValidationError(_("A reason is required."))
        return reason

    def clean(self):
        cleaned = super().clean()
        check_in, check_out = cleaned.get("check_in_at"), cleaned.get("check_out_at")
        if check_in and timezone_local_date(check_in) != self.instance.date:
            self.add_error("check_in_at", _("Corrected check-in must remain on the attendance date."))
        if check_out and check_in and check_out <= check_in:
            self.add_error("check_out_at", _("Check-out must be after check-in."))
        return cleaned


def timezone_local_date(value):
    from django.utils import timezone

    return timezone.localtime(value).date() if timezone.is_aware(value) else value.date()


class LeaveRequestForm(forms.ModelForm):
    class Meta:
        model = LeaveRequest
        fields = ["date_from", "date_to", "leave_type", "reason"]
        labels = {
            "date_from": _("Date from"), "date_to": _("Date to"),
            "leave_type": _("Type"), "reason": _("Reason"),
        }
        widgets = {
            "date_from": forms.DateInput(attrs={"type": "date"}),
            "date_to": forms.DateInput(attrs={"type": "date"}),
            "reason": forms.Textarea(attrs={"rows": 3}),
        }

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get("date_from"), cleaned.get("date_to")
        if start and end and end < start:
            self.add_error("date_to", _("End date cannot be before start date."))
        return cleaned


class LeaveReviewForm(forms.Form):
    action = forms.ChoiceField(
        choices=(("approve", _("Approve")), ("reject", _("Reject"))), label=_("Action"))
    review_note = forms.CharField(
        max_length=250, required=False, label=_("Review note"),
        widget=forms.Textarea(attrs={"rows": 2}))

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("action") == "reject" and not cleaned.get("review_note", "").strip():
            self.add_error("review_note", _("A reason is required to reject leave."))
        return cleaned


class AttendanceSettingsForm(forms.ModelForm):
    class Meta:
        model = AttendanceSettings
        fields = ["work_start_time", "late_after_minutes"]
        labels = {
            "work_start_time": _("Work start time"),
            "late_after_minutes": _("Late grace period (minutes)"),
        }
        widgets = {"work_start_time": forms.TimeInput(attrs={"type": "time"})}

    def clean_late_after_minutes(self):
        value = self.cleaned_data["late_after_minutes"]
        if value > 240:
            raise ValidationError(_("Late grace period cannot exceed 240 minutes."))
        return value
