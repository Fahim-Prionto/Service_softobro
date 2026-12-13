#!/usr/bin/env bash
set -Eeuo pipefail

usage() {
  cat <<'EOF'
Usage: restore.sh [--backup /var/backups/service-mgmt/202...Z] [options]

Safety defaults:
  - PostgreSQL is restored to a newly created database.
  - Media is extracted to a staged directory, never over the live media directory.

Options:
  --override-current-db   Explicitly restore to DB_NAME (destructive: uses --clean)
  --yes                    Confirm --override-current-db
  --overwrite-media        Replace MEDIA_DIR (requires --yes)
  --media-restore-dir DIR  Staging directory (default: /var/backups/service-mgmt/restores)
  --new-db NAME            Restore to this new database name
  --media-only             Restore only media, no database
  -h, --help
EOF
}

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
APP_DIR="${APP_DIR:-/srv/service-mgmt}"
MEDIA_DIR="${MEDIA_DIR:-${MEDIA_ROOT:-$APP_DIR/media}}"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/service-mgmt}"
MEDIA_RESTORE_DIR="${MEDIA_RESTORE_DIR:-$BACKUP_DIR/restores}"
BACKUP=""
OVERRIDE_DB=0
CONFIRM_OVERRIDE=0
OVERWRITE_MEDIA=0
MEDIA_ONLY=0
NEW_DB=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --backup) BACKUP="$2"; shift 2 ;;
    --override-current-db) OVERRIDE_DB=1; shift ;;
    --yes) CONFIRM_OVERRIDE=1; shift ;;
    --overwrite-media) OVERWRITE_MEDIA=1; shift ;;
    --media-restore-dir) MEDIA_RESTORE_DIR="$2"; shift 2 ;;
    --new-db) NEW_DB="$2"; shift 2 ;;
    --media-only) MEDIA_ONLY=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

if [[ -z "$BACKUP" ]]; then
  BACKUP="$(find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d -name '20??????T??????Z' -printf '%T@ %p\n' | sort -nr | head -n1 | cut -d' ' -f2-)"
fi
[[ -n "$BACKUP" && -f "$BACKUP/database.dump" && -f "$BACKUP/media.tar.gz" ]] || {
  echo "Valid backup directory not found (expected database.dump and media.tar.gz)" >&2
  exit 1
}

if [[ "$MEDIA_ONLY" -eq 0 ]]; then
  if [[ "$OVERRIDE_DB" -eq 1 ]]; then
    [[ "$CONFIRM_OVERRIDE" -eq 1 ]] || { echo "--override-current-db requires --yes" >&2; exit 2; }
    TARGET_DB="$DB_NAME"
  else
    if [[ -n "$NEW_DB" ]]; then TARGET_DB="$NEW_DB"; else
      TARGET_DB="${DB_NAME}_restore_$(date -u +%Y%m%d%H%M%SZ)"
    fi
    [[ "$TARGET_DB" =~ ^[A-Za-z_][A-Za-z0-9_$-]*$ ]] || { echo "Invalid database name" >&2; exit 2; }
    export PGPASSWORD="$DB_ADMIN_PASSWORD"
    createdb --host="$DB_HOST" --port="$DB_PORT" --username="$DB_ADMIN_USER" \
      --owner="$DB_USER" "$TARGET_DB"
  fi

  export PGPASSWORD="$DB_PASSWORD"
  if [[ "$OVERRIDE_DB" -eq 1 ]]; then
    pg_restore --clean --if-exists --no-owner --no-acl \
      --host="$DB_HOST" --port="$DB_PORT" --username="$DB_USER" --dbname="$TARGET_DB" "$BACKUP/database.dump"
  else
    pg_restore --no-owner --no-acl \
      --host="$DB_HOST" --port="$DB_PORT" --username="$DB_USER" --dbname="$TARGET_DB" "$BACKUP/database.dump"
  fi
  echo "Database restored to: $TARGET_DB"
fi

STAMP="$(basename "$BACKUP")"
if [[ "$OVERWRITE_MEDIA" -eq 1 ]]; then
  [[ "$CONFIRM_OVERRIDE" -eq 1 ]] || { echo "--overwrite-media requires --yes" >&2; exit 2; }
  MEDIA_PARENT="$(dirname "$MEDIA_DIR")"
  MEDIA_BASE="$(basename "$MEDIA_DIR")"
  mkdir -p "$MEDIA_PARENT"
  if [[ -d "$MEDIA_DIR" ]]; then
    PRE_DIR="$MEDIA_RESTORE_DIR/pre-restore"
    mkdir -p "$PRE_DIR"
    PRE="$PRE_DIR/media-$(date -u +%Y%m%dT%H%M%SZ).tar.gz"
    tar -C "$MEDIA_PARENT" -czf "$PRE" "$MEDIA_BASE"
    echo "Live media was preserved at: $PRE"
  fi
  rm -rf -- "$MEDIA_DIR"
  tar -C "$MEDIA_PARENT" -xzf "$BACKUP/media.tar.gz"
  echo "Media restored over live directory: $MEDIA_DIR"
else
  STAGE="$MEDIA_RESTORE_DIR/$STAMP"
  mkdir -p "$STAGE"
  tar -C "$STAGE" -xzf "$BACKUP/media.tar.gz"
  echo "Media extracted to staging directory: $STAGE"
fi
