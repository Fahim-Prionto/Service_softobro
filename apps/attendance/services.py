from datetime import datetime, timedelta

from django.utils import timezone

from .models import AttendanceRecord, AttendanceSettings, LeaveRequest


def attendance_for_users(user_ids, day):
    user_ids = list(user_ids)
    records = {
        record.user_id: record
        for record in AttendanceRecord.objects.filter(user_id__in=user_ids, date=day)
    }
    leave_ids = set(LeaveRequest.objects.filter(
        user_id__in=user_ids,
        status=LeaveRequest.Status.APPROVED,
        date_from__lte=day,
        date_to__gte=day,
    ).values_list("user_id", flat=True))
    config = AttendanceSettings.load()
    cutoff = timezone.make_aware(datetime.combine(day, config.work_start_time)
                                 + timedelta(minutes=config.late_after_minutes))
    result = {}
    for user_id in user_ids:
        record = records.get(user_id)
        if record:
            is_late = timezone.localtime(record.check_in_at) > cutoff
            status = "Late" if is_late else "Present"
        elif user_id in leave_ids:
            is_late, status = False, "Leave"
        else:
            is_late, status = False, "Absent"
        result[user_id] = {
            "record": record,
            "status": status,
            "late": is_late,
            "hours_worked": record.hours_worked if record else None,
        }
    return result
