from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import User


@admin.register(User)
class AppUserAdmin(UserAdmin):
    list_display = ("username", "first_name", "role", "phone", "reports_to", "is_active")
    list_filter = ("role", "is_active")
    fieldsets = UserAdmin.fieldsets + (("Service", {"fields": (
        "role", "phone", "nid", "photo", "address", "joining_date",
        "reports_to", "division", "managed_divisions", "district", "upazila", "assigned_upazilas",
        "must_change_password")}),)

    def save_model(self, request, obj, form, change):
        if not change:
            obj.must_change_password = True
        super().save_model(request, obj, form, change)
