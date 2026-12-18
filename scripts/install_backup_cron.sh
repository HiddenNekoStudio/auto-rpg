#!/usr/bin/env bash
set -euo pipefail

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
hour="${BACKUP_CRON_HOUR:-3}"
minute="${BACKUP_CRON_MINUTE:-15}"
if [[ ! "${hour}" =~ ^[0-9]{1,2}$ || "${hour}" -gt 23 || ! "${minute}" =~ ^[0-9]{1,2}$ || "${minute}" -gt 59 ]]; then
  echo "BACKUP_CRON_HOUR must be 0–23 and BACKUP_CRON_MINUTE 0–59." >&2
  exit 2
fi

mkdir -p "${repo_dir}/logs"
marker="# tg_autorpg_postgres_backup"
printf -v backup_script_q '%q' "${repo_dir}/scripts/backup_postgres.sh"
printf -v backup_log_q '%q' "${repo_dir}/logs/backup.log"
job="${minute} ${hour} * * * ${backup_script_q} >> ${backup_log_q} 2>&1 ${marker}"
current="$(crontab -l 2>/dev/null || true)"
updated="$(printf '%s\n' "${current}" | sed "/${marker//\//\\/}$/d")"
{
  [[ -z "${updated}" ]] || printf '%s\n' "${updated}"
  printf '%s\n' "${job}"
} | crontab -
echo "Daily PostgreSQL backup scheduled at ${hour}:${minute} local time."
