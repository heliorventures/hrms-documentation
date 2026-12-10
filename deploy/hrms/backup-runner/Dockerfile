ARG POSTGRES_MAJOR=16
FROM postgres:${POSTGRES_MAJOR}-alpine

RUN apk add --no-cache \
    bash \
    coreutils \
    findutils \
    gzip \
    python3 \
    rclone \
    tzdata \
    util-linux

COPY backup-entrypoint.sh /usr/local/bin/backup-entrypoint.sh
COPY backup-now.sh /usr/local/bin/backup-now.sh
COPY fleet_backup.py pg_backend.py isolated_restore.py backup_schedule.py /usr/local/lib/hrms-backup/

RUN chmod +x /usr/local/bin/backup-entrypoint.sh /usr/local/bin/backup-now.sh

ENTRYPOINT ["/usr/local/bin/backup-entrypoint.sh"]
