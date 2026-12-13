from django.contrib import admin
from .models import CommissionRecord, CommissionSettings, CommissionSlab, Sale, Target
admin.site.register([Target, Sale, CommissionSettings, CommissionSlab, CommissionRecord])
