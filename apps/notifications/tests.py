from datetime import datetime, time, timedelta
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.attendance.models import AttendanceRecord
from apps.clients.models import Client
from apps.followups.models import FollowUp
from apps.geo.models import District, Division
from apps.reports.models import DailyReport
from .models import Notification
from .services import notify
from .sms import SMSBackendError, send_sms
from .management.commands.send_reminders import send_daily_reminders


class NotificationServiceTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="notify-user", password="unused", role="UPAZILA_SALES", phone="01700000001",
            sms_enabled=False)

    @patch("apps.notifications.sms.send_sms")
    @override_settings(SMS_NOTIFICATION_KINDS=("report_returned",))
    def test_notify_deduplicates_and_only_sends_eligible_sms(self, send_sms):
        first = notify(
            self.user, "report_returned", "Report returned", "Please update your report.",
            "/reports/", "report-returned:1")
        second = notify(
            self.user, "report_returned", "Changed title", "Changed body.",
            "/reports/", "report-returned:1")
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(Notification.objects.filter(user=self.user).count(), 1)
        send_sms.assert_not_called()

        self.user.sms_enabled = True
        notify(self.user, "report_returned", "Report returned", "Please update your report.", "/reports/")
        send_sms.assert_called_once_with("01700000001", "Report returned: Please update your report.")

    def test_unsafe_notification_link_is_discarded(self):
        notification = notify(self.user, "general", "Title", "Body", "javascript:alert(1)")
        self.assertEqual(notification.link, "")


class SMSBackendTests(TestCase):
    @override_settings(SMS_BACKEND="console", SMS_NOTIFICATION_KINDS=("followup_due",))
    def test_console_backend_logs_sms_without_credentials(self):
        user = get_user_model().objects.create_user(
            username="sms-user", password="unused", role="UPAZILA_SALES",
            phone="01700000009", sms_enabled=True)
        with self.assertLogs("apps.notifications.sms", level="INFO") as messages:
            notify(user, "followup_due", "Reminder", "You have a follow-up today.")
        output = "\n".join(messages.output)
        self.assertIn("Reminder: You have a follow-up today.", output)
        self.assertNotIn("api_password", output.lower())

    @override_settings(
        SMS_BACKEND="sslwireless",
        SMS_GATEWAY_URL="https://sms.example.test/send",
        SMS_API_USERNAME="test-user",
        SMS_API_PASSWORD="test-secret-token",
        SMS_SENDER_ID="test-sid",
        SMS_TIMEOUT=4,
    )
    @patch("apps.notifications.sms.urlopen")
    def test_sslwireless_uses_post_and_configured_timeout(self, urlopen):
        response = SimpleNamespace(status=200, read=lambda size=-1: b"SMS submitted successfully")
        urlopen.return_value.__enter__.return_value = response
        send_sms("01700000000", "Reminder")
        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_full_url(), "https://sms.example.test/send")
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 4)
        self.assertEqual(parse_qs(request.data.decode())["pass"], ["test-secret-token"])

    @override_settings(
        SMS_BACKEND="sslwireless",
        SMS_GATEWAY_URL="https://sms.example.test/send",
        SMS_API_USERNAME="test-user",
        SMS_API_PASSWORD="test-secret-token",
        SMS_SENDER_ID="test-sid",
    )
    @patch("apps.notifications.sms.urlopen", side_effect=OSError("test-secret-token"))
    def test_provider_errors_do_not_expose_secrets(self, urlopen):
        with self.assertRaises(SMSBackendError) as raised:
            send_sms("01700000000", "Reminder")
        self.assertNotIn("test-secret-token", str(raised.exception))


class NotificationViewTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.user = user_model.objects.create_user(
            username="viewer", password="unused", role="UPAZILA_SALES", phone="01700000002")
        self.other_user = user_model.objects.create_user(
            username="other-viewer", password="unused", role="UPAZILA_SALES", phone="01700000003")
        self.own_notification = Notification.objects.create(
            user=self.user, kind="general", title="Own", body="Own message")
        self.other_notification = Notification.objects.create(
            user=self.other_user, kind="general", title="Other", body="Other message")
        self.client.force_login(self.user)

    def test_list_only_shows_current_users_notifications(self):
        response = self.client.get(reverse("notifications:list"))
        self.assertContains(response, "Own")
        self.assertNotContains(response, "Other")

    def test_mark_read_cannot_change_another_users_notification(self):
        response = self.client.post(reverse("notifications:mark_read", args=[self.other_notification.pk]))
        self.assertEqual(response.status_code, 404)
        self.own_notification.refresh_from_db()
        self.assertIsNone(self.own_notification.read_at)

    def test_mark_all_read_updates_only_current_users_notifications(self):
        response = self.client.post(reverse("notifications:mark_all_read"))
        self.assertRedirects(response, reverse("notifications:list"))
        self.own_notification.refresh_from_db()
        self.other_notification.refresh_from_db()
        self.assertIsNotNone(self.own_notification.read_at)
        self.assertIsNone(self.other_notification.read_at)


class ReminderCommandTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.user = get_user_model().objects.create_user(
            username="reminder-user", password="unused", role="UPAZILA_SALES",
            phone="01700000010")
        self.quiet_user = get_user_model().objects.create_user(
            username="quiet-user", password="unused", role="UPAZILA_SALES",
            phone="01700000011")
        division = Division.objects.create(name_en="Dhaka", name_bn="ঢাকা", code="NOTIFDIV")
        district = District.objects.create(
            division=division, name_en="Gazipur", name_bn="গাজীপুর", code="NOTIFDST")
        client = Client.objects.create(
            name="Reminder Client", division=division, district=district, owner=self.user)
        FollowUp.objects.create(
            client=client, assigned_to=self.user, assigned_by=self.user, due_date=self.today)
        yesterday = self.today - timedelta(days=1)
        AttendanceRecord.objects.create(
            user=self.user, date=yesterday,
            check_in_at=timezone.make_aware(datetime.combine(yesterday, time(9, 0))),
            check_in_lat="23.810300", check_in_lng="90.412500", check_in_accuracy=10)
        DailyReport.objects.create(user=self.user, date=yesterday, status=DailyReport.Status.DRAFT)

    def test_reminders_are_idempotent_and_missing_report_needs_activity(self):
        first = send_daily_reminders(today=self.today)
        second = send_daily_reminders(today=self.today)
        self.assertEqual(first, 3)
        self.assertEqual(second, 3)
        self.assertEqual(Notification.objects.filter(user=self.user).count(), 3)
        self.assertCountEqual(
            Notification.objects.filter(user=self.user).values_list("kind", flat=True),
            ["followup_due", "missing_report", "checkout_forgotten"],
        )
        self.assertFalse(Notification.objects.filter(user=self.quiet_user).exists())
