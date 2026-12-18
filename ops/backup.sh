#!/usr/bin/env bash
# Daily backup of the AI service (documentation Part G, 36.6): uploads, Qdrant, Redis. Keeps 14 days.
# cron: 0 3 * * * /home/sawaflix/apps/ZILA-AI/ops/backup.sh >> /home/sawaflix/apps/backups/zila-ai-daily/backup.log 2>&1
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="${BACKUP_DIR:-$HOME/apps/backups/zila-ai-daily}"
DEST="$ROOT/$(date +%F)"
umask 077
mkdir -p "$DEST"

# Qdrant: take a snapshot, copy it out, then remove it from the container's disk
docker compose exec -T api python - <<'PY' > "$DEST/.snap"
from app.config import settings
from app.core.vectorstore import client
print(client.create_snapshot(settings.collection).name)
PY
SNAP="$(tail -n 1 "$DEST/.snap")"; rm -f "$DEST/.snap"
docker compose cp "qdrant:/qdrant/snapshots/course_content/$SNAP" "$DEST/qdrant.snapshot" 2>/dev/null \
  || docker compose cp "qdrant:/qdrant/storage/snapshots/course_content/$SNAP" "$DEST/qdrant.snapshot"
docker compose exec -T api python -c "import sys; from app.config import settings; from app.core.vectorstore import client; client.delete_snapshot(settings.collection, sys.argv[1])" "$SNAP"

# Redis: a consistent dump; uploads: the original files
docker compose exec -T redis sh -c 'redis-cli --rdb /tmp/backup.rdb >/dev/null && cat /tmp/backup.rdb && rm -f /tmp/backup.rdb' > "$DEST/redis.rdb"
docker compose exec -T api tar czf - -C /data uploads > "$DEST/uploads.tgz"

# Never leave an empty file looking like a good backup
for f in qdrant.snapshot redis.rdb uploads.tgz; do [ -s "$DEST/$f" ] || { echo "$(date -Is) FAILED: $f is empty"; exit 1; }; done

# Only this script's own dated folders are ever removed
find "$ROOT" -mindepth 1 -maxdepth 1 -type d -name '20??-??-??' -mtime +14 -exec rm -rf {} +
echo "$(date -Is) ok $(du -sh "$DEST" | cut -f1)"
