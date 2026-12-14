# Run from the project root. Can be scheduled daily in Windows Task Scheduler.
$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Force -Path "backups" | Out-Null
$stamp = Get-Date -Format "yyyy-MM-dd_HH-mm-ss"
docker compose exec -T db pg_dump -U dayflow -d dayflow | Out-File -Encoding utf8 "backups/dayflow_$stamp.sql"
Write-Host "Backup saved: backups/dayflow_$stamp.sql"
