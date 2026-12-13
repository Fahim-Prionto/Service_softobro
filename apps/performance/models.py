from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class Target(models.Model):
    class Metric(models.TextChoices):
        VISITS = "VISITS", _("Completed visits")
        NEW_CLIENTS = "NEW_CLIENTS", _("New clients")
        DEALS_WON = "DEALS_WON", _("Deals won")
        REVENUE = "REVENUE", _("Revenue (BDT)")

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="targets")
    set_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    metric = models.CharField(max_length=12, choices=Metric.choices)
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    value = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "metric", "year", "month"], name="one_target_per_metric_month")]


class Sale(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", _("Waiting for approval")
        APPROVED = "APPROVED", _("Approved")
        REJECTED = "REJECTED", _("Rejected")

    client = models.ForeignKey("clients.Client", on_delete=models.PROTECT, related_name="sales")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sales")
    amount = models.DecimalField("Sale amount (BDT)", max_digits=14, decimal_places=2)
    collected_amount = models.DecimalField("Collected so far (BDT)", max_digits=14, decimal_places=2, default=0)
    sold_on = models.DateField()
    note = models.CharField(max_length=250, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                    on_delete=models.PROTECT, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    reject_reason = models.CharField(max_length=250, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-sold_on", "-id"]
        indexes = [models.Index(fields=["user", "status", "sold_on"])]


class CommissionSettings(models.Model):
    """One row, edited by the Super Admin."""
    class Basis(models.TextChoices):
        SALE = "SALE", _("Sale amount")
        COLLECTED = "COLLECTED", _("Amount collected")

    basis = models.CharField(max_length=10, choices=Basis.choices, default=Basis.SALE,
                             help_text="What commission and revenue targets are measured on.")
    override_div_sales_pct = models.DecimalField("Divisional Sales override %", max_digits=5, decimal_places=2, default=1)
    override_div_manager_pct = models.DecimalField("Divisional Manager override %", max_digits=5, decimal_places=2, default=0.5)

    @classmethod
    def load(cls):
        obj, created = cls.objects.get_or_create(pk=1)
        if created and not CommissionSlab.objects.exists():     # placeholder slabs; Super Admin can change them
            CommissionSlab.objects.bulk_create([CommissionSlab(achievement_from_pct=0, rate_pct=3),
                                                CommissionSlab(achievement_from_pct=100, rate_pct=5)])
        return obj


class CommissionSlab(models.Model):
    """Same slabs for every sales role. The highest slab reached sets the rate on the whole base."""
    achievement_from_pct = models.DecimalField("From target achievement %", max_digits=6, decimal_places=2, unique=True)
    rate_pct = models.DecimalField("Commission rate %", max_digits=5, decimal_places=2)

    class Meta:
        ordering = ["achievement_from_pct"]


class CommissionRecord(models.Model):
    class Status(models.TextChoices):
        CALCULATED = "CALCULATED", _("Calculated")
        PAID = "PAID", _("Paid")

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="commissions")
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    personal_base = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    revenue_target = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    achievement_pct = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    personal_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    personal_commission = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    team_base = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    override_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    override_commission = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    basis = models.CharField(max_length=10, default="SALE")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.CALCULATED)
    calculated_at = models.DateTimeField(auto_now=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    paid_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        ordering = ["-year", "-month"]
        constraints = [models.UniqueConstraint(fields=["user", "year", "month"], name="one_commission_per_month")]
