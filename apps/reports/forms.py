from django import forms
from django.utils.translation import gettext_lazy as _
from .models import DailyReport


class ReportForm(forms.ModelForm):
    class Meta:
        model = DailyReport
        fields = ["summary", "calls_made", "other_work"]
        labels = {
            "summary": _("Summary of the day"), "calls_made": _("Phone calls made"),
            "other_work": _("Other work (office, travel, training)"),
        }
        widgets = {"summary": forms.Textarea(attrs={"rows": 4}), "other_work": forms.Textarea(attrs={"rows": 2})}
