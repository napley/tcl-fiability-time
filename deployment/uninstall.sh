#!/bin/bash
# Désinstallation des unités et de la règle polkit du projet (root : sudo bash deployment/uninstall.sh).
# Les données, les sauvegardes, les identifiants et l'utilisateur tcl sont conservés.
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "À lancer avec sudo." >&2; exit 1; }

echo "=== Désinstallation de la collecte et de l'agrégation TCL ==="

UNITS=(tcl-auto-update.timer tcl-auto-update.service tcl-shapes-archive.timer tcl-shapes-archive.service tcl-db-backup.timer tcl-db-backup.service
       tcl-aggregate.timer tcl-aggregate.service tcl-pipeline.service tcl-update.service
       tcl-collect.service tcl-collect-vehicles.service tcl-notify-failure@.service
       tcl-collect-start.timer tcl-collect-stop.timer tcl-collect-stop.service)

echo "--- Arrêt des services et des timers ---"
for unit in "${UNITS[@]}"; do
    systemctl disable --now "$unit" 2>/dev/null || true
done

echo "--- Suppression des unités systemd et de la règle polkit ---"
for unit in "${UNITS[@]}"; do
    rm -f "/etc/systemd/system/$unit"
done
rm -f /etc/polkit-1/rules.d/50-tcl.rules

echo "--- Rechargement de systemd ---"
systemctl daemon-reload

echo ""
echo "=== Désinstallation terminée ==="
echo "Conservés : données collectées, sauvegardes de la base, /etc/tcl-collect/credentials,"
echo "utilisateur tcl (sudo userdel tcl pour le retirer, après avoir rendu les fichiers à un autre propriétaire)."
