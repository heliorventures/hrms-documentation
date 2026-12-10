#!/usr/bin/env bash
set -euo pipefail

if [[ "$#" -gt 0 ]]; then
  exec "$@"
fi

export BACKUP_CRON="${BACKUP_CRON-0 2 * * *}"
export BACKUP_TIMEZONE="${BACKUP_TIMEZONE-Asia/Kolkata}"
export BACKUP_RUN_ON_STARTUP="${BACKUP_RUN_ON_STARTUP-false}"
export BACKUP_SCHEDULE_ENABLED="${BACKUP_SCHEDULE_ENABLED-false}"
export BACKUP_SCHEDULE_REVIEWED="${BACKUP_SCHEDULE_REVIEWED-false}"

python3 /usr/local/lib/hrms-backup/backup_schedule.py
export TZ="${BACKUP_TIMEZONE}"

mkdir -p /backup/work /backup/rclone /run/backup-runner /var/log
cp "/usr/share/zoneinfo/${BACKUP_TIMEZONE}" /etc/localtime
echo "${BACKUP_TIMEZONE}" > /etc/timezone

if [[ "${BACKUP_SCHEDULE_ENABLED:-false}" != "true" ]]; then
  echo "Backup schedule inactive; operator duplicate-schedule/capacity review is required before activation"
  exec tail -f /dev/null
fi
export -p > /run/backup-runner/container.env
chmod 600 /run/backup-runner/container.env

cat > /etc/crontabs/root <<EOF
SHELL=/bin/bash
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
${BACKUP_CRON} . /run/backup-runner/container.env; /usr/local/bin/backup-now.sh >> /proc/1/fd/1 2>> /proc/1/fd/2
EOF

echo "Backup runner scheduled with cron: ${BACKUP_CRON}"

if [[ "${BACKUP_RUN_ON_STARTUP}" == "true" ]]; then
  echo "Running startup backup because BACKUP_RUN_ON_STARTUP=true"
  /usr/local/bin/backup-now.sh
fi

exec crond -f -l 8
