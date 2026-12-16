import csv
import re
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.models import User
from apps.audit.services import log
from apps.clients.models import Client
from apps.geo.models import Division, District, Upazila


PHONE_RE = re.compile(r"(?:\+?88)?(01[3-9]\d{8})")


def normalize_phone(value):
    cleaned = re.sub(r"[\s-]", "", str(value or "").strip())
    match = PHONE_RE.fullmatch(cleaned)
    return match.group(1) if match else None


def read_rows(path):
    path = Path(path)
    if not path.exists():
        raise CommandError(f"File does not exist: {path}")
    suffix = path.suffix.lower()
    if suffix == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames:
                raise CommandError("The CSV file has no header row.")
            return [dict(row) for row in reader]
    if suffix == ".xlsx":
        try:
            from openpyxl import load_workbook
        except ImportError:
            raise CommandError("openpyxl is required to import XLSX files.")
        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            rows = list(workbook.active.iter_rows(values_only=True))
            if not rows:
                return []
            headers = [str(v).strip() if v is not None else "" for v in rows[0]]
            return [dict(zip(headers, row)) for row in rows[1:] if any(v is not None for v in row)]
        finally:
            workbook.close()
    raise CommandError("Only .csv and .xlsx files are supported.")


def first(row, *names):
    lowered = {str(k).strip().lower(): v for k, v in row.items() if k is not None}
    for name in names:
        if name.lower() in lowered:
            return lowered[name.lower()]
    return ""


def text(value):
    return "" if value is None else str(value).strip()


def geo_map(queryset):
    result = {}
    for obj in queryset:
        for value in (obj.name_en, obj.name_bn, obj.code):
            if value:
                result[str(value).strip().casefold()] = obj
    return result


def choice_value(choices, value):
    value = text(value).strip().casefold()
    for choice in choices:
        if isinstance(choice, (tuple, list)):
            choice_value_item, choice_label = choice
        else:
            choice_value_item, choice_label = choice.value, choice.label
        if value in (str(choice_value_item).casefold(), str(choice_label).casefold(),
                     str(choice_label).replace("/", " ").casefold()):
            return choice_value_item
    return None


class Command(BaseCommand):
    help = "Import clients from a CSV or XLSX file."

    def add_arguments(self, parser):
        parser.add_argument("--file", required=True, help="Path to .csv or .xlsx")
        parser.add_argument("--dry-run", action="store_true", help="Validate only")

    def handle(self, *args, **options):
        rows = read_rows(options["file"])
        if not rows:
            raise CommandError("The import file contains no data rows.")
        dry_run = options["dry_run"]
        issues = []
        planned = []

        division_map = geo_map(Division.objects.all())
        district_map = geo_map(District.objects.select_related("division").all())
        upazila_map = geo_map(Upazila.objects.select_related("district").all())

        for index, row in enumerate(rows, start=2):
            errors = []
            name = text(first(row, "name", "client_name"))
            division_value = text(first(row, "division"))
            district_value = text(first(row, "district"))
            upazila_value = text(first(row, "upazila"))
            owner_value = text(first(row, "owner_phone", "owner", "phone_owner"))

            if not name:
                errors.append("name is required")

            division = division_map.get(division_value.casefold()) if division_value else None
            district = district_map.get(district_value.casefold()) if district_value else None
            upazila = upazila_map.get(upazila_value.casefold()) if upazila_value else None
            if not division_value:
                errors.append("division is required")
            elif division is None:
                errors.append("division not found")
            if not district_value:
                errors.append("district is required")
            elif district is None:
                errors.append("district not found")
            if district and division and district.division_id != division.id:
                errors.append("district is not in the chosen division")
            if upazila_value:
                if upazila is None:
                    errors.append("upazila not found")
                elif district and upazila.district_id != district.id:
                    errors.append("upazila is not in the chosen district")

            owner = None
            if not owner_value:
                errors.append("owner_phone is required")
            else:
                owner_phone = normalize_phone(owner_value)
                owner = (User.objects.filter(phone=owner_phone).first()
                         if owner_phone else None)
                if owner is None:
                    owner = User.objects.filter(username__iexact=owner_value).first()
                if owner is None:
                    errors.append("owner not found")
                elif not owner.is_active:
                    errors.append("owner account is inactive")
                elif division:
                    if owner.role == User.Role.DIV_MANAGER:
                        owns_division = owner.divisions_managed().filter(pk=division.pk).exists()
                    else:
                        owns_division = not owner.division_id or owner.division_id == division.pk
                    if not owns_division:
                        errors.append("client area must be inside the owner's divisions")

            client_type_value = text(first(row, "client_type", "type"))
            status_value = text(first(row, "status"))
            client_type = choice_value(Client.Type.choices, client_type_value)
            status = choice_value(Client.Status.choices, status_value)
            if client_type_value and client_type is None:
                errors.append("invalid client_type")
                client_type = Client.Type.BUSINESS
            elif not client_type:
                client_type = Client.Type.BUSINESS
            if status_value and status is None:
                errors.append("invalid status")
                status = Client.Status.NEW
            elif not status:
                status = Client.Status.NEW

            phone_value = text(first(row, "phone"))
            if phone_value:
                cleaned_phone = re.sub(r"[\s-]", "", phone_value)
                if not re.fullmatch(r"[0-9+\-\s]{6,16}", cleaned_phone):
                    errors.append("invalid phone")

            item = {
                "index": index, "name": name, "client_type": client_type, "phone": phone_value,
                "address": text(first(row, "address")), "division": division,
                "district": district, "upazila": upazila,
                "service_interest": text(first(row, "service_interest", "interested_in")),
                "status": status, "owner": owner,
            }
            planned.append(item)
            if errors:
                issues.append(f"Row {index}: " + "; ".join(dict.fromkeys(errors)))

        if issues:
            if not dry_run:
                log(None, "CLIENT_IMPORT", summary="Rejected client import",
                    dry_run=False, total=len(rows), created=0, invalid=len(issues),
                    row_errors=issues)
            self.stderr.write("Row | Problems")
            self.stderr.write("----+---------")
            for issue in issues:
                self.stderr.write(issue.replace(": ", " | ", 1))
            raise CommandError(f"Validation failed with {len(issues)} row issue(s)")

        if dry_run:
            self.stdout.write(f"Dry-run valid: {len(rows)} client(s) would be created.")
            return

        try:
            with transaction.atomic():
                for item in planned:
                    Client.objects.create(
                        name=item["name"], client_type=item["client_type"], phone=item["phone"],
                        address=item["address"], division=item["division"], district=item["district"],
                        upazila=item["upazila"], service_interest=item["service_interest"],
                        status=item["status"], owner=item["owner"],
                    )
                log(None, "CLIENT_IMPORT", summary=f"Imported {len(planned)} client(s)",
                    dry_run=False, total=len(rows), created=len(planned), invalid=0,
                    row_errors=[])
        except Exception as exc:
            raise CommandError(f"Import failed and was rolled back: {exc}")

        self.stdout.write(self.style.SUCCESS(f"Imported {len(planned)} client(s)."))
