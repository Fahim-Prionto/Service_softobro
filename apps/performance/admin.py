from django.contrib import admin
from .models import CommissionRecord, CommissionSettings, Sale, Target
admin.site.register([Target, Sale, CommissionSettings, CommissionRecord])
