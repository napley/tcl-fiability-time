#!/bin/bash
# Désinstallation de la collecte et de l'agrégation TCL
# À exécuter avec sudo
set -euo pipefail

echo "=== Désinstallation de la collecte et de l'agrégation TCL ==="

echo "--- Arrêt des services et des timers ---"
for unit in tcl-shapes-archive.timer tcl-shapes-archive.service tcl-db-backup.timer tcl-db-backup.service \
            tcl-aggregate.timer tcl-aggregate.service tcl-collect.service tcl-collect-vehicles.service \
            tcl-collect-start.timer tcl-collect-stop.timer; do
    sudo systemctl disable --now "$unit" 2>/dev/null || true
done

echo "--- Suppression des unités systemd ---"
sudo rm -f /etc/systemd/system/tcl-collect.service \
           /etc/systemd/system/tcl-collect-vehicles.service \
           /etc/systemd/system/tcl-aggregate.service \
           /etc/systemd/system/tcl-aggregate.timer \
           /etc/systemd/system/tcl-db-backup.service \
           /etc/systemd/system/tcl-db-backup.timer \
           /etc/systemd/system/tcl-shapes-archive.service \
           /etc/systemd/system/tcl-shapes-archive.timer \
           /etc/systemd/system/tcl-collect-start.timer \
           /etc/systemd/system/tcl-collect-stop.service \
           /etc/systemd/system/tcl-collect-stop.timer

echo "--- Rechargement de systemd ---"
sudo systemctl daemon-reload

echo ""
echo "=== Désinstallation terminée ==="
echo "Les données collectées, les sauvegardes de la base et /etc/tcl-collect/credentials sont conservés."
