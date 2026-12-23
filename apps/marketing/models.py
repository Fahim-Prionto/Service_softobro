from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class LeadCategory(models.Model):
    name = models.CharField(max_length=80, unique=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "lead categories"

    def __str__(self):
        return self.name


class Lead(models.Model):
    class Source(models.TextChoices):
        FACEBOOK = "FACEBOOK", _("Facebook")
        WHATSAPP = "WHATSAPP", _("WhatsApp")
        OTHER = "OTHER", _("Other")

    class Status(models.TextChoices):
        NEW = "NEW", _("New lead")
        CONNECTED = "CONNECTED", _("Connected")
        FOLLOW_UP = "FOLLOW_UP", _("Follow up")
        INTERESTED = "INTERESTED", _("Interested")
        WON = "WON", _("Won")
        LOST = "LOST", _("Lost")

    name = models.CharField(max_length=150)
    phone = models.CharField(max_length=30)
    source = models.CharField(max_length=12, choices=Source.choices, default=Source.FACEBOOK)
    category = models.ForeignKey(
        LeadCategory, on_delete=models.PROTECT, related_name="leads")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.NEW)
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="marketing_leads")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="created_marketing_leads")
    next_follow_up = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-pk"]
        indexes = [
            models.Index(fields=["status", "next_follow_up"]),
            models.Index(fields=["assigned_to", "status"]),
        ]

    def __str__(self):
        return self.name


class LeadActivity(models.Model):
    class Kind(models.TextChoices):
        CREATED = "CREATED", _("Lead created")
        UPDATED = "UPDATED", _("Lead updated")
        NOTE = "NOTE", _("Follow-up note")

    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name="activities")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="marketing_activities")
    kind = models.CharField(max_length=8, choices=Kind.choices)
    note = models.TextField(max_length=1000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.get_kind_display()}: {self.lead}"
