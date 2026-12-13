#!/usr/bin/env bash
set -Eeuo pipefail

ENV_FILE="${ENV_FILE:-/srv/service-mgmt/.env.production}"
if [[ -f "$ENV_FILE" ]]; then set -a; source "$ENV_FILE"; set +a; fi
BACKUP_ENV_FILE="${BACKUP_ENV_FILE:-/srv/service-mgmt/.env.backup}"
if [[ -f "$BACKUP_ENV_FILE" ]]; then set -a; source "$BACKUP_ENV_FILE"; set +a; fi

DB_NAME="${DB_NAME:-service_mgmt}"
DB_USER="${DB_USER:-service_mgmt}"
DB_PASSWORD="${DB_PASSWORD:-}"
DB_ADMIN_USER="${DB_ADMIN_USER:-$DB_USER}"
DB_ADMIN_PASSWORD="${DB_ADMIN_PASSWORD:-$DB_PASSWORD}"
DB_HOST="${DB_HOST:-127.0.0.1}"
DB_PORT="${DB_PORT:-5432}"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/service-mgmt}"
BACKUP="${1:-}"

if [[ -z "$BACKUP" ]]; then
  BACKUP="$(find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d -name '20??????T??????Z' -printf '%T@ %p\n' | sort -nr | head -n1 | cut -d' ' -f2-)"
fi
[[ -n "$BACKUP" && -f "$BACKUP/database.dump" && -f "$BACKUP/media.tar.gz" ]] || {
  echo "Valid backup not found" >&2
  exit 1
}

if [[ -f "$BACKUP/SHA256SUMS" ]]; then
  (cd "$BACKUP" && sha256sum -c SHA256SUMS)
fi

VERIFY_DB="verify_service_mgmt_$(date -u +%Y%m%d%H%M%SZ)_$$"
VERIFY_DIR="$BACKUP_DIR/.verify-$$"
mkdir -m 700 -p "$VERIFY_DIR"
cleanup() {
  status=$?
  if [[ -n "${VERIFY_DB:-}" ]]; then
    PGPASSWORD="$DB_ADMIN_PASSWORD" dropdb --if-exists --host="$DB_HOST" --port="$DB_PORT" \
      --username="$DB_ADMIN_USER" "$VERIFY_DB" >/dev/null 2>&1 || true
  fi
  rm -rf -- "$VERIFY_DIR"
  exit "$status"
}
trap cleanup EXIT

export PGPASSWORD="$DB_ADMIN_PASSWORD"
createdb --host="$DB_HOST" --port="$DB_PORT" --username="$DB_ADMIN_USER" \
  --owner="$DB_USER" "$VERIFY_DB"
export PGPASSWORD="$DB_PASSWORD"
pg_restore --no-owner --no-acl \
  --host="$DB_HOST" --port="$DB_PORT" --username="$DB_USER" --dbname="$VERIFY_DB" "$BACKUP/database.dump"

count_table() {
  local table="$1"
  psql --tuples-only --no-align --host="$DB_HOST" --port="$DB_PORT" --username="$DB_USER" \
    --dbname="$VERIFY_DB" --command="SELECT count(*) FROM $table;"
}

tar -C "$VERIFY_DIR" -xzf "$BACKUP/media.tar.gz"
PHOTO_FILES="$(find "$VERIFY_DIR" -type f | wc -l)"

cat <<EOF
backup=$BACKUP
verified_at_utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)
users=$(count_table accounts_user)
visits=$(count_table visits_visit)
sales=$(count_table performance_sale)
commission_records=$(count_table performance_commissionrecord)
photos_table=$(count_table visits_visitphoto)
media_files=$PHOTO_FILES
EOF

PGPASSWORD="$DB_ADMIN_PASSWORD" dropdb --host="$DB_HOST" --port="$DB_PORT" \
  --username="$DB_ADMIN_USER" "$VERIFY_DB"
VERIFY_DB=""
rm -rf -- "$VERIFY_DIR"
VERIFY_DIR=""
trap - EXIT
