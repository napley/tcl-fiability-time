#!/bin/bash
# Installation de la collecte TCL (24 h/24) et de l'agrégation quotidienne sur Ubuntu Server.
# À exécuter avec sudo sur le serveur cible.
#
# Variables facultatives :
#   TCL_DATA_DIR      dossier des instantanés collectés (défaut : valeur du service déjà
#                     installé, sinon <projet>/data/tcl-passages)
#   TCL_VEHICLES_DIR  positions des véhicules, hors de TCL_DATA_DIR (défaut : valeur du
#                     service déjà installé, sinon <TCL_DATA_DIR>-vehicles)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
SYSTEMD_DIR="/etc/systemd/system"
CONFIG_DIR="/etc/tcl-collect"
CREDENTIALS_FILE="$CONFIG_DIR/credentials"
PROJECT_ENV="$PROJECT_DIR/.env"

echo "=== Installation de la collecte et de l'agrégation TCL ==="
echo "Répertoire du projet : $PROJECT_DIR"

# --- Python : environnement virtuel du projet s'il existe (psycopg y est installé)
if [ -x "$PROJECT_DIR/.venv/bin/python" ]; then
    PYTHON="$PROJECT_DIR/.venv/bin/python"
elif command -v python3 &>/dev/null; then
    PYTHON="$(command -v python3)"
else
    echo "Erreur : python3 n'est pas installé."
    exit 1
fi
echo "Python : $PYTHON ($("$PYTHON" --version))"
if ! "$PYTHON" -c "import psycopg" 2>/dev/null; then
    echo "⚠️  psycopg absent pour $PYTHON : l'import PostgreSQL échouera."
    echo "   Lancez 'make install' dans $PROJECT_DIR puis relancez ce script."
fi

# --- Dossier des données : conserver celui du service existant
EXISTING_DATA_DIR=""
if [ -f "$SYSTEMD_DIR/tcl-collect.service" ]; then
    EXISTING_DATA_DIR="$(grep -oP -- '--output-dir \K\S+' "$SYSTEMD_DIR/tcl-collect.service" || true)"
fi
DATA_DIR="${TCL_DATA_DIR:-${EXISTING_DATA_DIR:-$PROJECT_DIR/data/tcl-passages}}"
echo "Instantanés : $DATA_DIR"
sudo mkdir -p "$DATA_DIR"
# Positions des véhicules : à côté de TCL_DATA_DIR, jamais dedans (le pipeline le parcourt).
EXISTING_VEHICLES_DIR=""
if [ -f "$SYSTEMD_DIR/tcl-collect-vehicles.service" ]; then
    EXISTING_VEHICLES_DIR="$(grep -oP -- '--output-dir \K\S+' "$SYSTEMD_DIR/tcl-collect-vehicles.service" || true)"
fi
VEHICLES_DIR="${TCL_VEHICLES_DIR:-${EXISTING_VEHICLES_DIR:-${DATA_DIR%/}-vehicles}}"
case "${VEHICLES_DIR%/}/" in
    "${DATA_DIR%/}/"*) echo "❌ TCL_VEHICLES_DIR ($VEHICLES_DIR) ne doit pas être dans TCL_DATA_DIR." >&2; exit 1 ;;
esac
echo "Positions des véhicules : $VEHICLES_DIR"
sudo mkdir -p "$VEHICLES_DIR"

# --- Ancienne collecte 04h30-01h00 : retirer les timers d'arrêt et de démarrage
echo ""
echo "--- Passage à la collecte 24 h/24 ---"
for unit in tcl-collect-start.timer tcl-collect-stop.timer; do
    sudo systemctl disable --now "$unit" 2>/dev/null || true
done
sudo rm -f "$SYSTEMD_DIR/tcl-collect-start.timer" \
           "$SYSTEMD_DIR/tcl-collect-stop.timer" \
           "$SYSTEMD_DIR/tcl-collect-stop.service"

# --- Identifiants et réglages
sudo mkdir -p "$CONFIG_DIR"
sudo chmod 700 "$CONFIG_DIR"
if [ ! -f "$CREDENTIALS_FILE" ]; then
    sudo install -m 600 /dev/null "$CREDENTIALS_FILE"
    echo "Fichier créé : $CREDENTIALS_FILE"
    echo "⚠️  Ajoutez-y vos identifiants (sudo nano $CREDENTIALS_FILE) :"
    echo "   GRANDLYON_API_USERNAME=votre_identifiant"
    echo "   GRANDLYON_API_PASSWORD=votre_mot_de_passe"
fi
# Date de bascule en 24 h/24, lue dans le .env par tous les lancements (systemd et make) :
# avant cette date, la collecte s'arrêtait de 01:00 à 04:30 et ces trous ne sont pas des
# coupures; après, tout trou de nuit est signalé.
if [ ! -f "$PROJECT_ENV" ]; then
    install -m 600 /dev/null "$PROJECT_ENV"
fi
if ! grep -q '^COLLECTION_PAUSE_UNTIL=' "$PROJECT_ENV"; then
    printf '\n# Fin de la pause de collecte 01:00-04:30 (collecte 24 h/24 ensuite)\nCOLLECTION_PAUSE_UNTIL=%s\n' \
        "$(date +%F)" >> "$PROJECT_ENV"
fi
echo "Bascule 24 h/24 : $(grep '^COLLECTION_PAUSE_UNTIL=' "$PROJECT_ENV") (dans $PROJECT_ENV)"

# --- Dossier unique des données collectées : captures, alertes, archives, GTFS, état
# Les commandes make le lisent dans le .env (TCL_DATA_DIR) ; les services le reçoivent
# en argument. Le GTFS et l'état du rattrapage du projet y sont copiés une fois.
if ! grep -q '^TCL_DATA_DIR=' "$PROJECT_ENV"; then
    printf '\n# Dossier unique des données collectées (captures, alertes, archives, GTFS)\nTCL_DATA_DIR=%s\n' \
        "$DATA_DIR" >> "$PROJECT_ENV"
elif [ "$(grep '^TCL_DATA_DIR=' "$PROJECT_ENV" | tail -1 | cut -d= -f2-)" != "$DATA_DIR" ]; then
    echo "⚠️  TCL_DATA_DIR du .env diffère du dossier des services ($DATA_DIR) : corrigez le .env."
fi
if [ -d "$PROJECT_DIR/data/gtfs" ] && [ ! -e "$DATA_DIR/gtfs" ]; then
    sudo cp -a "$PROJECT_DIR/data/gtfs" "$DATA_DIR/gtfs"
    echo "GTFS copié dans $DATA_DIR/gtfs ($PROJECT_DIR/data/gtfs peut être supprimé après vérification)."
fi
if [ -f "$PROJECT_DIR/data/daily_pipeline_state.json" ] && [ ! -e "$DATA_DIR/daily_pipeline_state.json" ]; then
    sudo cp -a "$PROJECT_DIR/data/daily_pipeline_state.json" "$DATA_DIR/daily_pipeline_state.json"
    echo "État du rattrapage copié dans $DATA_DIR."
fi

# --- Unités systemd
echo ""
echo "--- Installation des unités systemd ---"
for unit in tcl-collect.service tcl-collect-vehicles.service tcl-aggregate.service \
            tcl-aggregate.timer tcl-db-backup.service tcl-db-backup.timer \
            tcl-shapes-archive.service tcl-shapes-archive.timer; do
    sed -e "s|@PROJECT_DIR@|$PROJECT_DIR|g" \
        -e "s|@DATA_DIR@|$DATA_DIR|g" \
        -e "s|@VEHICLES_DIR@|$VEHICLES_DIR|g" \
        -e "s|@PYTHON@|$PYTHON|g" \
        "$SCRIPT_DIR/$unit" | sudo tee "$SYSTEMD_DIR/$unit" >/dev/null
done
sudo systemctl daemon-reload
sudo systemctl enable --now tcl-collect.service
sudo systemctl restart tcl-collect.service
sudo systemctl enable --now tcl-collect-vehicles.service
sudo systemctl restart tcl-collect-vehicles.service
sudo systemctl enable --now tcl-aggregate.timer
sudo systemctl enable --now tcl-db-backup.timer
sudo systemctl enable --now tcl-shapes-archive.timer

echo ""
echo "=== État ==="
sudo systemctl status tcl-collect.service tcl-collect-vehicles.service --no-pager || true
systemctl list-timers --no-pager tcl-aggregate.timer tcl-db-backup.timer tcl-shapes-archive.timer || true

cat <<EOF

=== Installation terminée ===

Commandes utiles :
  journalctl -u tcl-collect.service -f        # Logs de la collecte
  journalctl -u tcl-collect-vehicles.service -f  # Logs des positions des véhicules
  journalctl -u tcl-aggregate.service         # Logs de l'agrégation quotidienne
  journalctl -u tcl-shapes-archive.service    # Logs de l'archive des tracés
  sudo systemctl start tcl-aggregate.service  # Lancer l'agrégation maintenant
  systemctl list-timers tcl-aggregate.timer   # Prochaine agrégation

Pour désinstaller :
  sudo bash $SCRIPT_DIR/uninstall.sh
EOF
