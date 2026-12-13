from django.contrib import admin

from .models import AttendanceRecord, AttendanceSettings, LeaveRequest


class NoDeleteAdmin(admin.ModelAdmin):
    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AttendanceRecord)
class AttendanceRecordAdmin(NoDeleteAdmin):
    list_display = ("user", "date", "check_in_at", "check_out_at", "corrected_by")
    list_filter = ("date",)
    search_fields = ("user__username", "user__phone", "user__first_name", "user__last_name")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(AttendanceSettings)
class AttendanceSettingsAdmin(admin.ModelAdmin):
    list_display = ("work_start_time", "late_after_minutes", "updated_by", "updated_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(LeaveRequest)
class LeaveRequestAdmin(NoDeleteAdmin):
    list_display = ("user", "date_from", "date_to", "leave_type", "status", "reviewed_by")
    list_filter = ("status", "leave_type")
    search_fields = ("user__username", "user__phone", "user__first_name", "user__last_name")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
