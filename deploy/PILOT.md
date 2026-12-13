# Pilot division onboarding

Run a pilot with one division before importing the rest of the organization.

## 1. Choose and prepare the division

- Choose one division with a cooperative manager and a manageable number of field staff.
- Confirm its division, district, and upazila records exist (`python manage.py seed_geo` is safe to rerun).
- Review `samples/users.csv` and `samples/clients.csv`; copy them before replacing sample rows with real data.
- Prepare users in reporting order: divisional managers, divisional sales, then district/upazila sales. A manager may be referenced by `reports_to_phone`; each imported user must have a valid Bangladesh mobile number and an area in the manager's division.

## 2. Import users and clients

Validate one hierarchy level at a time before creating accounts:

```bash
python manage.py import_users --file pilot_division_managers.csv --dry-run
python manage.py import_users --file pilot_division_managers.csv
python manage.py import_users --file pilot_division_sales.csv --dry-run
python manage.py import_users --file pilot_division_sales.csv
python manage.py import_users --file pilot_field_sales.csv --dry-run
python manage.py import_users --file pilot_field_sales.csv
```

The real user import creates a `.passwords.csv` file next to each source file. It contains temporary credentials: restrict access, deliver each person's password through an approved secure channel, require the user to change it at first login, and securely delete the file after delivery. Never attach it to email or a ticket.

After confirming owners exist, validate and import clients:

```bash
python manage.py import_clients --file pilot_clients.csv --dry-run
python manage.py import_clients --file pilot_clients.csv
```

Fix every row reported by a dry run before doing the real import. Imports are all-or-nothing; keep the original input files in an access-controlled location.

## 3. Set targets and run the one-week pilot

1. In the Targets page, set realistic monthly visit, client, deals-won, and revenue targets for the pilot team.
2. Walk through the first login/password change, profile, client creation, check-in/out, GPS/photo upload, follow-up, and daily report with a field user.
3. During the week, have managers review reports and sales, check map coverage, and review the audit log and scoped Excel exports.
4. Confirm the backup timer ran, then run `deploy/verify_backup.sh` on the server and review its row/file counts.
5. Keep a daily issue list: user, date, expected behavior, observed behavior, and severity. Do not put passwords, personal photos, or session tokens in the feedback log.

## 4. Review feedback and roll out

- At week's end, meet with the pilot manager and users; prioritize workflow blockers and training needs.
- Reconcile imported user/client counts and resolve duplicate, area, or reporting-line issues before expanding.
- Update the user guide/training, then onboard the next division using the same staged sequence.
- Keep the pilot division active as a reference group during rollout and review backups after each server change.
