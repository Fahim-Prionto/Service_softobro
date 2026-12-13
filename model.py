"""
Core models for the Service Management System (Bangladesh).
Split into apps: geo, accounts, clients, visits, targets.
Shown in one file for review. Postgres is assumed.
"""
from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models


# ---------------------------------------------------------------- geo app
class Division(models.Model):
    name_en = models.CharField(max_length=60)
    name_bn = models.CharField(max_length=60)
    code = models.CharField(max_length=5, unique=True)

    def __str__(self):
        return self.name_en


class District(models.Model):
    division = models.ForeignKey(Division, on_delete=models.PROTECT, related_name="districts")
    name_en = models.CharField(max_length=60)
    name_bn = models.CharField(max_length=60)
    code = models.CharField(max_length=5, unique=True)

    def __str__(self):
        return self.name_en


class Upazila(models.Model):
    district = models.ForeignKey(District, on_delete=models.PROTECT, related_name="upazilas")
    name_en = models.CharField(max_length=60)
    name_bn = models.CharField(max_length=60)
    code = models.CharField(max_length=8, unique=True)

    def __str__(self):
        return self.name_en


# ----------------------------------------------------------- accounts app
class User(AbstractUser):
    class Role(models.TextChoices):
        SUPER_ADMIN = "SUPER_ADMIN", "Super Admin"
        DIV_MANAGER = "DIV_MANAGER", "Divisional Manager"
        DIV_SALES = "DIV_SALES", "Divisional Sales"
        DISTRICT_SALES = "DISTRICT_SALES", "District Sales"
        UPAZILA_SALES = "UPAZILA_SALES", "Upazila Sales"

    # Who may sit directly under whom (enforced in clean()/serializers)
    ALLOWED_PARENT = {
        Role.DIV_MANAGER: [Role.SUPER_ADMIN],
        Role.DIV_SALES: [Role.DIV_MANAGER],
        Role.DISTRICT_SALES: [Role.DIV_SALES],
        Role.UPAZILA_SALES: [Role.DIV_SALES],  # reports directly to Divisional Sales
    }

    role = models.CharField(max_length=20, choices=Role.choices)
    phone = models.CharField(max_length=15, unique=True)
    nid = models.CharField(max_length=20, blank=True)
    photo = models.ImageField(upload_to="profiles/", blank=True)
    address = models.TextField(blank=True)
    joining_date = models.DateField(null=True, blank=True)

    reports_to = models.ForeignKey("self", null=True, blank=True,
                                   on_delete=models.PROTECT, related_name="team")
    # Materialized path, e.g. "1/4/9/" -> fast "everyone under me" queries
    # with path__startswith, important with ~2000 users and many reports.
    path = models.CharField(max_length=255, db_index=True, editable=False, default="")

    division = models.ForeignKey(Division, null=True, blank=True, on_delete=models.PROTECT)
    district = models.ForeignKey(District, null=True, blank=True, on_delete=models.PROTECT)
    upazila = models.ForeignKey(Upazila, null=True, blank=True, on_delete=models.PROTECT)

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        new_path = (self.reports_to.path if self.reports_to else "") + f"{self.pk}/"
        if new_path != self.path:
            self.path = new_path
            super().save(update_fields=["path"])

    def subordinates(self):
        """Everyone below this user (not including self)."""
        return User.objects.filter(path__startswith=self.path).exclude(pk=self.pk)

    def visible_users(self):
        """Self + everyone below. Super Admin sees all."""
        if self.role == self.Role.SUPER_ADMIN:
            return User.objects.all()
        return User.objects.filter(path__startswith=self.path)


def scope_queryset(qs, user, field="user"):
    """Reusable permission filter: records owned by me or my team."""
    if user.role == User.Role.SUPER_ADMIN:
        return qs
    return qs.filter(**{f"{field}__path__startswith": user.path})


# ------------------------------------------------------------ clients app
class Client(models.Model):
    class Status(models.TextChoices):
        NEW = "NEW", "New"
        CONTACTED = "CONTACTED", "Contacted"
        DEMO = "DEMO", "Demo"
        NEGOTIATION = "NEGOTIATION", "Negotiation"
        WON = "WON", "Won"
        LOST = "LOST", "Lost"

    name = models.CharField(max_length=150)
    client_type = models.CharField(max_length=50, blank=True)
    phone = models.CharField(max_length=15, blank=True)
    address = models.TextField(blank=True)
    division = models.ForeignKey(Division, on_delete=models.PROTECT)
    district = models.ForeignKey(District, on_delete=models.PROTECT)
    upazila = models.ForeignKey(Upazila, null=True, blank=True, on_delete=models.PROTECT)
    service_interest = models.CharField(max_length=150, blank=True)
    status = models.CharField(max_length=15, choices=Status.choices, default=Status.NEW)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                              related_name="clients")
    created_at = models.DateTimeField(auto_now_add=True)


class ClientContact(models.Model):
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="contacts")
    name = models.CharField(max_length=100)
    designation = models.CharField(max_length=80, blank=True)
    phone = models.CharField(max_length=15)
    email = models.EmailField(blank=True)


# ------------------------------------------------------------ visits app
class Visit(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                             related_name="visits")
    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name="visits")
    purpose = models.CharField(max_length=200)

    check_in_at = models.DateTimeField()
    check_in_lat = models.DecimalField(max_digits=9, decimal_places=6)
    check_in_lng = models.DecimalField(max_digits=9, decimal_places=6)
    check_out_at = models.DateTimeField(null=True, blank=True)
    check_out_lat = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    check_out_lng = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)

    met_person_name = models.CharField(max_length=100)
    met_person_designation = models.CharField(max_length=80, blank=True)
    met_person_phone = models.CharField(max_length=15)

    notes = models.TextField(blank=True)
    outcome = models.CharField(max_length=200, blank=True)
    next_action = models.CharField(max_length=200, blank=True)
    next_followup_date = models.DateField(null=True, blank=True)
    # Sales staff cannot delete visits; corrections are logged with a reason
    correction_reason = models.TextField(blank=True)

    class Meta:
        indexes = [models.Index(fields=["user", "check_in_at"])]


class VisitPhoto(models.Model):
    visit = models.ForeignKey(Visit, on_delete=models.CASCADE, related_name="photos")
    image = models.ImageField(upload_to="visits/%Y/%m/")
    taken_at = models.DateTimeField()
    lat = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    lng = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)


class FollowUp(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        DONE = "DONE", "Done"
        MISSED = "MISSED", "Missed"

    visit = models.ForeignKey(Visit, null=True, blank=True, on_delete=models.SET_NULL)
    client = models.ForeignKey(Client, on_delete=models.CASCADE)
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                    related_name="followups")
    assigned_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                    related_name="+")
    due_date = models.DateField()
    note = models.CharField(max_length=250, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)


class DailyReport(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        SUBMITTED = "SUBMITTED", "Submitted"
        APPROVED = "APPROVED", "Approved"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                             related_name="reports")
    date = models.DateField()
    summary = models.TextField(blank=True)       # calls, office work, travel
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    submitted_at = models.DateTimeField(null=True, blank=True)
    manager_comment = models.TextField(blank=True)

    class Meta:
        unique_together = ("user", "date")


# ----------------------------------------------------------- targets app
class Target(models.Model):
    class Metric(models.TextChoices):
        VISITS = "VISITS", "Visits"
        NEW_CLIENTS = "NEW_CLIENTS", "New clients"
        DEALS_WON = "DEALS_WON", "Deals won"
        REVENUE = "REVENUE", "Revenue (BDT)"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name="targets")
    set_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                               related_name="+")
    metric = models.CharField(max_length=15, choices=Metric.choices)
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    target_value = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        unique_together = ("user", "metric", "year", "month")


class Sale(models.Model):
    """A won deal. Commission is calculated from this."""
    client = models.ForeignKey(Client, on_delete=models.PROTECT)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                             related_name="sales")
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    sold_on = models.DateField()
    approved = models.BooleanField(default=False)


class CommissionRule(models.Model):
    """Slab based: e.g. role X earns 3% up to 100% of target, 5% above."""
    role = models.CharField(max_length=20, choices=User.Role.choices)
    achievement_from_pct = models.DecimalField(max_digits=6, decimal_places=2)  # 0, 100, 120
    rate_pct = models.DecimalField(max_digits=5, decimal_places=2)
    # Optional override-commission for managers on their team's sales
    is_team_override = models.BooleanField(default=False)
    active = models.BooleanField(default=True)


class CommissionRecord(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                             related_name="commissions")
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    sales_total = models.DecimalField(max_digits=14, decimal_places=2)
    achievement_pct = models.DecimalField(max_digits=6, decimal_places=2)
    commission_amount = models.DecimalField(max_digits=14, decimal_places=2)
    is_paid = models.BooleanField(default=False)

    class Meta:
        unique_together = ("user", "year", "month")