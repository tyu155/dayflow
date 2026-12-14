#!/usr/bin/env sh
# Run from the project root. Creates a timestamped PostgreSQL dump.
set -eu
mkdir -p backups
stamp=$(date +%Y-%m-%d_%H-%M-%S)
docker compose exec -T db pg_dump -U dayflow -d dayflow > "backups/dayflow_${stamp}.sql"
echo "Backup saved: backups/dayflow_${stamp}.sql"
