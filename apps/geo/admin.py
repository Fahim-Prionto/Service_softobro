from django.contrib import admin
from .models import District, Division, Upazila
admin.site.register([Division, District, Upazila])
