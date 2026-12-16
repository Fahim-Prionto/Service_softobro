import csv
import os
import re
import secrets
import string
from datetime import datetime
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.db import transaction

from apps.accounts.models import User
from apps.audit.services import log
from apps.geo.models import Division, District, Upazila


PHONE_RE = re.compile(r"(?:\+?88)?(01[3-9]\d{8})")


def normalize_phone(value):
    cleaned = re.sub(r"[\s-]", "", str(value or "").strip())
    match = PHONE_RE.fullmatch(cleaned)
    return match.group(1) if match else None


def case_map(queryset, name_fields=("name_en", "name_bn", "code")):
    result = {}
    for obj in queryset:
        for name_field in name_fields:
            value = getattr(obj, name_field, "")
            if value:
                result[str(value).strip().casefold()] = obj
    return result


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
            return [dict(row) for row in reader], [x.strip() for x in reader.fieldnames]
    if suffix == ".xlsx":
        try:
            from openpyxl import load_workbook
        except ImportError:
            raise CommandError("openpyxl is required to import XLSX files.")
        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            rows = list(workbook.active.iter_rows(values_only=True))
            if not rows:
                return [], []
            headers = [str(v).strip() if v is not None else "" for v in rows[0]]
            return [dict(zip(headers, row)) for row in rows[1:] if any(v is not None for v in row)], headers
        finally:
            workbook.close()
    raise CommandError("Only .csv and .xlsx files are supported.")


def first(row, *names):
    lowered = {str(k).strip().lower(): v for k, v in row.items() if k is not None}
    for name in names:
        if name.lower() in lowered:
            return lowered[name.lower()]
    return ""


def clean_text(value):
    return "" if value is None else str(value).strip()


class Command(BaseCommand):
    help = "Import users from a CSV or XLSX file."

    def add_arguments(self, parser):
        parser.add_argument("--file", required=True, help="Path to .csv or .xlsx")
        parser.add_argument("--dry-run", action="store_true", help="Validate only")

    def handle(self, *args, **options):
        rows, headers = read_rows(options["file"])
        if not rows:
            raise CommandError("The import file contains no data rows.")
        header_set = {header.strip().casefold() for header in headers if header}
        required = {"first_name", "phone", "role"}
        if not ({"reports_to_phone", "reports_to", "manager_phone", "parent_phone", "parent"} & header_set):
            required.add("reports_to_phone")
        missing_headers = required - header_set
        if missing_headers:
            raise CommandError("Missing required column(s): " + ", ".join(sorted(missing_headers)))
        dry_run = options["dry_run"]
        issues = []
        planned = []

        division_map = case_map(Division.objects.all())
        district_map = case_map(District.objects.select_related("division").all())
        upazila_map = case_map(Upazila.objects.select_related("district").all())

        existing_phones = {
            normalized for value in User.objects.exclude(phone="").values_list("phone", flat=True)
            if (normalized := normalize_phone(value)) is not None
        }
        existing_phones.update(
            value for value in User.objects.exclude(username="").values_list("username", flat=True)
            if normalize_phone(value) is not None
        )
        existing_emails = {
            email.casefold() for email in User.objects.exclude(email="").values_list("email", flat=True)
        }
        file_phones = set()
        file_emails = set()
        aliases = {}

        for index, row in enumerate(rows, start=2):
            errors = []
            first_name = clean_text(first(row, "first_name"))
            last_name = clean_text(first(row, "last_name"))
            phone = normalize_phone(first(row, "phone", "mobile"))
            role_input = clean_text(first(row, "role"))
            role = role_input.upper().replace("-", "_").replace(" ", "_")
            role = next((value for value, label in User.Role.choices
                         if role_input.casefold() == label.casefold()), role)
            parent_value = clean_text(first(row, "reports_to", "reports_to_phone",
                                           "manager_phone", "parent_phone", "parent"))

            if not first_name:
                errors.append("first_name is required")
            elif len(first_name) > 150:
                errors.append("first_name is too long")
            if len(last_name) > 150:
                errors.append("last_name is too long")
            email = clean_text(first(row, "email"))
            if email:
                try:
                    validate_email(email)
                except ValidationError:
                    errors.append("email is invalid")
                if len(email) > 254:
                    errors.append("email is too long")
                email_key = email.casefold()
                if email_key in existing_emails:
                    errors.append("email is already used")
                elif email_key in file_emails:
                    errors.append("email is duplicated in the file")
                file_emails.add(email_key)
            nid = clean_text(first(row, "nid"))
            if len(nid) > 20:
                errors.append("nid is too long")
            if phone is None:
                errors.append("phone must be a valid Bangladesh mobile number")
            elif phone in existing_phones:
                errors.append("phone is already used")
            elif phone in file_phones:
                errors.append("phone is duplicated in the file")
            if phone:
                file_phones.add(phone)
                aliases[phone] = index
                aliases[phone if phone.startswith("01") else phone] = index

            valid_roles = {value for value, _label in User.Role.choices if value != User.Role.SUPER_ADMIN}
            if role not in valid_roles:
                errors.append("invalid or unsupported role")

            division = division_map.get(clean_text(first(row, "division")).casefold())
            district = district_map.get(clean_text(first(row, "district")).casefold())
            upazila = upazila_map.get(clean_text(first(row, "upazila")).casefold())
            div_value = clean_text(first(row, "division"))

            if role in (User.Role.DIV_MANAGER, User.Role.DIV_SALES):
                if not div_value:
                    errors.append("division is required")
                elif division is None:
                    errors.append("division not found")
                district = upazila = None
            elif role == User.Role.DISTRICT_SALES:
                if not district:
                    errors.append("district is required or not found")
                else:
                    division = district.division
                    upazila = None
            elif role == User.Role.UPAZILA_SALES:
                if not upazila:
                    errors.append("upazila is required or not found")
                else:
                    district = upazila.district
                    division = district.division

            joining = clean_text(first(row, "joining_date"))
            joining_date = None
            if joining:
                try:
                    joining_date = datetime.strptime(joining, "%Y-%m-%d").date()
                except ValueError:
                    errors.append("joining_date must be YYYY-MM-DD")

            item = {
                "index": index, "row": row, "first_name": first_name, "last_name": last_name,
                "phone": phone, "email": email,
                "nid": nid, "address": clean_text(first(row, "address")),
                "joining_date": joining_date, "role": role, "parent_value": parent_value,
                "division": division, "district": district, "upazila": upazila,
                "parent": None, "errors": errors,
            }
            planned.append(item)

        # Parent aliases include database users and every row in the file.
        for user in User.objects.select_related("division", "district", "upazila").all():
            aliases[user.phone] = user.pk
            aliases[user.username] = user.pk
            full_name = user.get_full_name()
            if full_name:
                aliases[full_name.casefold()] = user.pk

        for item in planned:
            if item["phone"]:
                aliases[item["phone"]] = item
                aliases[(item["first_name"] + " " + item["last_name"]).strip().casefold()] = item

        remaining = list(planned)
        resolved = {}
        while remaining:
            progress = False
            for item in list(remaining):
                parent_value = item["parent_value"]
                if not parent_value:
                    item["errors"].append("reports_to/parent is required")
                    remaining.remove(item)
                    progress = True
                    continue
                key = normalize_phone(parent_value)
                if key is None:
                    key = parent_value.casefold()
                parent_alias = aliases.get(key if key is not None else "")
                parent = None
                if isinstance(parent_alias, dict):
                    parent_index = parent_alias["index"]
                    if parent_index in resolved:
                        parent = resolved[parent_index]
                    else:
                        continue
                elif isinstance(parent_alias, int):
                    parent = User.objects.filter(pk=parent_alias).select_related("division").first()
                if parent is None:
                    item["errors"].append("parent not found")
                    remaining.remove(item)
                    progress = True
                    continue
                item["parent"] = parent
                resolved[item["index"]] = item
                remaining.remove(item)
                progress = True
            if not progress:
                for item in remaining:
                    item["errors"].append("parent could not be resolved (possible hierarchy cycle)")
                break

        for item in planned:
            role, parent = item["role"], item["parent"]
            if role and parent:
                allowed = {
                    User.Role.DIV_MANAGER: [User.Role.SUPER_ADMIN],
                    User.Role.DIV_SALES: [User.Role.DIV_MANAGER],
                    User.Role.DISTRICT_SALES: [User.Role.DIV_SALES],
                    User.Role.UPAZILA_SALES: [User.Role.DIV_SALES],
                }.get(role, [])
                parent_role = parent["role"] if isinstance(parent, dict) else parent.role
                if parent_role not in allowed:
                    item["errors"].append("parent role is not valid for the chosen role")
                if isinstance(parent, dict):
                    parent_active = bool(parent.get("is_active", True))
                else:
                    parent_active = parent.is_active
                if not parent_active:
                    item["errors"].append("parent account is inactive")
                if item["division"]:
                    if isinstance(parent, dict):
                        parent_division_ids = (
                            {parent["division"].id} if parent["division"] else set()
                        )
                    elif parent.role == User.Role.DIV_MANAGER:
                        parent_division_ids = set(
                            parent.divisions_managed().values_list("pk", flat=True))
                    else:
                        parent_division_ids = {parent.division_id} if parent.division_id else set()
                    if (parent_role == User.Role.DIV_MANAGER or parent_division_ids) and \
                       item["division"].id not in parent_division_ids:
                        item["errors"].append("area must be inside the manager's divisions")

            if item["errors"]:
                issues.append(f"Row {item['index']}: " + "; ".join(dict.fromkeys(item["errors"])))

        if issues:
            if not dry_run:
                log(None, "USER_IMPORT", summary="Rejected user import",
                    dry_run=False, total=len(rows), created=0, invalid=len(issues),
                    row_errors=issues)
            self.stderr.write("Row | Problems")
            self.stderr.write("----+---------")
            for issue in issues:
                self.stderr.write(issue.replace(": ", " | ", 1))
            raise CommandError(f"Validation failed with {len(issues)} row issue(s)")

        if dry_run:
            self.stdout.write(f"Dry-run valid: {len(rows)} user(s) would be created.")
            return

        passwords = {}
        for item in planned:
            chars = [secrets.choice(string.ascii_letters), secrets.choice(string.digits)]
            chars.extend(secrets.choice(string.ascii_letters + string.digits) for _ in range(14))
            secrets.SystemRandom().shuffle(chars)
            passwords[item["index"]] = "".join(chars)

        input_path = Path(options["file"])
        output_path = input_path.with_name(input_path.stem + ".passwords.csv")
        output_created = False
        try:
            fd = os.open(output_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            output_created = True
            with os.fdopen(fd, "w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["phone", "password"])
                writer.writerows((item["phone"], passwords[item["index"]]) for item in planned)
            with transaction.atomic():
                created_by_index = {}
                ordered = []
                visiting = set()

                def add_order(item):
                    if item["index"] in visiting:
                        return
                    if item["index"] in {x["index"] for x in ordered}:
                        return
                    visiting.add(item["index"])
                    parent = item["parent"]
                    if isinstance(parent, dict):
                        add_order(parent)
                    visiting.discard(item["index"])
                    ordered.append(item)

                for item in planned:
                    add_order(item)

                for item in ordered:
                    password = passwords[item["index"]]
                    parent = item["parent"]
                    if isinstance(parent, dict):
                        parent = created_by_index[parent["index"]]
                    user = User(
                        username=item["phone"], phone=item["phone"],
                        first_name=item["first_name"], last_name=item["last_name"],
                        email=item["email"], nid=item["nid"], address=item["address"],
                        joining_date=item["joining_date"], role=item["role"],
                        reports_to=parent, division=item["division"],
                        district=item["district"], upazila=item["upazila"],
                    )
                    user.must_change_password = True
                    user.set_password(password)
                    user.save()
                    if item["role"] == User.Role.DIV_MANAGER and item["division"]:
                        user.managed_divisions.add(item["division"])
                    created_by_index[item["index"]] = user
                log(None, "USER_IMPORT", summary=f"Imported {len(planned)} user(s)",
                    dry_run=False, total=len(rows), created=len(planned), invalid=0,
                    row_errors=[])
        except Exception as exc:
            if output_created:
                output_path.unlink(missing_ok=True)
            raise CommandError(f"Import failed and was rolled back: {exc}")

        self.stdout.write(self.style.SUCCESS(
            f"Imported {len(planned)} user(s). Temporary passwords written to {output_path.name}."))
