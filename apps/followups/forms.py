from django import forms
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.clients.models import Client
from .models import FollowUp


class FollowUpForm(forms.ModelForm):
    class Meta:
        model = FollowUp
        fields = ["client", "assigned_to", "due_date", "note"]
        labels = {
            "client": _("Client"), "assigned_to": _("Assigned to"),
            "due_date": _("Due date"), "note": _("Note"),
        }
        widgets = {"due_date": forms.DateInput(attrs={"type": "date"})}

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields["client"].queryset = user.scope(Client.objects.all(), "owner").order_by("name")
        a = self.fields["assigned_to"]
        a.queryset = user.visible_users().filter(is_active=True).order_by("first_name")
        a.label_from_instance = lambda u: f"{u.display_name} - {u.get_role_display()}" + (" (me)" if u.pk == user.pk else "")
        a.initial = user.pk

    def clean_due_date(self):
        d = self.cleaned_data["due_date"]
        if d < timezone.localdate():
            raise forms.ValidationError(_("Due date cannot be in the past."))
        return d

    def clean(self):
        d = super().clean()
        client, who = d.get("client"), d.get("assigned_to")
        if client and who and not who.visible_users().filter(pk=client.owner_id).exists():
            self.add_error("client", _("This client is outside that person's team, so they could not visit it."))
        return d
