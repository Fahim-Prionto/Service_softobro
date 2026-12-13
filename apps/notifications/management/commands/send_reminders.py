from collections import defaultdict
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db.models import Count
from django.utils import timezone

from apps.followups.models import FollowUp
from apps.reports.models import DailyReport
from apps.visits.models import Visit
from apps.attendance.models import AttendanceRecord
from apps.notifications.services import notify


def _reminder_users(scope_user_id=None):
    users = get_user_model().objects.filter(is_active=True)
    if scope_user_id is None:
        return users
    scope_user = get_user_model().objects.get(pk=scope_user_id)
    return scope_user.visible_users().filter(is_active=True)


def send_daily_reminders(scope_user_id=None, today=None):
    today = today or timezone.localdate()
    yesterday = today - timedelta(days=1)
    users = _reminder_users(scope_user_id)
    user_map = {user.pk: user for user in users}
    user_ids = list(user_map)
    if not user_ids:
        return 0

    sent = 0
    due_groups = FollowUp.objects.filter(
        assigned_to_id__in=user_ids, status=FollowUp.Status.PENDING, due_date=today
    ).values("assigned_to_id").annotate(total=Count("id"))
    for row in due_groups:
        user = user_map[row["assigned_to_id"]]
        notify(user, "followup_due", "Follow-ups due today",
               f'You have {row["total"]} follow-up(s) due today.',
               "/followups/?tab=due", f"reminder:followup_due:{today}:{user.pk}")
        sent += 1

    overdue_groups = FollowUp.objects.filter(
        assigned_to_id__in=user_ids, status=FollowUp.Status.PENDING, due_date__lt=today
    ).values("assigned_to_id").annotate(total=Count("id"))
    for row in overdue_groups:
        user = user_map[row["assigned_to_id"]]
        notify(user, "followup_overdue", "Overdue follow-ups",
               f'You have {row["total"]} overdue follow-up(s).',
               "/followups/?tab=due", f"reminder:followup_overdue:{today}:{user.pk}")
        sent += 1

    attendance_ids = set()
    open_attendance_counts = defaultdict(int)
    day_attendance = AttendanceRecord.objects.filter(user_id__in=user_ids, date=yesterday)
    attendance_ids.update(day_attendance.values_list("user_id", flat=True).distinct())
    open_rows = AttendanceRecord.objects.filter(
        user_id__in=user_ids, date__lt=today, check_out_at__isnull=True,
    ).values("user_id").annotate(total=Count("id"))
    for row in open_rows:
        open_attendance_counts[row["user_id"]] = row["total"]

    visit_ids = set(Visit.objects.filter(
        user_id__in=user_ids, check_in_at__date=yesterday).values_list("user_id", flat=True).distinct())
    report_activity_ids = attendance_ids | visit_ids
    existing_reports = set(DailyReport.objects.filter(
        user_id__in=report_activity_ids, date=yesterday,
        status__in=(DailyReport.Status.SUBMITTED, DailyReport.Status.APPROVED),
    ).values_list("user_id", flat=True))
    missing_report_ids = report_activity_ids - existing_reports

    for user_id in missing_report_ids:
        user = user_map[user_id]
        notify(user, "missing_report", "Yesterday's report is missing",
               "Please submit your report for yesterday.",
               "/reports/", f"reminder:missing_report:{today}:{user.pk}")
        sent += 1

    for user_id in open_attendance_counts:
        user = user_map[user_id]
        notify(user, "checkout_forgotten", "Checkout was not recorded",
               f'You have {open_attendance_counts[user_id]} attendance record(s) from yesterday without checkout.',
               "/attendance/", f"reminder:checkout_forgotten:{today}:{user.pk}")
        sent += 1
    return sent


class Command(BaseCommand):
    help = "Send idempotent daily reminders for follow-ups, reports, and attendance checkout."

    def add_arguments(self, parser):
        parser.add_argument("--scope-user-id", type=int, help="Limit reminders to this user's visible users.")

    def handle(self, *args, **options):
        count = send_daily_reminders(scope_user_id=options["scope_user_id"])
        self.stdout.write(self.style.SUCCESS(f"Processed {count} reminder(s)."))
