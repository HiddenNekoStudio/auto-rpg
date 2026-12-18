#!/usr/bin/env bash
set -euo pipefail

if [[ "${1:-}" != "--confirm" || -z "${2:-}" ]]; then
  echo "Usage: $0 --confirm path/to/autorpg-YYYYMMDDTHHMMSSZ.dump" >&2
  echo "WARNING: this replaces database objects in the configured autorpg database." >&2
  exit 2
fi

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
archive="$(cd "$(dirname "$2")" && pwd)/$(basename "$2")"
if [[ ! -s "${archive}" ]]; then
  echo "Backup file is missing or empty: ${archive}" >&2
  exit 1
fi
if [[ -f "${archive}.sha256" ]]; then
  checksum_file="$(basename "${archive}").sha256"
  if command -v sha256sum >/dev/null 2>&1; then
    (cd "$(dirname "${archive}")" && sha256sum --check "${checksum_file}")
  elif command -v shasum >/dev/null 2>&1; then
    (cd "$(dirname "${archive}")" && shasum -a 256 --check "${checksum_file}")
  else
    echo "Install sha256sum or shasum to verify the backup checksum." >&2
    exit 1
  fi
fi

docker compose -f "${repo_dir}/docker-compose.yml" exec -T postgres \
  pg_restore -U autorpg -d autorpg --clean --if-exists --no-owner < "${archive}"
echo "Restore completed. Restart the application and verify the database health check."
