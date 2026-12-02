#!/bin/bash
# Sauvegarde de la base PostgreSQL (make db-backup, timer tcl-db-backup à 09:30).
#
# pg_dump au format personnalisé (-Fc, compressé) depuis le conteneur db, vérifié avec
# pg_restore --list, écrit sur le disque puis renommé : une sauvegarde interrompue ne
# remplace jamais une bonne. Les BACKUP_KEEP plus récentes sont conservées.
#
# Dossier : BACKUP_DIR, sinon <TCL_DATA_DIR>/backups/postgres (TCL_DATA_DIR lu dans
# l'environnement ou le .env du projet), sinon data/backups/postgres.
# La base se recalcule depuis les archives : cette sauvegarde évite des heures de
# recalcul, elle ne remplace pas la copie du dossier des données.
set -euo pipefail
cd "$(dirname "$0")/.."

COMPOSE="${COMPOSE:-docker compose}"
KEEP="${BACKUP_KEEP:-14}"

data_dir="${TCL_DATA_DIR:-}"
if [ -z "$data_dir" ] && [ -f .env ]; then
    # Lecture sans `source` : le .env n'est pas un script shell (voir scripts/env_files.py).
    data_dir="$( { grep -E '^(export )?TCL_DATA_DIR=' .env || true; } | tail -1 | cut -d= -f2- | sed -E "s/^[\"']|[\"']$//g")"
fi
backup_dir="${BACKUP_DIR:-${data_dir:-data}/backups/postgres}"
mkdir -p "$backup_dir"

target="$backup_dir/tclfiability-$(date +%Y%m%d-%H%M%S).dump"
temporary="$backup_dir/.$(basename "$target").tmp"
trap 'rm -f "$temporary"' EXIT

$COMPOSE exec -T db sh -c 'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$temporary"
# Archive lisible et complète (table des matières) avant de la garder.
$COMPOSE exec -T db pg_restore --list < "$temporary" > /dev/null
sync "$temporary"
mv "$temporary" "$target"
sync "$backup_dir"
echo "Sauvegarde : $target ($(du -h "$target" | cut -f1))"

# Rotation : noms horodatés, donc triés chronologiquement.
mapfile -t backups < <(find "$backup_dir" -maxdepth 1 -name 'tclfiability-*.dump' -type f | sort)
if [ "${#backups[@]}" -gt "$KEEP" ]; then
    for old in "${backups[@]:0:${#backups[@]}-KEEP}"; do
        rm -f -- "$old"
        echo "Supprimée (plus de $KEEP sauvegardes) : $old"
    done
fi
