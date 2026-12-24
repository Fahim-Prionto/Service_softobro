from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import DeletionRequest, User


@admin.register(User)
class AppUserAdmin(UserAdmin):
    list_display = ("username", "first_name", "role", "phone", "reports_to", "is_active")
    list_filter = ("role", "is_active")
    fieldsets = UserAdmin.fieldsets + (("Service", {"fields": (
        "role", "phone", "nid", "photo", "address", "joining_date",
        "reports_to", "division", "managed_divisions", "assigned_divisions",
        "district", "upazila", "assigned_upazilas",
        "must_change_password")}),)

    def save_model(self, request, obj, form, change):
        if not change:
            obj.must_change_password = True
        super().save_model(request, obj, form, change)


@admin.register(DeletionRequest)
class DeletionRequestAdmin(admin.ModelAdmin):
    list_display = ("target_label", "requester", "status", "reviewed_by", "created_at")
    list_filter = ("status",)
    readonly_fields = (
        "requester", "target_content_type", "target_object_id", "target_label",
        "reason", "status", "reviewed_by", "reviewed_at", "review_note", "created_at",
    )
