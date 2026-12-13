from django.db import models
from django.utils.translation import get_language


def _localized_name(obj):
    return obj.name_bn if get_language().startswith("bn") else obj.name_en


class Division(models.Model):
    name_en = models.CharField(max_length=60)
    name_bn = models.CharField(max_length=60)
    code = models.CharField(max_length=8, unique=True)
    class Meta:
        ordering = ["name_en"]
    def __str__(self):
        return _localized_name(self)


class District(models.Model):
    division = models.ForeignKey(Division, on_delete=models.PROTECT, related_name="districts")
    name_en = models.CharField(max_length=60)
    name_bn = models.CharField(max_length=60)
    code = models.CharField(max_length=8, unique=True)
    class Meta:
        ordering = ["name_en"]
    def __str__(self):
        return _localized_name(self)


class Upazila(models.Model):
    district = models.ForeignKey(District, on_delete=models.PROTECT, related_name="upazilas")
    name_en = models.CharField(max_length=60)
    name_bn = models.CharField(max_length=60)
    code = models.CharField(max_length=8, unique=True)
    class Meta:
        ordering = ["name_en"]
    def __str__(self):
        return _localized_name(self)
