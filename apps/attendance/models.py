from datetime import datetime, time, timedelta
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class AttendanceSettings(models.Model):
    work_start_time = models.TimeField(default=time(9, 0))
    late_after_minutes = models.PositiveSmallIntegerField(default=15)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(pk=1)[0]

    def save(self, *args, **kwargs):
        return super().save(*args, **kwargs)


class AttendanceRecord(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="attendance_records")
    date = models.DateField()
    check_in_at = models.DateTimeField()
    check_in_lat = models.DecimalField(max_digits=9, decimal_places=6)
    check_in_lng = models.DecimalField(max_digits=9, decimal_places=6)
    check_in_accuracy = models.PositiveIntegerField(help_text="metres")
    check_out_at = models.DateTimeField(null=True, blank=True)
    check_out_lat = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    check_out_lng = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    check_out_accuracy = models.PositiveIntegerField(null=True, blank=True, help_text="metres")
    correction_reason = models.CharField(max_length=250, blank=True)
    corrected_at = models.DateTimeField(null=True, blank=True)
    corrected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        ordering = ["-date", "-check_in_at"]
        constraints = [
            models.UniqueConstraint(fields=["user", "date"], name="one_attendance_per_user_day"),
        ]
        indexes = [models.Index(fields=["date", "user"])]

    @property
    def is_open(self):
        return self.check_out_at is None

    @property
    def forgot_checkout(self):
        return self.is_open and self.date < timezone.localdate()

    @property
    def is_late(self):
        config = self.__dict__.get("_attendance_config")
        if config is None:
            config = AttendanceSettings.objects.filter(pk=1).first() or AttendanceSettings()
        local_check_in = timezone.localtime(self.check_in_at)
        cutoff = timezone.make_aware(datetime.combine(self.date, config.work_start_time)
                                     + timedelta(minutes=config.late_after_minutes))
        return local_check_in > cutoff

    @property
    def hours_worked(self):
        if self.check_out_at is None:
            return None
        minutes = Decimal(str((self.check_out_at - self.check_in_at).total_seconds() / 60))
        return (minutes / Decimal(60)).quantize(Decimal("0.01"))


class LeaveRequest(models.Model):
    class LeaveType(models.TextChoices):
        CASUAL = "CASUAL", _("Casual")
        SICK = "SICK", _("Sick")
        OTHER = "OTHER", _("Other")

    class Status(models.TextChoices):
        PENDING = "PENDING", _("Pending")
        APPROVED = "APPROVED", _("Approved")
        REJECTED = "REJECTED", _("Rejected")

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="leave_requests")
    date_from = models.DateField()
    date_to = models.DateField()
    leave_type = models.CharField(max_length=10, choices=LeaveType.choices)
    reason = models.TextField(max_length=1000)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.CharField(max_length=250, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date_from", "-created_at"]
        indexes = [
            models.Index(fields=["user", "status", "date_from", "date_to"]),
        ]

    def covers(self, day):
        return self.status == self.Status.APPROVED and self.date_from <= day <= self.date_to
