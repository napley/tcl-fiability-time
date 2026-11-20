#!/bin/bash
# Installation du service de collecte TCL sur Ubuntu Server
# À exécuter avec sudo sur le serveur cible
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
SYSTEMD_DIR="/etc/systemd/system"
CREDENTIALS_DIR="/etc/tcl-collect"

echo "=== Installation de la collecte TCL ==="
echo "Répertoire du projet : $PROJECT_DIR"

# Vérifier que Python 3 est installé
if ! command -v python3 &>/dev/null; then
    echo "Erreur : python3 n'est pas installé."
    exit 1
fi
echo "Python 3 : $(python3 --version)"

# Copier les fichiers systemd
echo ""
echo "--- Installation des unités systemd ---"
sudo cp "$SCRIPT_DIR/tcl-collect.service" "$SYSTEMD_DIR/"
sudo cp "$SCRIPT_DIR/tcl-collect-start.timer" "$SYSTEMD_DIR/"
sudo cp "$SCRIPT_DIR/tcl-collect-stop.service" "$SYSTEMD_DIR/"
sudo cp "$SCRIPT_DIR/tcl-collect-stop.timer" "$SYSTEMD_DIR/"

# Adapter le chemin du projet dans le service (WorkingDirectory et ExecStart)
sudo sed -i "s|/chemin/vers/tcl-fiability-time|$PROJECT_DIR|g" \
    "$SYSTEMD_DIR/tcl-collect.service"

echo "Fichiers copiés dans $SYSTEMD_DIR"

# Créer le fichier de credentials
echo ""
echo "--- Configuration des identifiants API ---"
sudo mkdir -p "$CREDENTIALS_DIR"
sudo chmod 700 "$CREDENTIALS_DIR"

if [ -f "$CREDENTIALS_DIR/credentials" ]; then
    echo "Fichier $CREDENTIALS_DIR/credentials existe déjà — non modifié."
else
    sudo touch "$CREDENTIALS_DIR/credentials"
    sudo chmod 600 "$CREDENTIALS_DIR/credentials"
    echo "Fichier créé : $CREDENTIALS_DIR/credentials"
    echo ""
    echo "⚠️  IMPORTANT : ajoutez vos identifiants dans ce fichier :"
    echo "   sudo nano $CREDENTIALS_DIR/credentials"
    echo ""
    echo "   GRANDLYON_API_USERNAME=votre_identifiant"
    echo "   GRANDLYON_API_PASSWORD=votre_mot_de_passe"
fi

# Recharger systemd
echo ""
echo "--- Rechargement de systemd ---"
sudo systemctl daemon-reload

# Activer les timers
echo ""
echo "--- Activation des timers ---"
sudo systemctl enable tcl-collect-start.timer
sudo systemctl enable tcl-collect-stop.timer

# Vérifier si on est dans la plage de collecte (4h30-1h)
CURRENT_HOUR=$(date +%H)
CURRENT_MIN=$(date +%M)
CURRENT_TIME=$((CURRENT_HOUR * 60 + CURRENT_MIN))
START_TIME=$((4 * 60 + 30))   # 4h30 = 270 min
END_TIME=60                    # 1h00 = 60 min

IN_RANGE=false
if [ "$CURRENT_HOUR" -ge 1 ] && [ "$CURRENT_HOUR" -lt 4 ]; then
    # Entre 1h et 4h : nuit, hors plage
    IN_RANGE=false
elif [ "$CURRENT_HOUR" -ge 4 ] && [ "$CURRENT_HOUR" -lt 24 ]; then
    # De 4h à minuit : dans la plage
    IN_RANGE=true
elif [ "$CURRENT_HOUR" -eq 0 ] && [ "$CURRENT_MIN" -ge 0 ]; then
    # 0h00 à 0h59 : dans la plage (jusqu'à 1h)
    IN_RANGE=true
fi

if [ "$IN_RANGE" = true ]; then
    echo ""
    echo "⏰ Nous sommes dans la plage de collecte (4h30-1h00)."
    echo "   Démarrage immédiat du service..."
    sudo systemctl start tcl-collect.service
else
    echo ""
    echo "⏰ Nous sommes hors plage de collecte."
    echo "   Le service démarrera automatiquement à 04h30."
fi

# Vérification finale
echo ""
echo "=== État des services ==="
echo ""
echo "--- Service tcl-collect ---"
sudo systemctl status tcl-collect.service --no-pager || true
echo ""
echo "--- Timer de démarrage (04h30) ---"
systemctl list-timers --no-pager tcl-collect-start.timer || true
echo ""
echo "--- Timer d'arrêt (01h00) ---"
systemctl list-timers --no-pager tcl-collect-stop.timer || true

echo ""
echo "=== Installation terminée ==="
echo ""
echo "Commandes utiles :"
echo "  sudo systemctl status tcl-collect.service    # État du service"
echo "  journalctl -u tcl-collect.service -f         # Logs en temps réel"
echo "  sudo systemctl start tcl-collect.service     # Démarrer manuellement"
echo "  sudo systemctl stop tcl-collect.service      # Arrêter manuellement"
echo "  systemctl list-timers                        # Voir les prochains déclenchements"
echo ""
echo "Pour désinstaller :"
echo "  sudo bash $SCRIPT_DIR/uninstall.sh"
