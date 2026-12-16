from django import forms
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.clients.models import Client
from .models import CommissionSettings, Sale


class SaleForm(forms.ModelForm):
    class Meta:
        model = Sale
        fields = ["client", "amount", "sold_on", "note"]
        labels = {"client": _("Client"), "amount": _("Sale amount (BDT)"),
                  "sold_on": _("Sale date"), "note": _("Note")}
        widgets = {"sold_on": forms.DateInput(attrs={"type": "date"})}

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["client"].queryset = user.scope(Client.objects.all(), "owner").order_by("name")
        self.fields["sold_on"].initial = timezone.localdate()

    def clean_amount(self):
        a = self.cleaned_data["amount"]
        if a <= 0:
            raise forms.ValidationError(_("Amount must be more than zero."))
        return a

    def clean_sold_on(self):
        d = self.cleaned_data["sold_on"]
        if d > timezone.localdate():
            raise forms.ValidationError(_("Sale date cannot be in the future."))
        return d


class SettingsForm(forms.ModelForm):
    class Meta:
        model = CommissionSettings
        fields = [
            "basis", "sales_commission_pct", "minimum_achievement_pct", "div_manager_commission_pct",
        ]
        labels = {
            "basis": _("Commission basis"),
            "sales_commission_pct": _("Sales commission %"),
            "minimum_achievement_pct": _("Minimum target achievement %"),
            "div_manager_commission_pct": _("Divisional Manager division commission %"),
        }

    def clean_sales_commission_pct(self):
        return self._validate_percentage("sales_commission_pct")

    def clean_minimum_achievement_pct(self):
        return self._validate_percentage("minimum_achievement_pct")

    def clean_div_manager_commission_pct(self):
        return self._validate_percentage("div_manager_commission_pct")

    def _validate_percentage(self, field_name):
        value = self.cleaned_data[field_name]
        if not 0 <= value <= 100:
            raise forms.ValidationError(_("Percentage must be between 0 and 100."))
        return value
