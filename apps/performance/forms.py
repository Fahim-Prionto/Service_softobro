from django import forms
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.clients.models import Client
from .models import CommissionSettings, CommissionSlab, Sale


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
        fields = ["basis", "override_div_sales_pct", "override_div_manager_pct"]
        labels = {
            "basis": _("Commission basis"),
            "override_div_sales_pct": _("Divisional Sales override %"),
            "override_div_manager_pct": _("Divisional Manager override %"),
        }


class SlabForm(forms.ModelForm):
    class Meta:
        model = CommissionSlab
        fields = ["achievement_from_pct", "rate_pct"]
        labels = {"achievement_from_pct": _("From target achievement %"),
                  "rate_pct": _("Commission rate %")}

    def clean_rate_pct(self):
        r = self.cleaned_data["rate_pct"]
        if not 0 <= r <= 100:
            raise forms.ValidationError(_("Rate must be between 0 and 100."))
        return r

    def clean_achievement_from_pct(self):
        a = self.cleaned_data["achievement_from_pct"]
        if a < 0:
            raise forms.ValidationError(_("Cannot be negative."))
        return a
