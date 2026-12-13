import csv
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.clients.models import Client
from apps.geo.models import Division, District, Upazila


class ImportClientsFocusedTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            "01700000001", password="pass12345", phone="01700000001",
            role="DIV_SALES")
        self.dhaka = Division.objects.create(name_en="Dhaka", name_bn="ঢাকা", code="DHA")
        self.gazipur = District.objects.create(
            division=self.dhaka, name_en="Gazipur", name_bn="গাজীপুর", code="GAZ")
        self.kaliganj = Upazila.objects.create(
            district=self.gazipur, name_en="Kaliganj", name_bn="কালীগঞ্জ", code="KAL")
        self.path = Path("focused_clients_test.csv")

    def tearDown(self):
        self.path.unlink(missing_ok=True)

    def write(self, rows):
        fields = ["name", "client_type", "phone", "address", "division",
                  "district", "upazila", "service_interest", "status", "owner_phone"]
        with self.path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)

    def test_location_constraints_and_owner_phone(self):
        self.write([{
            "name": "Valid", "client_type": "BUSINESS", "phone": "01700000099",
            "address": "X", "division": "dhaka", "district": "GAZIPUR",
            "upazila": "kaliganj", "service_interest": "Internet",
            "status": "NEW", "owner_phone": "01700000001",
        }])
        call_command("import_clients", file=str(self.path))
        client = Client.objects.get(name="Valid")
        self.assertEqual(client.owner, self.owner)
        self.assertEqual(client.upazila, self.kaliganj)
        self.assertEqual(AuditLog.objects.filter(action="CLIENT_IMPORT").count(), 1)

    def test_invalid_location_rolls_back_and_is_dry_run_safe(self):
        self.write([{
            "name": "Bad", "division": "Dhaka", "district": "Gazipur",
            "upazila": "", "owner_phone": "01700000001",
        }, {
            "name": "Bad2", "division": "Dhaka", "district": "Wrong",
            "upazila": "", "owner_phone": "01700000001",
        }])
        with self.assertRaises(CommandError):
            call_command("import_clients", file=str(self.path), dry_run=True)
        self.assertFalse(Client.objects.exists())
        self.assertEqual(AuditLog.objects.filter(action="CLIENT_IMPORT").count(), 0)

    def test_real_import_is_all_or_nothing(self):
        self.write([{
            "name": "Valid", "division": "Dhaka", "district": "Gazipur",
            "upazila": "Kaliganj", "owner_phone": self.owner.phone,
        }, {
            "name": "Invalid", "division": "Dhaka", "district": "Missing",
            "owner_phone": self.owner.phone,
        }])
        with self.assertRaises(CommandError):
            call_command("import_clients", file=str(self.path))
        self.assertFalse(Client.objects.exists())
        audit = AuditLog.objects.get(action="CLIENT_IMPORT")
        self.assertEqual(audit.details["created"], 0)
        self.assertEqual(audit.details["invalid"], 1)
