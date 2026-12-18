#!/usr/bin/env bash
set -euo pipefail

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
backup_dir="${BACKUP_DIR:-${repo_dir}/backups}"
retention_days="${BACKUP_RETENTION_DAYS:-14}"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
archive="${backup_dir}/autorpg-${stamp}.dump"

mkdir -p "${backup_dir}"
chmod 700 "${backup_dir}"
docker compose -f "${repo_dir}/docker-compose.yml" exec -T postgres \
  pg_dump -U autorpg -d autorpg -Fc > "${archive}"
test -s "${archive}"
chmod 600 "${archive}"
if command -v sha256sum >/dev/null 2>&1; then
  (cd "${backup_dir}" && sha256sum "$(basename "${archive}")") > "${archive}.sha256"
elif command -v shasum >/dev/null 2>&1; then
  (cd "${backup_dir}" && shasum -a 256 "$(basename "${archive}")") > "${archive}.sha256"
else
  echo "Install sha256sum or shasum to write a backup checksum." >&2
  exit 1
fi
find "${backup_dir}" -type f -name 'autorpg-*.dump' -mtime "+${retention_days}" -delete
find "${backup_dir}" -type f -name 'autorpg-*.dump.sha256' -mtime "+${retention_days}" -delete
printf 'Backup created: %s\n' "${archive}"
