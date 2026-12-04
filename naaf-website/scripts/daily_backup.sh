#!/usr/bin/env bash
# Run op de VPS, niet op Render. Schrijfstop duurt alleen tijdens de back-up.
set -Eeuo pipefail
cd "$(dirname "$0")/.."
command -v flock >/dev/null
command -v docker >/dev/null
exec 9>.naaf-backup.lock
flock -n 9 || { echo "Er loopt al een back-up."; exit 1; }
compose=(docker compose --profile mail --profile backup)
# Bouw vooraf, zodat uitvaltijd kort blijft. Geen web- of mailservice starten als die al offline was.
"${compose[@]}" build backup
mapfile -t running < <("${compose[@]}" ps --services --status running | grep -E '^(web|mail)$' || true)
restore() {
    if (("${#running[@]}" > 0)); then
        "${compose[@]}" start "${running[@]}"
    fi
}
trap restore EXIT
if (("${#running[@]}" > 0)); then
    "${compose[@]}" stop "${running[@]}"
fi
"${compose[@]}" run --rm --no-deps backup
restore
trap - EXIT
# Optionele tweede, externe bestemming bevat alleen al versleutelde archieven.
# Configureer rclone afzonderlijk; geen sleutels in git of dit script.
if [[ -n "${BACKUP_OFFSITE_REMOTE:-}" ]]; then
    command -v rclone >/dev/null
    rclone copy "${BACKUP_DIR:-./backups}" "$BACKUP_OFFSITE_REMOTE" --include '*.tar.gz.age'
fi
