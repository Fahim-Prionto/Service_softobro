from django.conf import settings
from django.db import models

FAR_METRES = 500   # check-in farther than this from the client's saved location is flagged


class Visit(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="visits")
    client = models.ForeignKey("clients.Client", on_delete=models.PROTECT, related_name="visits")
    purpose = models.CharField(max_length=200)

    # Times are always set by the server, never trusted from the browser.
    check_in_at = models.DateTimeField()
    check_in_lat = models.DecimalField(max_digits=9, decimal_places=6)
    check_in_lng = models.DecimalField(max_digits=9, decimal_places=6)
    check_in_accuracy = models.PositiveIntegerField(null=True, blank=True, help_text="metres")
    check_out_at = models.DateTimeField(null=True, blank=True)
    check_out_lat = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    check_out_lng = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    distance_from_client_m = models.PositiveIntegerField(null=True, blank=True)

    met_person_name = models.CharField("Person met", max_length=100)
    met_person_designation = models.CharField("Designation", max_length=80, blank=True)
    met_person_phone = models.CharField("Person's phone", max_length=20)

    notes = models.TextField("Discussion notes", blank=True)
    outcome = models.CharField(max_length=200, blank=True)
    next_action = models.CharField(max_length=200, blank=True)
    next_followup_date = models.DateField("Next follow-up date", null=True, blank=True)

    # A completed visit is never edited by its owner. A manager can correct it, with a reason (also in the audit log).
    last_correction_reason = models.CharField("Reason for correction", max_length=250, blank=True)
    corrected_at = models.DateTimeField(null=True, blank=True)
    corrected_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        ordering = ["-check_in_at"]
        indexes = [models.Index(fields=["user", "check_in_at"])]

    @property
    def is_open(self):
        return self.check_out_at is None

    @property
    def duration_minutes(self):
        return int((self.check_out_at - self.check_in_at).total_seconds() // 60) if self.check_out_at else None

    @property
    def is_far(self):
        return self.distance_from_client_m is not None and self.distance_from_client_m > FAR_METRES


class VisitPhoto(models.Model):
    visit = models.ForeignKey(Visit, on_delete=models.CASCADE, related_name="photos")
    image = models.ImageField(upload_to="visits/%Y/%m/")
    taken_at = models.DateTimeField()
    lat = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    lng = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
