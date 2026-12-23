# Service Management System

Login, role hierarchy, geo data, user management, clients, GPS visits and attendance, follow-ups, leave, daily reports, sales, targets, commission, exports, map, notifications, Bangla language support, two-factor login, and audit log.
It also includes a separate Digital Marketing lead CRM with a Facebook/WhatsApp pipeline, marketer assignments, follow-up reminders, and activity history.

## Run (PostgreSQL)
```
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
# Ensure PostgreSQL is running and the connection settings are set in .env.
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py seed_geo        # 8 divisions, 64 districts, 495 upazilas
.\.venv\Scripts\python.exe manage.py createsuperuser # asks username, phone, password -> becomes Super Admin
.\.venv\Scripts\python.exe manage.py runserver
```
Open http://127.0.0.1:8000 and log in with the phone number or username.
Without DB_NAME the project uses SQLite (for quick local tests). Run tests: `python manage.py test`.

## Rules built in
- Super Admin creates any role; Divisional Manager creates Divisional Sales; Divisional Sales creates District and Upazila Sales.
- Super Admin can add Digital Marketers from My Team. Their accounts are restricted to the Lead CRM and essential account/security pages; Super Admin can review the full team workload and follow-up queue in Lead CRM.
- Super Admin, Digital Marketers, Divisional Managers, Divisional Sales, and District Sales can use the Lead CRM. Team leads are scoped to each user's reporting tree, and managers can assign leads within their team.
- Lead CRM keeps marketing leads separate from service clients. Super Admin can view and assign all CRM leads.
- District and Upazila Sales both report directly to Divisional Sales.
- Everyone sees only themselves plus the people below them (users.path, indexed).
- A team member's area must be inside their manager's division.
- Users are deactivated, never deleted, so history stays.

## Production
For deployment, follow [deploy/DEPLOY.md](deploy/DEPLOY.md) for Ubuntu or [deploy/CPANEL.md](deploy/CPANEL.md) for cPanel. Production requires a unique `SECRET_KEY`, `DEBUG=0`, real `ALLOWED_HOSTS` and matching `CSRF_TRUSTED_ORIGINS`, and HTTPS. The cPanel setup uses MySQL/MariaDB; the Ubuntu setup uses PostgreSQL, Gunicorn, and Nginx.

The production HSTS value starts at one hour (`SECURE_HSTS_SECONDS=3600`). Raise it gradually only after HTTPS is stable across the domain; do not enable subdomains or preload until every subdomain is HTTPS-ready. Uploaded photos are served only through permission-checked protected media, not a public `/media/` alias.

Backups include PostgreSQL and uploaded media. Run `deploy/verify_backup.sh` monthly and after server or storage changes; see the deployment guide for restore and rollback procedures.

Attendance check-in/out requires browser GPS and records server time in Asia/Dhaka. Super Admins can configure the work start/grace period and which roles require 2FA. Notifications are in-app by default; SMS is disabled until a provider and notification-kind allowlist are configured. The `send_reminders` command is scheduled for 08:00 and 18:00 Asia/Dhaka in production.

For Bengali catalog updates, install GNU gettext, then run `python manage.py makemessages -l bn` and `python manage.py compilemessages` (Windows instructions are in `deploy/DEPLOY.md`).

## Pilot onboarding
Use the templates in `deploy/samples/` and follow [deploy/PILOT.md](deploy/PILOT.md). The user import writes temporary passwords to a separate `.passwords.csv` file; deliver it securely and delete it after onboarding.

## Project layout
- `apps/`: Django apps for accounts, geo, clients, visits, attendance, follow-ups, reports, performance, audit, notifications, and the Digital Marketing CRM.
- `config/`: project settings, URL routing, middleware, and health/media views.
- `templates/`, `static/`: plain HTML, CSS, and JavaScript.
- `deploy/`: Ubuntu systemd/Nginx setup, backup/restore/verification scripts, and pilot import samples.
- `locale/bn/`: Bengali Django translation catalog.

## Step 2 notes
- Run `python manage.py migrate` again (new apps: clients, visits).
- Browser GPS works only on HTTPS or localhost. Use HTTPS in production, or `localhost` when testing on the same computer.
- Check-in/out times come from the server clock. Locations outside Bangladesh are rejected.
- A client's location is saved from its first check-in; later check-ins more than 500 m away are flagged "Far from client".
- Photos are shrunk in the browser (max 1280 px) before upload. Nginx: set `client_max_body_size 20M;`.
- One open visit per person at a time. Visits cannot be deleted.

## Step 3 notes
- Run `python manage.py migrate` (new apps: followups, reports).
- Check-out with a next follow-up date creates a follow-up for the same person. Checking out of a visit to a client closes that person's pending follow-ups for the client.
- Managers can schedule follow-ups for anyone in their team (the client must belong to that person's team). Only the assigner or a manager above can cancel; the assignee can mark done.
- Daily report: visits are added automatically; the person writes a summary, calls made and other work, then submits. Submitting on a later day is flagged Late; reports can be written up to 7 days back; open visits block submission.
- Managers above the sender approve or return a report (a comment is required to return). Approved reports are locked.
- Team reports page shows, per day, who submitted, who is missing (had visits but no report) and what waits for review.

## Step 4 notes
- Run `python manage.py migrate` (new app: performance).
- Sales: a salesperson records a sale; a manager above approves or rejects it (reason required). Approving marks the client as Won. Only managers update the collected amount.
- Targets: managers set monthly targets for their team (visits, completed follow-ups, new clients, deals won, revenue) on one grid page. Progress is computed live.
- Dashboard: monthly sales, targets, visits, completed follow-ups, new clients, and recorded commissions can be filtered by month and assigned area/role/employee. Super Admins see nationwide and division performance; managers see only their own reporting tree. Completed follow-ups count toward a target only when marked done, not when merely scheduled.
- Commission (Super Admin: Commission > Rates and settings):
  - Divisional Sales (Team Leader), District Sales, and Upazila Sales earn 5% of their own approved sales after reaching at least 80% of their monthly revenue target.
  - Divisional Managers earn 2% of their division's approved sales, including their own sales, after reaching at least 80% of the revenue target assigned to the manager.
  - Basis: sale amount or amount collected (setting; default sale amount).
  - Commission percentages and the eligibility threshold can be changed in settings. Run "Calculate" for a month on the Commission > My team page, or `python manage.py calculate_commission --year 2026 --month 12` (suitable for a cron job).
  - Recalculation never changes records marked Paid, and sales in a paid month can no longer be approved or changed.

## Step 5 notes
- Run `python manage.py migrate` (new app: audit; visits gets correction fields).
- `.env` is now read automatically from the project folder (next to manage.py): DB_NAME, DB_USER, DB_PASSWORD, DB_HOST, DB_PORT. Real environment variables win over `.env`. If you changed config/settings.py yourself, keep your changes and add only the small `.env` loader block near the top.
- Excel export: "Export Excel" button on Visits, Clients, Sales, Commission, Team reports and the Audit log. Exports follow the same filters and the same scope as the screen (nobody can export more than they can see), cap at 50,000 rows, and are written to the audit log. Text starting with = + - @ is neutralised so Excel does not run it as a formula.
- Visit map (Visits > Map): visits as points, dashed route per person per day, and a coverage table showing districts with no visits. Uses Leaflet and OpenStreetMap tiles (internet needed; OSM's free tile server is fine for light use, switch to a paid tile provider if usage is heavy).
- Visit correction: a manager above the salesperson can correct notes, outcome, next action and person-met details of a completed visit. A reason is required. Times, GPS and photos can never be changed. Before/after values go in the audit log.
- Audit log (Super Admin only): logins and failed logins, user create/edit/activate/deactivate, sale approvals, collected amounts, targets, commission calculation/payment/settings, report reviews, visit corrections, exports. Rows cannot be edited or deleted in the app or admin.
- Behind Nginx, set USE_X_FORWARDED_FOR=1 so the audit log records the real client IP.
