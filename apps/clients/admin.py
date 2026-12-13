from django.contrib import admin
from .models import Client, ClientContact
admin.site.register([Client, ClientContact])
