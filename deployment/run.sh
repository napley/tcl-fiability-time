#!/bin/bash
# Lanceur des services systemd (ExecStart=/bin/bash @PROJECT_DIR@/deployment/run.sh <service>).
#
# Les unités restent stables (utilisateur, protections, dossiers, horaires) ; les réglages
# qui changent (intervalles, options) sont ici, dans le dépôt : les modifier ne demande
# ni sudo ni réinstallation des unités, la mise à jour redémarre la collecte.
#
# Environnement fourni par l'unité : TCL_DATA_DIR, TCL_VEHICLES_DIR, TCL_STATE_DIR.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_DIR"

if [ "$(id -u)" -eq 0 ]; then
    echo "run.sh refuse de tourner en root : les services tournent sous l'utilisateur tcl." >&2
    exit 1
fi

if [ -x "$PROJECT_DIR/.venv/bin/python" ]; then
    PYTHON="$PROJECT_DIR/.venv/bin/python"
else
    PYTHON="$(command -v python3)"
fi
: "${TCL_DATA_DIR:?TCL_DATA_DIR manquant (fourni par l'unité systemd)}"
: "${TCL_VEHICLES_DIR:?TCL_VEHICLES_DIR manquant (fourni par l'unité systemd)}"
: "${TCL_STATE_DIR:=/var/lib/tcl}"

service="${1:-}"
case "$service" in
    collect)
        # Passages et alertes toutes les 2 min.
        exec "$PYTHON" -u scripts/collect_tcl_passages.py --interval 120 --output-dir "$TCL_DATA_DIR"
        ;;
    collect-vehicles)
        # Positions toutes les 30 s depuis le 09/12/2026 (60 s avant).
        exec "$PYTHON" -u scripts/collect_vehicle_positions.py --interval 30 --output-dir "$TCL_VEHICLES_DIR"
        ;;
    aggregate)
        # Chaque date de service close non encore importée (rattrapage inclus).
        # Fichiers temporaires dans CACHE_DIRECTORY (CacheDirectory= de l'unité).
        "$PYTHON" -u scripts/aggregate_tcl_passages.py --daily-import --catch-up \
            --output-dir "${CACHE_DIRECTORY:-$PROJECT_DIR/data}" \
            --input-dir "$TCL_DATA_DIR" --gtfs-dir "$TCL_DATA_DIR/gtfs" \
            --state-file "$TCL_DATA_DIR/daily_pipeline_state.json" \
            --vehicles-dir "$TCL_VEHICLES_DIR" --shapes-dir "$TCL_DATA_DIR/shapes" \
            --record-task aggregate
        # Tronçons des motifs de course pour la carte (V4) : journées récentes, motifs pas
        # encore calculés seulement ; un échec ne bloque pas la réduction du GTFS qui suit.
        "$PYTHON" -u scripts/pattern_shapes.py \
            --gtfs-dir "$TCL_DATA_DIR/gtfs" --shapes-dir "$TCL_DATA_DIR/shapes" \
            || echo "⚠ Tracés des motifs non calculés : voir les messages ci-dessus." >&2
        # Puis réduction des versions du GTFS remplacées (doc/calculs.md, « Réduction des versions passées »), dans le même
        # service : jamais pendant le téléchargement d'une version. Suppression définitive :
        # versions complètes gardées 30 jours après leur dernière date utile.
        exec "$PYTHON" -u scripts/gtfs_prune.py --apply --min-age-days 30 --gtfs-dir "$TCL_DATA_DIR/gtfs"
        ;;
    pipeline)
        # Recalcul demandé par make pipeline-background (arguments validés par le script).
        # Plage de dates : 3 journées calculées à la fois, une par processus (environ 1,1 Go
        # chacune) : à ajuster à la mémoire libre, la base, le site et la collecte gardent leur marge.
        PIPELINE_WORKERS=3 exec "$PYTHON" -u scripts/pipeline_request.py run "$TCL_STATE_DIR/pipeline-request.json"
        ;;
    shapes-archive)
        # Une copie par version : rien n'est écrit si les tracés n'ont pas changé.
        exec "$PYTHON" -u scripts/shapes_archive.py --output-dir "$TCL_DATA_DIR/shapes"
        ;;
    db-backup)
        exec make -C "$PROJECT_DIR" db-backup BACKUP_DIR="$TCL_DATA_DIR/backups/postgres"
        ;;
    update)
        # make update : pull et redémarrages ; FORCE=1 déposé par le Makefile.
        force=""
        if [ -f "$TCL_STATE_DIR/update-force" ]; then
            force=1
            rm -f "$TCL_STATE_DIR/update-force"
        fi
        # Verrou partagé avec la mise à jour automatique (gardé par make via le descripteur 9).
        exec 9>"$TCL_STATE_DIR/update.lock"
        if ! flock -n 9; then
            echo "Une mise à jour automatique est en cours : réessayez dans quelques minutes." >&2
            exit 1
        fi
        FORCE="$force" exec make -C "$PROJECT_DIR" update-here
        ;;
    auto-update)
        # Déploiement du dernier tag vAAAA.MM.JJ[.n] (tcl-auto-update.timer) ; décision,
        # verrou et courriels dans scripts/auto_update.py.
        exec "$PYTHON" -u scripts/auto_update.py --state-file "$TCL_STATE_DIR/auto-update.json"
        ;;
    notify-failure)
        # OnFailure= des unités : statut et fin du journal de l'unité en échec, par courriel
        # à root (relais du serveur, ex. msmtp ; /etc/aliases donne l'adresse réelle).
        unit="${TCL_FAILED_UNIT:?TCL_FAILED_UNIT manquant (instance de tcl-notify-failure@)}"
        subject="[$(uname -n)] Échec de $unit"
        {
            printf 'To: root\nSubject: =?UTF-8?B?%s?=\n' "$(printf '%s' "$subject" | base64 -w0)"
            printf 'MIME-Version: 1.0\nContent-Type: text/plain; charset=UTF-8\n\n'
            systemctl status --no-pager --lines=0 "$unit" || true
            echo
            journalctl -u "$unit" -n 40 --no-pager -o short-iso || true
        } | "${SENDMAIL:-/usr/sbin/sendmail}" -t
        echo "Alerte envoyée : $subject"
        ;;
    *)
        echo "Service inconnu : '$service' (collect, collect-vehicles, aggregate, pipeline, shapes-archive, db-backup, update, auto-update, notify-failure)" >&2
        exit 2
        ;;
esac
