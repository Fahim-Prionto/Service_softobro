from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class FollowUp(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", _("Pending")
        DONE = "DONE", _("Done")
        CANCELLED = "CANCELLED", _("Cancelled")

    client = models.ForeignKey("clients.Client", on_delete=models.CASCADE, related_name="followups")
    visit = models.ForeignKey("visits.Visit", null=True, blank=True, on_delete=models.SET_NULL,
                              related_name="created_followups")      # visit that created it
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="followups")
    assigned_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    due_date = models.DateField()
    note = models.CharField(max_length=250, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    completed_at = models.DateTimeField(null=True, blank=True)
    completed_by_visit = models.ForeignKey("visits.Visit", null=True, blank=True, on_delete=models.SET_NULL,
                                           related_name="completed_followups")
    result_note = models.CharField(max_length=250, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["due_date"]
        indexes = [models.Index(fields=["assigned_to", "status", "due_date"])]

    @property
    def is_overdue(self):
        return self.status == self.Status.PENDING and self.due_date < timezone.localdate()
