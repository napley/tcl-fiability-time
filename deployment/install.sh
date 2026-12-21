#!/bin/bash
# Installation des unités systemd et de la règle polkit du projet (root).
# Lancement : sudo make install-units (ou sudo bash deployment/install.sh), après la
# création de l'utilisateur tcl et le changement de propriétaire des données (commandes
# manuelles, une fois : doc/archives/plan-deploiement.md, étape 2, « Migration sur le serveur »).
#
# Les services tournent sous tcl, avec les protections de systemd ; les unités appellent
# deployment/run.sh, qui porte les réglages (intervalles, options) : seule une
# modification des unités ou de la règle polkit demande de relancer ce script.
#
# Variables facultatives : TCL_DATA_DIR, TCL_VEHICLES_DIR (voir deployment/paths.sh).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
# shellcheck source=deployment/paths.sh
source "$SCRIPT_DIR/paths.sh"

UNITS=(tcl-collect.service tcl-collect-vehicles.service tcl-aggregate.service tcl-aggregate.timer
       tcl-pipeline.service tcl-shapes-archive.service tcl-shapes-archive.timer
       tcl-db-backup.service tcl-db-backup.timer tcl-update.service tcl-notify-failure@.service
       tcl-auto-update.service tcl-auto-update.timer)

[ "$(id -u)" -eq 0 ] || { echo "À lancer en root : sudo make install-units" >&2; exit 1; }
if ! id "$TCL_USER" &>/dev/null; then
    echo "L'utilisateur $TCL_USER n'existe pas : créez-le d'abord (doc/archives/plan-deploiement.md, étape 2, « Migration sur le serveur »)" >&2
    exit 1
fi

echo "=== Installation des unités TCL ==="
echo "Projet : $PROJECT_DIR"
echo "Instantanés : $DATA_DIR"
echo "Positions des véhicules : $VEHICLES_DIR"
echo "ProtectHome : $PROTECT_HOME"
if [ ! -x "$PROJECT_DIR/.venv/bin/python" ]; then
    echo "⚠️  .venv absent : lancez « sudo -u $TCL_USER make install » (sinon python3 du système, sans psycopg)."
elif ! "$PROJECT_DIR/.venv/bin/python" -c "import psycopg" 2>/dev/null; then
    echo "⚠️  psycopg absent de .venv : l'import PostgreSQL échouera (sudo -u $TCL_USER make install)."
fi

# --- Alertes d'échec (tcl-notify-failure@) : courriel par /usr/sbin/sendmail, groupe msmtp.
# Sans eux, l'alerte échoue (visible dans le journal) mais les services tournent.
if [ ! -x /usr/sbin/sendmail ]; then
    echo "⚠️  /usr/sbin/sendmail absent : pas d'alerte par courriel en cas d'échec (relais msmtp-mta, doc/exploitation.md)."
fi
if ! getent group msmtp >/dev/null; then
    echo "⚠️  Groupe msmtp absent : tcl-notify-failure@ ne démarrera pas (configuration du relais, doc/exploitation.md)."
fi

# --- Ancienne collecte 04h30-01h00 : timers d'arrêt et de démarrage
for unit in tcl-collect-start.timer tcl-collect-stop.timer; do
    systemctl disable --now "$unit" 2>/dev/null || true
done
rm -f "$SYSTEMD_DIR/tcl-collect-start.timer" "$SYSTEMD_DIR/tcl-collect-stop.timer" \
      "$SYSTEMD_DIR/tcl-collect-stop.service"

# --- Identifiants : lus par systemd (root) pour les services, et par le groupe tcl
# pour les commandes make du compte d'exploitation.
install -d -m 750 -o root -g "$TCL_USER" "$CONFIG_DIR"
if [ ! -f "$CREDENTIALS_FILE" ]; then
    install -m 640 -o root -g "$TCL_USER" /dev/null "$CREDENTIALS_FILE"
    echo "Fichier créé : $CREDENTIALS_FILE"
    echo "⚠️  Ajoutez-y vos identifiants (sudo nano $CREDENTIALS_FILE) :"
    echo "   GRANDLYON_API_USERNAME=votre_identifiant"
    echo "   GRANDLYON_API_PASSWORD=votre_mot_de_passe"
else
    chown root:"$TCL_USER" "$CREDENTIALS_FILE"
    chmod 640 "$CREDENTIALS_FILE"
fi
install -d -m 2770 -o "$TCL_USER" -g "$TCL_USER" "$STATE_DIR"
# Dossiers des données : une unité dont un ReadWritePaths= manque ne démarre pas (226/NAMESPACE).
# Créés s'ils manquent ; un dossier existant n'est pas touché.
for directory in "$DATA_DIR" "$VEHICLES_DIR"; do
    if [ ! -d "$directory" ]; then
        install -d -m 755 -o "$TCL_USER" -g "$TCL_USER" "$directory"
        echo "Dossier créé : $directory"
    fi
done

# --- .env du projet : bascule 24 h/24 et dossier des données (lus par make)
if [ ! -f "$PROJECT_ENV" ]; then
    install -m 640 -o "$TCL_USER" -g "$TCL_USER" /dev/null "$PROJECT_ENV"
fi
if ! grep -q '^COLLECTION_PAUSE_UNTIL=' "$PROJECT_ENV"; then
    printf '\n# Fin de la pause de collecte 01:00-04:30 (collecte 24 h/24 ensuite)\nCOLLECTION_PAUSE_UNTIL=%s\n' \
        "$(date +%F)" >> "$PROJECT_ENV"
fi
if ! grep -q '^TCL_DATA_DIR=' "$PROJECT_ENV"; then
    printf '\n# Dossier unique des données collectées (captures, alertes, archives, GTFS)\nTCL_DATA_DIR=%s\n' \
        "$DATA_DIR" >> "$PROJECT_ENV"
elif [ "$(grep '^TCL_DATA_DIR=' "$PROJECT_ENV" | tail -1 | cut -d= -f2-)" != "$DATA_DIR" ]; then
    echo "⚠️  TCL_DATA_DIR du .env diffère du dossier des services ($DATA_DIR) : corrigez le .env."
fi
# Première installation : GTFS et état du rattrapage du projet copiés une fois.
if [ -d "$PROJECT_DIR/data/gtfs" ] && [ ! -e "$DATA_DIR/gtfs" ]; then
    cp -a "$PROJECT_DIR/data/gtfs" "$DATA_DIR/gtfs"
    chown -R "$TCL_USER:$TCL_USER" "$DATA_DIR/gtfs"
    echo "GTFS copié dans $DATA_DIR/gtfs ($PROJECT_DIR/data/gtfs peut être supprimé après vérification)."
fi
if [ -f "$PROJECT_DIR/data/daily_pipeline_state.json" ] && [ ! -e "$DATA_DIR/daily_pipeline_state.json" ]; then
    install -m 660 -o "$TCL_USER" -g "$TCL_USER" "$PROJECT_DIR/data/daily_pipeline_state.json" "$DATA_DIR/daily_pipeline_state.json"
    echo "État du rattrapage copié dans $DATA_DIR."
fi

# --- Unités et règle polkit
echo ""
echo "--- Unités systemd ---"
changed=()
for unit in "${UNITS[@]}"; do
    rendered="$(sed -e "s|@PROJECT_DIR@|$PROJECT_DIR|g" \
                    -e "s|@DATA_DIR@|$DATA_DIR|g" \
                    -e "s|@VEHICLES_DIR@|$VEHICLES_DIR|g" \
                    -e "s|@STATE_DIR@|$STATE_DIR|g" \
                    -e "s|@PROTECT_HOME@|$PROTECT_HOME|g" \
                    "$SCRIPT_DIR/$unit")"
    if [ ! -f "$SYSTEMD_DIR/$unit" ] || [ "$rendered" != "$(cat "$SYSTEMD_DIR/$unit")" ]; then
        printf '%s\n' "$rendered" > "$SYSTEMD_DIR/$unit"
        chmod 644 "$SYSTEMD_DIR/$unit"
        changed+=("$unit")
    fi
done
echo "Unités modifiées : ${changed[*]:-aucune}"
if command -v pkaction >/dev/null 2>&1 || [ -d /etc/polkit-1 ]; then
    install -d -m 755 "$(dirname "$POLKIT_RULE")"
    install -m 644 "$SCRIPT_DIR/tcl.rules" "$POLKIT_RULE"
    echo "Règle polkit : $POLKIT_RULE"
else
    echo "⚠️  polkit absent : démarrer ou relancer une unité demandera sudo (sudo apt install polkitd)."
fi
systemctl daemon-reload

systemctl enable tcl-collect.service tcl-collect-vehicles.service \
    tcl-aggregate.timer tcl-db-backup.timer tcl-shapes-archive.timer tcl-auto-update.timer
systemctl start tcl-aggregate.timer tcl-db-backup.timer tcl-shapes-archive.timer tcl-auto-update.timer
# Collecte : relancée seulement si son unité a changé (une capture peut manquer), sinon
# démarrée si elle était arrêtée (migration).
collectors=(tcl-collect.service tcl-collect-vehicles.service)
for unit in "${collectors[@]}"; do
    if [[ " ${changed[*]:-} " == *" $unit "* ]]; then
        echo "Relance de $unit (unité modifiée)"
        systemctl restart "$unit"
    else
        systemctl start "$unit"
    fi
done

echo ""
echo "=== État ==="
systemctl --no-pager --lines=0 status tcl-collect.service tcl-collect-vehicles.service || true
systemctl list-timers --no-pager tcl-aggregate.timer tcl-db-backup.timer tcl-shapes-archive.timer tcl-auto-update.timer || true

cat <<EOF

=== Installation terminée ===

Sans sudo (membres du groupe $TCL_USER, règle polkit) :
  journalctl -u tcl-collect.service -f           # collecte des passages
  journalctl -u tcl-collect-vehicles.service -f  # positions des véhicules
  systemctl start tcl-aggregate.service          # agrégation maintenant
  make pipeline-background AGGREGATE_ARGS=…      # recalcul détaché
  make update                                    # mise à jour du projet

Avec sudo (root) :
  sudo make install-units                        # après une modification des unités
  sudo bash $SCRIPT_DIR/uninstall.sh             # désinstaller
EOF
