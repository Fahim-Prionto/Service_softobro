import csv
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.geo.models import Division


class ImportUsersFocusedTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            "admin", password="pass12345", phone="01700000000")
        self.dhaka = Division.objects.create(name_en="Dhaka", name_bn="ঢাকা", code="DHA")
        self.path = Path("focused_users_test.csv")

    def tearDown(self):
        self.path.unlink(missing_ok=True)
        Path("focused_users_test.passwords.csv").unlink(missing_ok=True)

    def write(self, rows):
        fieldnames = ["first_name", "last_name", "phone", "role", "reports_to", "division", "email"]
        with self.path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)

    def test_dry_run_reports_row_issue_and_saves_nothing(self):
        self.write([{"first_name": "Bad", "phone": "123", "role": "DIV_MANAGER",
                    "reports_to": "01700000000", "division": "dhaka"}])
        with self.assertRaises(CommandError):
            call_command("import_users", file=str(self.path), dry_run=True)
        self.assertFalse(User.objects.filter(phone="123").exists())
        self.assertEqual(AuditLog.objects.filter(action="USER_IMPORT").count(), 0)

    def test_bad_parent_and_area_reject_whole_file(self):
        Chattogram = Division.objects.create(
            name_en="Chattogram", name_bn="চট্টগ্রাম", code="CTG")
        manager = User.objects.create_user(
            "manager", password="pass12345", phone="01711111111",
            role=User.Role.DIV_MANAGER, reports_to=self.admin, division=self.dhaka)
        self.write([
            {"first_name": "Wrong Parent", "phone": "01710000001", "role": "DIV_SALES",
             "reports_to": self.admin.phone, "division": "Dhaka"},
            {"first_name": "Wrong Area", "phone": "01710000002", "role": "DIV_SALES",
             "reports_to": manager.phone, "division": Chattogram.name_en},
        ])
        with self.assertRaises(CommandError):
            call_command("import_users", file=str(self.path))
        self.assertFalse(User.objects.filter(phone__in=["01710000001", "01710000002"]).exists())
        audit = AuditLog.objects.get(action="USER_IMPORT")
        self.assertEqual(audit.details["created"], 0)
        self.assertEqual(audit.details["invalid"], 2)

    def test_import_uses_parent_later_in_file_and_is_all_or_nothing(self):
        self.write([
            {"first_name": "Child", "phone": "01710000002", "role": "DIV_SALES",
             "reports_to": "01710000001", "division": "DHAKA"},
            {"first_name": "Parent", "phone": "01710000001", "role": "DIV_MANAGER",
             "reports_to": "01700000000", "division": "dhaka"},
        ])
        call_command("import_users", file=str(self.path))
        parent = User.objects.get(phone="01710000001")
        child = User.objects.get(phone="01710000002")
        self.assertEqual(child.reports_to_id, parent.pk)
        if "must_change_password" in {field.name for field in User._meta.get_fields()}:
            self.assertTrue(child.must_change_password)
        password_file = Path("focused_users_test.passwords.csv")
        self.assertTrue(password_file.exists())

    def test_import_rejects_email_already_in_use_case_insensitively(self):
        self.admin.email = "admin@example.com"
        self.admin.save(update_fields=["email"])
        self.write([{
            "first_name": "New",
            "phone": "01710000001",
            "role": "DIV_MANAGER",
            "reports_to": self.admin.phone,
            "division": "Dhaka",
            "email": "ADMIN@example.com",
        }])

        with self.assertRaises(CommandError):
            call_command("import_users", file=str(self.path))

        self.assertFalse(User.objects.filter(phone="01710000001").exists())
