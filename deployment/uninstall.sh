#!/bin/bash
# Désinstallation du service de collecte TCL
# À exécuter avec sudo
set -euo pipefail

echo "=== Désinstallation de la collecte TCL ==="

# Arrêter le service et les timers
echo "--- Arrêt du service et des timers ---"
sudo systemctl stop tcl-collect.service 2>/dev/null || true
sudo systemctl disable tcl-collect-start.timer 2>/dev/null || true
sudo systemctl disable tcl-collect-stop.timer 2>/dev/null || true

# Supprimer les fichiers systemd
echo "--- Suppression des unités systemd ---"
sudo rm -f /etc/systemd/system/tcl-collect.service
sudo rm -f /etc/systemd/system/tcl-collect-start.timer
sudo rm -f /etc/systemd/system/tcl-collect-stop.service
sudo rm -f /etc/systemd/system/tcl-collect-stop.timer

# Recharger systemd
echo "--- Rechargement de systemd ---"
sudo systemctl daemon-reload

echo ""
echo "=== Désinstallation terminée ==="
echo "Les données collectées dans data/tcl-passages/ sont conservées."
