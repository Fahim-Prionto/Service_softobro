# cPanel deployment

This guide uses cPanel's **Setup Python App** (Passenger) and a cPanel MySQL/MariaDB database. Keep the application and its `.env` outside `public_html`; the app serves static assets through WhiteNoise and private uploads through Django's permission-checked media view.

## 1. Create the Python application

1. Enable HTTPS for the domain in cPanel before enabling the application.
2. Open **Setup Python App** and create an application using Python 3.12 or another version supported by the installed Django release.
3. Set the application root to a directory in your home folder, for example `service_management` (not `public_html`).
4. Set the application URL to the intended domain/path. Set the startup file to `passenger_wsgi.py` and the entry point to `application`.
5. Upload the project source into that application root. Do not upload `.venv`, your local `.env`, `db.sqlite3`, or local media.

cPanel creates a virtual environment and displays its activation command. Use that command in the cPanel Terminal for the following steps.

## 2. Create the database

In **MySQL Databases**, create a database and database user, then grant the user all privileges on that database. cPanel adds your account prefix to the actual database and user names; use those full names below. The host is usually `localhost`; confirm with the hosting provider if their database is remote.

## 3. Configure the environment

From the application root, create a private `.env` based on the supplied template:

```bash
cp .env.cpanel.example .env
chmod 600 .env
python -c "import secrets; print(secrets.token_urlsafe(64))"
nano .env
```

Paste the generated key into `SECRET_KEY`. Replace the domain placeholders and set the cPanel-prefixed `DB_NAME`, `DB_USER`, and database `DB_PASSWORD`. Keep `DEBUG=0`, `DB_ENGINE=mysql`, and `MEDIA_ACCEL_REDIRECT=0`. The `.env` file must be next to `manage.py` and `passenger_wsgi.py`, outside `public_html`; do not commit it or share it.

`CSRF_TRUSTED_ORIGINS` must contain full `https://` origins. `ALLOWED_HOSTS` contains hostnames only (no scheme or path). If you are not using `www`, remove it from both lists.

## 4. Install and initialize

Activate the virtual environment using the command shown in **Setup Python App**, then run from the application root:

```bash
python -m pip install -r requirements.txt
mkdir -p logs media staticfiles tmp
python manage.py check --deploy
python manage.py migrate
python manage.py seed_geo
python manage.py collectstatic --noinput
python manage.py createsuperuser
```

WhiteNoise serves collected static files through Passenger. Uploaded profile and visit photos remain private: `MEDIA_ACCEL_REDIRECT=0` makes Django stream them only after authorization, rather than relying on the Nginx-only internal redirect.

## 5. Start and verify

Restart the application from **Setup Python App**. If the cPanel interface has no restart action, touch Passenger's restart file from the application root:

```bash
mkdir -p tmp
touch tmp/restart.txt
```

Open the HTTPS site, log in with the Super Admin created above, and check `/healthz/`. Test static styling, a protected profile/visit photo, GPS check-in/out, and the attendance/visit maps. GPS requires HTTPS. Review the cPanel application's error log if the Passenger app does not start.

Do not expose `.env`, `media/`, or the project source through `public_html`. Keep regular database and uploaded-media backups; cPanel account backups are managed separately from the Ubuntu backup scripts in `deploy/`.
