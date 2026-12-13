# Ubuntu 22.04/24.04 deployment

This guide deploys Django with PostgreSQL, Gunicorn, and Nginx with TLS. Replace `example.com`, `/srv/service-mgmt`, and `service-mgmt` if your server uses different values.

## 1. Install packages and create the application user

```bash
sudo apt update
sudo apt install -y nginx postgresql postgresql-contrib python3-venv python3-pip \
  git ufw certbot python3-certbot-nginx
sudo timedatectl set-timezone Asia/Dhaka
sudo adduser --system --group --home /srv/service-mgmt service-mgmt
sudo install -d -o service-mgmt -g service-mgmt -m 750 /srv/service-mgmt
```

Clone or upload the application to `/srv/service-mgmt` (exclude `.venv`, local `.env`, databases, and secrets):

```bash
sudo -u service-mgmt git clone --branch main <repository-url> /srv/service-mgmt
sudo -u service-mgmt python3 -m venv /srv/service-mgmt/.venv
sudo -u service-mgmt /srv/service-mgmt/.venv/bin/pip install -r /srv/service-mgmt/requirements.txt
```

## 2. PostgreSQL

Generate two database passwords locally before creating the roles. Use the first for `service_mgmt` and `DB_PASSWORD`, and the second for `service_mgmt_restore` and `DB_ADMIN_PASSWORD` in `.env.backup`:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

Replace the example password strings below with those generated values before running the SQL:

```bash
sudo -u postgres psql <<'SQL'
CREATE USER service_mgmt WITH LOGIN PASSWORD 'replace-with-a-database-password';
CREATE USER service_mgmt_restore WITH LOGIN CREATEDB PASSWORD 'replace-with-a-separate-restore-password';
GRANT service_mgmt TO service_mgmt_restore;
CREATE DATABASE service_mgmt OWNER service_mgmt;
SQL
```

The app role does not have `CREATEDB`; the separate restore role can create databases and assume the app role only for restore/verification. Keep its credentials in `.env.backup`, not `.env.production`, so Gunicorn never receives them. Keep PostgreSQL local-only: leave `listen_addresses = 'localhost'`, retain loopback-only `pg_hba.conf` entries, and do not open port 5432 in the firewall. Do not use the PostgreSQL superuser for Django.

Copy the application environment and set real values, including `SECRET_KEY`, `DB_PASSWORD`, the domain in `ALLOWED_HOSTS`, and matching HTTPS origins in `CSRF_TRUSTED_ORIGINS`:

```bash
sudo install -m 600 -o service-mgmt -g service-mgmt \
  /srv/service-mgmt/.env.production.example /srv/service-mgmt/.env.production
sudo -u service-mgmt nano /srv/service-mgmt/.env.production
```

Generate `SECRET_KEY` locally on the server and put it in `.env.production`:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(64))"
```

## 3. Django

Set `DEBUG=0`, `ALLOWED_HOSTS=example.com,www.example.com`, `CSRF_TRUSTED_ORIGINS=https://example.com,https://www.example.com`, PostgreSQL credentials, and `USE_X_FORWARDED_FOR=1`. Keep the file owned by `service-mgmt` with mode `0600`. HSTS starts at one hour. The `check --deploy` warnings for HSTS subdomains/preload are intentionally silenced while those flags stay off; enable them only after the domain and all subdomains are HTTPS-ready and HSTS has been raised to at least one year. The systemd unit exports `.env.production`; create the `.env` symlink as well so management commands load the same settings:

```bash
cd /srv/service-mgmt
sudo -u service-mgmt ln -s /srv/service-mgmt/.env.production /srv/service-mgmt/.env
sudo install -d -o service-mgmt -g service-mgmt -m 750 /var/log/service-mgmt
sudo install -d -o service-mgmt -g service-mgmt -m 750 /srv/service-mgmt/media
sudo install -d -o service-mgmt -g service-mgmt -m 750 /srv/service-mgmt/staticfiles
sudo -u service-mgmt .venv/bin/python manage.py migrate
sudo -u service-mgmt .venv/bin/python manage.py seed_geo
sudo -u service-mgmt .venv/bin/python manage.py collectstatic --noinput
sudo -u service-mgmt .venv/bin/python manage.py check --deploy
```

Create the first Super Admin with `sudo -u service-mgmt .venv/bin/python manage.py createsuperuser`. Confirm the configured `MEDIA_ROOT`, `STATIC_ROOT`, and `LOG_DIR` point to the directories above.

## 4. Gunicorn and Nginx

Replace `example.com` in `deploy/nginx.conf` with the real domain. Before installing the TLS vhost, obtain certificates using a temporary HTTP-only vhost:

```bash
sudo install -d -m 0755 /var/www/certbot
sudo tee /etc/nginx/conf.d/service-mgmt-bootstrap.conf >/dev/null <<'NGINX'
server {
    listen 80;
    listen [::]:80;
    server_name example.com www.example.com;
    location /.well-known/acme-challenge/ { root /var/www/certbot; }
    location / { return 404; }
}
NGINX
sudo nginx -t && sudo systemctl reload nginx
sudo certbot certonly --webroot -w /var/www/certbot -d example.com -d www.example.com
sudo rm /etc/nginx/conf.d/service-mgmt-bootstrap.conf
sudo install -m 0644 deploy/gunicorn.service /etc/systemd/system/service-mgmt-gunicorn.service
sudo cp deploy/nginx.conf /etc/nginx/conf.d/service-mgmt.conf
sudo nginx -t
sudo systemctl daemon-reload
sudo systemctl enable --now postgresql.service nginx.service service-mgmt-gunicorn.service
sudo systemctl enable --now certbot.timer
sudo systemctl reload nginx
```

The Gunicorn unit uses three workers. The usual sizing rule is `workers = 2 * CPU cores + 1`; tune it against available memory and workload before increasing it. At runtime, `MEDIA_ROOT` is `/srv/service-mgmt/media` and `STATIC_ROOT` is `/srv/service-mgmt/staticfiles`. Nginx does not expose `/media/`; it only streams authorized files through the internal `X-Accel-Redirect` location.

Allow only SSH, HTTP, and HTTPS through UFW (PostgreSQL port 5432 stays closed):

```bash
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow 22/tcp
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw --force enable
sudo ufw status
```

## 5. Backups

Install the separate backup credentials file and scripts/timers:

```bash
sudo install -m 0600 -o service-mgmt -g service-mgmt \
  /srv/service-mgmt/deploy/.env.backup.example /srv/service-mgmt/.env.backup
sudo -u service-mgmt nano /srv/service-mgmt/.env.backup
sudo install -d -o service-mgmt -g service-mgmt -m 750 /var/backups/service-mgmt
sudo install -d -o service-mgmt -g service-mgmt -m 750 /var/log/service-mgmt
sudo install -m 0755 deploy/backup.sh /srv/service-mgmt/deploy/backup.sh
sudo install -m 0755 deploy/restore.sh /srv/service-mgmt/deploy/restore.sh
sudo install -m 0755 deploy/verify_backup.sh /srv/service-mgmt/deploy/verify_backup.sh
sudo install -m 0644 deploy/service-mgmt-backup.service /etc/systemd/system/
sudo install -m 0644 deploy/service-mgmt-backup.timer /etc/systemd/system/
sudo install -m 0644 deploy/service-mgmt-verify-backup.service /etc/systemd/system/
sudo install -m 0644 deploy/service-mgmt-verify-backup.timer /etc/systemd/system/
sudo install -m 0644 deploy/service-mgmt-reminders.service /etc/systemd/system/
sudo install -m 0644 deploy/service-mgmt-reminders.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now service-mgmt-backup.timer
sudo systemctl enable --now service-mgmt-verify-backup.timer
sudo systemctl enable --now service-mgmt-reminders.timer
sudo systemctl start service-mgmt-backup.service
```

Each backup creates `/var/backups/service-mgmt/<UTC timestamp>/` containing:

- `database.dump`: compressed PostgreSQL custom-format dump
- `media.tar.gz`: the complete `/srv/service-mgmt/media` directory
- `manifest.txt`
- `SHA256SUMS`

The scripts retain 14 daily backups and 8 weekly copies. Each timestamped backup contains the PostgreSQL custom dump and a tar of `MEDIA_ROOT`; failed runs exit non-zero and remove the incomplete backup. Systemd timers are configured for daily backup and monthly verification. `deploy/backup.cron` contains the equivalent daily cron line; use either cron or the timers, not both.

Optional off-site copy: install/configure rclone separately and set `RCLONE_REMOTE=remote:service-mgmt-backups` in `.env.backup`. The script copies completed backups only; this setting is blank by default.

The reminders timer runs `send_reminders` at 08:00 and 18:00 in the server's local timezone. The server is set to Asia/Dhaka above. Alternatively, add the final `CRON_TZ=Asia/Dhaka` entry from `deploy/backup.cron` to the `service-mgmt` user's crontab; do not enable both cron and the reminder timer.

SMS defaults to `SMS_BACKEND=console` and an empty `SMS_NOTIFICATION_KINDS` allowlist, so no gateway SMS is sent initially. To enable SSL Wireless, configure its HTTPS `SMS_GATEWAY_URL`, `SMS_API_USERNAME`, `SMS_API_PASSWORD`, and `SMS_SENDER_ID` in the protected `.env.production`, then add only the desired kinds to `SMS_NOTIFICATION_KINDS` (for example `followup_due,report_returned`). Users can opt out with the SMS preference on their profile. Never put secrets in notifications or source control.

Super Admin accounts are required to enroll in authenticator-based two-factor login. Super Admins can require additional roles at My Team > Two-factor policy. Attendance's global work start and grace period are editable under Attendance > Settings; defaults are 09:00 and 15 minutes.

## Bangla language and compilation

The language switch is available in the top navigation and persists to the user's profile. On Windows, `makemessages` and `compilemessages` require GNU gettext tools (`xgettext`, `msgfmt`, and `msguniq`) installed and on `PATH`:

```powershell
.\.venv\Scripts\python.exe manage.py makemessages -l bn
.\.venv\Scripts\python.exe manage.py compilemessages
```

## 6. Restore procedure

First stop writes or place the application in maintenance mode. The restore scripts do not assume a transfer or account name.

Restore PostgreSQL and stage media from the latest backup:

```bash
sudo -u service-mgmt /srv/service-mgmt/deploy/restore.sh
```

By default, this creates a brand-new database named `<DB_NAME>_restore_<UTC timestamp>`. It never drops or overwrites `DB_NAME`. Media is extracted under `/var/backups/service-mgmt/restores/<backup>/`, never over live media. To use an existing database, explicit override and confirmation are both mandatory:

```bash
sudo -u service-mgmt /srv/service-mgmt/deploy/restore.sh \
  --override-current-db --yes
```

The explicit database override runs `pg_restore --clean --if-exists` against `DB_NAME`. To restore media over live `/srv/service-mgmt/media`, use:

```bash
sudo -u service-mgmt /srv/service-mgmt/deploy/restore.sh \
  --overwrite-media --yes
```

This preserves live media first as a dated archive under `MEDIA_RESTORE_DIR/pre-restore`. If the application is only being restored as a new database, update `.env.production` to the generated name, run migrations/checks, restart Gunicorn, and switch DNS only after validation.

## 7. Restore verification

Run manually or monthly with systemd:

```bash
sudo systemctl start service-mgmt-verify-backup.service
sudo journalctl -u service-mgmt-verify-backup.service -n 100 --no-pager
```

Run this monthly and after any server or storage change. The verifier checks SHA-256 sums, restores the latest backup into an isolated database, drops that temporary database after the check, and extracts media into a private staging directory. It reports counts for the actual Django tables:

- users: `accounts_user`
- visits: `visits_visit`
- sales: `performance_sale`
- commission records: `performance_commissionrecord`
- photo rows: `visits_visitphoto`

It also reports the number of files present in the staged media archive. Profile photos use `profiles/`; visit photos use `visits/<year>/<month>/`.

## 8. Update and rollback

Before deploying an update, take a backup and confirm the latest backup is readable. Then update code and dependencies, apply forward migrations, collect static files, run checks, and restart:

```bash
sudo -u service-mgmt /srv/service-mgmt/deploy/backup.sh
cd /srv/service-mgmt
sudo -u service-mgmt git fetch --all
sudo -u service-mgmt git checkout <release-tag-or-commit>
sudo -u service-mgmt .venv/bin/pip install -r requirements.txt
sudo -u service-mgmt .venv/bin/python manage.py migrate
sudo -u service-mgmt .venv/bin/python manage.py collectstatic --noinput
sudo -u service-mgmt .venv/bin/python manage.py check --deploy
sudo nginx -t
sudo systemctl restart service-mgmt-gunicorn.service
curl --fail https://example.com/healthz/
```

For code-only rollback, check out the previous known-good release, run its deploy check, and restart Gunicorn. Do not automatically reverse database migrations: newer code may have written data the older schema cannot represent. For a database rollback, restore a backup to a new database with `restore.sh`, validate it, update `DB_NAME` in `.env.production`, then restart the service. Restore media to a staging directory first and switch it only after checking ownership and contents. Preserve the current database and media until rollback is verified.

## 9. Operations and security

- Restrict `.env.production` to `0600`; never commit it.
- Keep PostgreSQL listening only locally unless remote access is deliberately required.
- Renew TLS with Certbot and reload Nginx.
- Test application health:

```bash
sudo systemctl status service-mgmt-gunicorn.service nginx postgresql
curl -I https://example.com/
sudo journalctl -u service-mgmt-gunicorn.service -n 100 --no-pager
```
