#!/bin/bash
# Amorçage du serveur (root, une fois ; idempotent) : utilisateur tcl, propriétaire des
# données et du dépôt, identifiants lisibles par le groupe tcl, puis install.sh.
# Lancement : sudo bash deployment/bootstrap.sh
#
# Rien ne change avant que toutes les vérifications soient passées (polkit, groupe
# docker, accès de tcl aux dossiers). Voir doc/plan-deploiement.md, étape 2.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
# shellcheck source=deployment/paths.sh
source "$SCRIPT_DIR/paths.sh"
ADMIN="${SUDO_USER:-}"

[ "$(id -u)" -eq 0 ] || { echo "À lancer avec sudo : sudo bash deployment/bootstrap.sh" >&2; exit 1; }

echo "=== Amorçage : utilisateur $TCL_USER ==="
echo "Projet : $PROJECT_DIR"
echo "Instantanés : $DATA_DIR"
echo "Positions des véhicules : $VEHICLES_DIR"

# --- Vérifications, avant toute modification
problems=0
if ! command -v pkaction >/dev/null 2>&1; then
    echo "❌ polkit absent : sans lui, démarrer une unité demande sudo. Installez-le : sudo apt install polkitd" >&2
    problems=1
fi
if ! getent group docker >/dev/null; then
    echo "❌ groupe docker absent : la sauvegarde et la mise à jour en ont besoin (Docker installé ?)." >&2
    problems=1
fi
# tcl doit traverser les dossiers parents du dépôt et des données (droit x), par exemple
# un dossier personnel en 750 l'en empêche.
user_created=0
if ! id "$TCL_USER" &>/dev/null; then
    useradd --system --user-group --home-dir "$STATE_DIR" --no-create-home \
        --shell /usr/sbin/nologin "$TCL_USER"
    user_created=1
    echo "Utilisateur $TCL_USER créé."
fi
for target in "$PROJECT_DIR" "$DATA_DIR" "$VEHICLES_DIR"; do
    blocked="$(untraversable_parent "$TCL_USER" "$target")"
    if [ -n "$blocked" ]; then
        echo "❌ $TCL_USER ne peut pas traverser $blocked (droits $(stat -c '%A %U:%G' "$blocked"))." >&2
        echo "   Déplacez le dossier hors de ce chemin (par exemple sous /srv/tcl) ou donnez le droit" >&2
        echo "   de traversée : sudo setfacl -m u:$TCL_USER:x $blocked" >&2
        problems=1
    fi
done
for unit in tcl-aggregate.service tcl-pipeline.service; do
    if systemctl is-active --quiet "$unit"; then
        echo "❌ $unit tourne : attendez la fin du calcul (journalctl -u $unit -f)." >&2
        problems=1
    fi
done
if [ "$problems" -ne 0 ]; then
    if [ "$user_created" -eq 1 ]; then
        userdel "$TCL_USER" 2>/dev/null || true
        echo "Utilisateur $TCL_USER retiré (rien d'autre n'a été modifié)."
    fi
    exit 1
fi

# --- Dossiers et propriétaires
echo ""
echo "--- Propriétaires (peut prendre plusieurs minutes sur des mois d'archives) ---"
# Collecte et timers arrêtés pendant le changement : un fichier écrit entre-temps par une
# ancienne unité (root : collecte, tracés à 07:30, agrégation à 09:00, sauvegarde à
# 09:30) resterait à root. install.sh relance tout sous tcl.
TIMERS=(tcl-aggregate.timer tcl-db-backup.timer tcl-shapes-archive.timer)
systemctl stop "${TIMERS[@]}" tcl-shapes-archive.service tcl-db-backup.service \
    tcl-collect.service tcl-collect-vehicles.service 2>/dev/null || true
trap 'echo "❌ Amorçage interrompu : relance de la collecte et des timers." >&2; systemctl start tcl-collect.service tcl-collect-vehicles.service "${TIMERS[@]}" || true' ERR
install -d -m 2770 -o "$TCL_USER" -g "$TCL_USER" "$STATE_DIR"
mkdir -p "$DATA_DIR" "$VEHICLES_DIR"
for target in "$DATA_DIR" "$VEHICLES_DIR" "$PROJECT_DIR"; do
    echo "  $target"
    chown -R "$TCL_USER:$TCL_USER" "$target"
    # Lecture par le groupe (compte d'exploitation) ; écriture par tcl seulement.
    chmod -R g+rX "$target"
done
[ ! -f "$PROJECT_ENV" ] || chmod 640 "$PROJECT_ENV"

# --- Compte d'exploitation : groupe tcl (données, identifiants, règle polkit) et
# systemd-journal (journaux des services, qui écrivent dans le journal système).
if [ -n "$ADMIN" ] && [ "$ADMIN" != root ]; then
    groups="$TCL_USER"
    getent group systemd-journal >/dev/null && groups="$groups,systemd-journal"
    usermod -aG "$groups" "$ADMIN"
    echo "$ADMIN ajouté aux groupes $groups (effectif à la prochaine connexion)."
fi

# --- Unités, règle polkit et identifiants
bash "$SCRIPT_DIR/install.sh"

cat <<EOF

=== Amorçage terminé ===
Les services tournent sous $TCL_USER. Pour les commandes qui écrivent dans le dépôt ou
les données : sudo -u $TCL_USER make … (par exemple sudo -u $TCL_USER make install).
Vérifications : doc/plan-deploiement.md, étape 2, « Migration sur le serveur ».
EOF
