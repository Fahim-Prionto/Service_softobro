from datetime import datetime, time, timedelta
from calendar import monthrange
from io import BytesIO
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from apps.accounts.models import User
from apps.audit.models import AuditLog
from .models import AttendanceRecord, AttendanceSettings, LeaveRequest
from .services import attendance_for_users


class AttendanceWorkflowTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            "att-admin", password="AdminPass2026!", phone="01790000001")
        self.manager = User.objects.create_user(
            "att-manager", password="ManagerPass2026!", phone="01790000002",
            role=User.Role.DIV_MANAGER, reports_to=self.admin)
        self.sales = User.objects.create_user(
            "att-sales", password="SalesPass2026!", phone="01790000003",
            role=User.Role.DIV_SALES, reports_to=self.manager)
        self.member = User.objects.create_user(
            "att-member", password="MemberPass2026!", phone="01790000004",
            role=User.Role.UPAZILA_SALES, reports_to=self.sales)
        self.outsider = User.objects.create_user(
            "att-outsider", password="OutsiderPass2026!", phone="01790000005",
            role=User.Role.DIV_SALES, reports_to=self.admin)
        self.today = timezone.localdate()
        self.config = AttendanceSettings.load()
        self.client.force_login(self.member)

    @staticmethod
    def location(**extra):
        return {
            "lat": "23.810300", "lng": "90.412500", "accuracy": "22",
            **extra,
        }

    def test_check_in_requires_bangladesh_gps_and_uses_server_time(self):
        self.client.post(reverse("attendance_check_in"), self.location(lat="", lng=""))
        self.client.post(reverse("attendance_check_in"), self.location(lat="51.500000", lng="-0.120000"))
        self.assertEqual(AttendanceRecord.objects.count(), 0)

        server_time = timezone.make_aware(datetime.combine(self.today, time(10, 5)))
        with patch("apps.attendance.views.timezone.now", return_value=server_time):
            self.client.post(reverse("attendance_check_in"), self.location(check_in_at="2000-01-01T00:00"))
        record = AttendanceRecord.objects.get()
        self.assertEqual(record.check_in_at, server_time)
        self.assertEqual(record.check_in_accuracy, 22)
        self.assertFalse(AuditLog.objects.filter(action="ATTENDANCE_CHECK_IN").exists())

    def test_one_record_per_day_and_checkout_requires_location_and_uses_server_time(self):
        check_in_time = timezone.make_aware(datetime.combine(self.today, time(9, 5)))
        with patch("apps.attendance.views.timezone.now", return_value=check_in_time):
            self.client.post(reverse("attendance_check_in"), self.location())
            self.client.post(reverse("attendance_check_in"), self.location())
        self.assertEqual(AttendanceRecord.objects.filter(user=self.member, date=self.today).count(), 1)
        record = AttendanceRecord.objects.get()

        self.assertEqual(self.client.get(reverse("attendance_check_out", args=[record.pk])).status_code, 200)
        self.client.post(reverse("attendance_check_out", args=[record.pk]), {})
        record.refresh_from_db()
        self.assertIsNone(record.check_out_at)

        server_time = timezone.make_aware(datetime.combine(self.today, time(17, 15)))
        with patch("apps.attendance.views.timezone.now", return_value=server_time):
            self.client.post(
                reverse("attendance_check_out", args=[record.pk]),
                self.location(check_out_at="2000-01-01T00:00"),
            )
        record.refresh_from_db()
        self.assertEqual(record.check_out_at, server_time)
        self.assertEqual(record.check_out_accuracy, 22)
        self.client.post(reverse("attendance_check_out", args=[record.pk]), self.location())
        record.refresh_from_db()
        self.assertEqual(record.check_out_at, server_time)

    def test_visibility_404_and_only_owner_can_check_out(self):
        record = AttendanceRecord.objects.create(
            user=self.member, date=self.today, check_in_at=timezone.now(),
            check_in_lat="23.810300", check_in_lng="90.412500", check_in_accuracy=10)
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(reverse("attendance_detail", args=[record.pk])).status_code, 404)
        self.client.force_login(self.sales)
        self.assertEqual(self.client.get(reverse("attendance_detail", args=[record.pk])).status_code, 200)
        self.assertEqual(self.client.post(
            reverse("attendance_check_out", args=[record.pk]), self.location()).status_code, 403)

    def test_attendance_detail_maps_check_in_and_check_out_locations(self):
        record = AttendanceRecord.objects.create(
            user=self.member, date=self.today, check_in_at=timezone.now(),
            check_in_lat="23.810300", check_in_lng="90.412500", check_in_accuracy=10,
            check_out_at=timezone.now() + timedelta(hours=8),
            check_out_lat="23.820000", check_out_lng="90.420000", check_out_accuracy=15)
        response = self.client.get(reverse("attendance_detail", args=[record.pk]))

        self.assertContains(response, 'id="attendance-map"')
        self.assertContains(response, 'data-check-in-lat="23.810300"')
        self.assertContains(response, 'data-check-out-lat="23.820000"')
        self.assertContains(response, "Recorded GPS locations")
        self.assertContains(response, "attendance-map.js")
        records = self.client.get(reverse("attendance_list"), {"date": self.today.isoformat()})
        self.assertContains(records, "View GPS")

    def test_manager_correction_requires_reason_and_logs_before_after(self):
        check_in = timezone.make_aware(datetime.combine(self.today, time(9, 0)))
        record = AttendanceRecord.objects.create(
            user=self.member, date=self.today, check_in_at=check_in,
            check_in_lat="23.810300", check_in_lng="90.412500", check_in_accuracy=10)
        url = reverse("attendance_correct", args=[record.pk])
        self.client.force_login(self.sales)
        self.assertEqual(self.client.post(url, {
            "check_in_at": "2026-12-12T09:30", "check_out_at": "", "reason": "  ",
        }).status_code, 200)
        self.assertFalse(AuditLog.objects.filter(action="ATTENDANCE_CORRECT").exists())

        response = self.client.post(url, {
            "check_in_at": f"{self.today.isoformat()}T09:30", "check_out_at": "",
            "reason": "Verified with the team lead",
        })
        self.assertEqual(response.status_code, 302, response.context["form"].errors if response.context else "")
        record.refresh_from_db()
        self.assertEqual(timezone.localtime(record.check_in_at).time(), time(9, 30))
        self.assertEqual(record.corrected_by, self.sales)
        audit = AuditLog.objects.get(action="ATTENDANCE_CORRECT")
        self.assertEqual(audit.details["reason"], "Verified with the team lead")
        self.assertIn("before", audit.details)
        self.assertIn("after", audit.details)

    def test_owner_cannot_correct_and_unrelated_manager_gets_404(self):
        record = AttendanceRecord.objects.create(
            user=self.member, date=self.today, check_in_at=timezone.now(),
            check_in_lat="23.810300", check_in_lng="90.412500", check_in_accuracy=10)
        url = reverse("attendance_correct", args=[record.pk])
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_late_absent_and_approved_leave_classification(self):
        self.config.work_start_time = time(9, 0)
        self.config.late_after_minutes = 15
        self.config.save()
        on_time = timezone.make_aware(datetime.combine(self.today, time(9, 15)))
        late_time = timezone.make_aware(datetime.combine(self.today, time(9, 16)))
        on_time_user = User.objects.create_user(
            "on-time", password="MemberPass2026!", phone="01790000006",
            role=User.Role.UPAZILA_SALES, reports_to=self.sales)
        late_user = User.objects.create_user(
            "late-user", password="MemberPass2026!", phone="01790000007",
            role=User.Role.UPAZILA_SALES, reports_to=self.sales)
        leave_user = User.objects.create_user(
            "leave-user", password="MemberPass2026!", phone="01790000008",
            role=User.Role.UPAZILA_SALES, reports_to=self.sales)
        AttendanceRecord.objects.create(
            user=on_time_user, date=self.today, check_in_at=on_time,
            check_in_lat="23.810300", check_in_lng="90.412500", check_in_accuracy=10)
        AttendanceRecord.objects.create(
            user=late_user, date=self.today, check_in_at=late_time,
            check_in_lat="23.810300", check_in_lng="90.412500", check_in_accuracy=10)
        LeaveRequest.objects.create(
            user=leave_user, date_from=self.today, date_to=self.today,
            leave_type=LeaveRequest.LeaveType.SICK, reason="Sick", status=LeaveRequest.Status.APPROVED)

        statuses = attendance_for_users(
            [on_time_user.pk, late_user.pk, leave_user.pk, self.outsider.pk], self.today)
        self.assertEqual(statuses[on_time_user.pk]["status"], "Present")
        self.assertEqual(statuses[late_user.pk]["status"], "Late")
        self.assertEqual(statuses[leave_user.pk]["status"], "Leave")
        self.assertEqual(statuses[self.outsider.pk]["status"], "Absent")

    def test_leave_request_review_and_rejection_reason(self):
        self.client.post(reverse("leave_request"), {
            "date_from": self.today.isoformat(), "date_to": self.today.isoformat(),
            "leave_type": "CASUAL", "reason": "Family matter",
        })
        leave = LeaveRequest.objects.get(user=self.member)
        review_url = reverse("leave_review", args=[leave.pk])
        self.client.force_login(self.sales)
        self.client.post(review_url, {"action": "reject", "review_note": ""})
        leave.refresh_from_db()
        self.assertEqual(leave.status, LeaveRequest.Status.PENDING)
        self.client.post(review_url, {"action": "approve", "review_note": ""})
        leave.refresh_from_db()
        self.assertEqual(leave.status, LeaveRequest.Status.APPROVED)
        self.assertEqual(leave.reviewed_by, self.sales)
        self.assertTrue(AuditLog.objects.filter(action="LEAVE_APPROVE", target_id=str(leave.pk)).exists())
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.post(review_url, {"action": "approve"}).status_code, 404)

    def test_dashboard_and_team_board_show_attendance(self):
        AttendanceRecord.objects.create(
            user=self.member, date=self.today, check_in_at=timezone.now(),
            check_in_lat="23.810300", check_in_lng="90.412500", check_in_accuracy=10)
        self.client.force_login(self.member)
        self.assertContains(self.client.get(reverse("dashboard")), "Attendance today")
        self.client.force_login(self.sales)
        self.assertContains(self.client.get(reverse("report_team")), "Attendance")

    def test_report_pages_show_attendance_but_do_not_require_it_for_submission(self):
        from apps.reports.models import DailyReport

        report = DailyReport.objects.create(user=self.member, date=self.today)
        self.client.force_login(self.member)
        edit = self.client.get(reverse("report_edit", args=[self.today.isoformat()]))
        self.assertContains(edit, "Attendance")
        self.assertContains(edit, "Absent")
        response = self.client.post(reverse("report_edit", args=[self.today.isoformat()]), {
            "summary": "Completed calls and planning.",
            "calls_made": "3",
            "other_work": "",
            "action": "submit",
        })
        self.assertEqual(response.status_code, 302)
        report.refresh_from_db()
        self.assertEqual(report.status, DailyReport.Status.SUBMITTED)
        self.assertContains(self.client.get(reverse("report_detail", args=[report.pk])), "Attendance")

    def test_visit_map_attendance_toggle_obeys_team_scope(self):
        record = AttendanceRecord.objects.create(
            user=self.member, date=self.today, check_in_at=timezone.now(),
            check_in_lat="23.810300", check_in_lng="90.412500", check_in_accuracy=10)
        self.client.force_login(self.sales)
        url = reverse("visit_map_data")
        params = {"from": self.today.isoformat(), "to": self.today.isoformat(), "attendance": "1"}
        response = self.client.get(url, params)
        self.assertEqual(response.json()["attendance_points"][0]["u"], record.user_id)
        self.client.force_login(self.outsider)
        response = self.client.get(url, params)
        self.assertEqual(response.json()["attendance_points"], [])

    def test_language_switch_persists_to_session_and_profile(self):
        self.client.force_login(self.manager)
        response = self.client.post(reverse("language_switch"), {
            "language": "bn", "next": "/profile/",
        })
        self.assertRedirects(response, "/profile/")
        self.manager.refresh_from_db()
        self.assertEqual(self.manager.language, "bn")
        self.assertEqual(self.client.session["django_language"], "bn")
        response = self.client.get("/profile/")
        self.assertContains(response, '<html lang="bn">', html=False)

    def test_monthly_export_has_two_sheets_and_obeys_team_scope(self):
        AttendanceRecord.objects.create(
            user=self.member, date=self.today, check_in_at=timezone.now(),
            check_in_lat="23.810300", check_in_lng="90.412500", check_in_accuracy=10)
        self.client.force_login(self.sales)
        response = self.client.get(reverse("attendance_monthly_export"), {
            "ym": f"{self.today.year:04d}-{self.today.month:02d}",
        })
        workbook = load_workbook(BytesIO(response.content), read_only=True)
        self.assertEqual(workbook.sheetnames, [
            f"attendance-{self.today.year:04d}-{self.today.month:02d}", "Summary",
        ])
        rows = list(workbook.worksheets[0].values)
        names = {row[1] for row in rows[1:]}
        self.assertIn(self.member.display_name, names)
        self.assertNotIn(self.outsider.display_name, names)
        expected_days = monthrange(self.today.year, self.today.month)[1]
        self.assertEqual(len(rows), 1 + expected_days * self.sales.visible_users().count())
