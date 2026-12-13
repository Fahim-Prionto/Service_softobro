from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class DailyReport(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", _("Draft")
        SUBMITTED = "SUBMITTED", _("Submitted")
        APPROVED = "APPROVED", _("Approved")
        RETURNED = "RETURNED", _("Returned for changes")

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="reports")
    date = models.DateField()
    summary = models.TextField("Summary of the day", blank=True)
    calls_made = models.PositiveIntegerField("Phone calls made", default=0)
    other_work = models.TextField("Other work (office, travel, training)", blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    submitted_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                    on_delete=models.PROTECT, related_name="+")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    manager_comment = models.TextField(blank=True)

    class Meta:
        ordering = ["-date"]
        constraints = [models.UniqueConstraint(fields=["user", "date"], name="one_report_per_user_day")]

    @property
    def is_editable(self):
        return self.status in (self.Status.DRAFT, self.Status.RETURNED)

    @property
    def is_late(self):
        return bool(self.submitted_at) and timezone.localtime(self.submitted_at).date() > self.date

    def visits(self):
        """The day's visits, built automatically (visits cannot be edited, so this is stable)."""
        from apps.visits.models import Visit
        return Visit.objects.filter(user_id=self.user_id, check_in_at__date=self.date) \
            .select_related("client").order_by("check_in_at")
