#!/usr/bin/env bash
set -Eeuo pipefail

ENV_FILE="${ENV_FILE:-/srv/service-mgmt/.env.production}"
if [[ -f "$ENV_FILE" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
fi
BACKUP_ENV_FILE="${BACKUP_ENV_FILE:-/srv/service-mgmt/.env.backup}"
if [[ -f "$BACKUP_ENV_FILE" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$BACKUP_ENV_FILE"
  set +a
fi

DB_NAME="${DB_NAME:-service_mgmt}"
DB_USER="${DB_USER:-service_mgmt}"
DB_PASSWORD="${DB_PASSWORD:-}"
DB_HOST="${DB_HOST:-127.0.0.1}"
DB_PORT="${DB_PORT:-5432}"
APP_DIR="${APP_DIR:-/srv/service-mgmt}"
MEDIA_DIR="${MEDIA_DIR:-${MEDIA_ROOT:-$APP_DIR/media}}"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/service-mgmt}"
KEEP_DAILY="${KEEP_DAILY:-14}"
KEEP_WEEKLY="${KEEP_WEEKLY:-8}"
RCLONE_REMOTE="${RCLONE_REMOTE:-}"

export PGPASSWORD="$DB_PASSWORD"
mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"
exec 9>"$BACKUP_DIR/.backup.lock"
flock -n 9 || { echo "Another backup is already running" >&2; exit 1; }

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
DEST="$BACKUP_DIR/$STAMP"
mkdir -m 700 "$DEST"
WEEKLY_TMP=""
cleanup() {
  status=$?
  if [[ $status -ne 0 ]]; then
    rm -rf -- "$DEST"
    if [[ -n "$WEEKLY_TMP" ]]; then rm -rf -- "$WEEKLY_TMP"; fi
  fi
  exit "$status"
}
trap cleanup EXIT

pg_dump --host="$DB_HOST" --port="$DB_PORT" --username="$DB_USER" \
  --format=custom --no-owner --no-acl --compress=9 --file="$DEST/database.dump" "$DB_NAME"

if [[ -d "$MEDIA_DIR" ]]; then
  tar -C "$(dirname "$MEDIA_DIR")" -czf "$DEST/media.tar.gz" "$(basename "$MEDIA_DIR")"
else
  echo "Media directory not found: $MEDIA_DIR" >&2
  exit 1
fi

cat >"$DEST/manifest.txt" <<EOF
created_at_utc=$STAMP
database=$DB_NAME
database_format=pg_dump-custom
media_path=$MEDIA_DIR
EOF

(
  cd "$DEST"
  sha256sum database.dump media.tar.gz manifest.txt > SHA256SUMS
)

if [[ -n "$RCLONE_REMOTE" ]]; then
  command -v rclone >/dev/null 2>&1 || { echo "RCLONE_REMOTE is set but rclone is not installed" >&2; exit 1; }
  rclone copy "$DEST" "${RCLONE_REMOTE%/}/$STAMP" --sftp-set-modtime=false
fi

if [[ "$(date -u +%u)" == "7" ]]; then
  WEEKLY_DIR="$BACKUP_DIR/weekly"
  mkdir -m 700 -p "$WEEKLY_DIR"
  WEEKLY_TMP="$WEEKLY_DIR/.${STAMP}.tmp"
  cp -a "$DEST" "$WEEKLY_TMP"
  mv -- "$WEEKLY_TMP" "$WEEKLY_DIR/$STAMP"
  WEEKLY_TMP=""
fi

if [[ "$KEEP_DAILY" =~ ^[0-9]+$ ]]; then
  mapfile -t OLD_DAILY < <(find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d -name '20??????T??????Z' | sort -r)
  if [[ "${#OLD_DAILY[@]}" -gt "$KEEP_DAILY" ]]; then
    for OLD in "${OLD_DAILY[@]:$KEEP_DAILY}"; do rm -rf -- "$OLD"; done
  fi
fi
if [[ "$KEEP_WEEKLY" =~ ^[0-9]+$ && -d "$BACKUP_DIR/weekly" ]]; then
  mapfile -t OLD_WEEKLY < <(find "$BACKUP_DIR/weekly" -mindepth 1 -maxdepth 1 -type d -name '20??????T??????Z' | sort -r)
  if [[ "${#OLD_WEEKLY[@]}" -gt "$KEEP_WEEKLY" ]]; then
    for OLD in "${OLD_WEEKLY[@]:$KEEP_WEEKLY}"; do rm -rf -- "$OLD"; done
  fi
fi

echo "$DEST"
trap - EXIT
