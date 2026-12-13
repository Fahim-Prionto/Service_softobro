from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class Client(models.Model):
    class Type(models.TextChoices):
        BUSINESS = "BUSINESS", _("Business / company")
        SHOP = "SHOP", _("Shop / retail")
        INDIVIDUAL = "INDIVIDUAL", _("Individual")
        GOVT = "GOVT", _("Government")
        NGO = "NGO", _("NGO / school / hospital")
        OTHER = "OTHER", _("Other")

    class Status(models.TextChoices):
        NEW = "NEW", _("New")
        CONTACTED = "CONTACTED", _("Contacted")
        DEMO = "DEMO", _("Demo")
        NEGOTIATION = "NEGOTIATION", _("Negotiation")
        WON = "WON", _("Won")
        LOST = "LOST", _("Lost")

    name = models.CharField(max_length=150)
    client_type = models.CharField(max_length=12, choices=Type.choices, default=Type.BUSINESS)
    phone = models.CharField(max_length=20, blank=True)
    address = models.TextField(blank=True)
    division = models.ForeignKey("geo.Division", on_delete=models.PROTECT)
    district = models.ForeignKey("geo.District", on_delete=models.PROTECT)
    upazila = models.ForeignKey("geo.Upazila", null=True, blank=True, on_delete=models.PROTECT)
    service_interest = models.CharField(max_length=150, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.NEW)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="clients")
    # Set from the first visit check-in; later visits are compared against it.
    lat = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    lng = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def area_display(self):
        return ", ".join(str(p) for p in (self.upazila, self.district, self.division) if p)


class ClientContact(models.Model):
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="contacts")
    name = models.CharField(max_length=100)
    designation = models.CharField(max_length=80, blank=True)
    phone = models.CharField(max_length=20)
    email = models.EmailField(blank=True)

    def __str__(self):
        return self.name
