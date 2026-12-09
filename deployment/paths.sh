# Chemins de l'installation, partagés par bootstrap.sh et install.sh (fichier sourcé).
# Entrée : PROJECT_DIR. Sortie : DATA_DIR, VEHICLES_DIR, STATE_DIR, PROTECT_HOME,
# SYSTEMD_DIR, CONFIG_DIR, CREDENTIALS_FILE, POLKIT_RULE, PROJECT_ENV, TCL_USER.
#
# Dossiers des données (comme avant cette version) : TCL_DATA_DIR et TCL_VEHICLES_DIR de
# l'environnement, sinon ceux du service déjà installé (ancienne unité avec --output-dir,
# ou nouvelle avec TCL_DATA_DIR=/TCL_VEHICLES_DIR=), sinon data/tcl-passages et son
# voisin <TCL_DATA_DIR>-vehicles.

TCL_USER=tcl
# TCL_SYSTEMD_DIR : pour les tests seulement (unités d'un dossier temporaire).
SYSTEMD_DIR="${TCL_SYSTEMD_DIR:-/etc/systemd/system}"
CONFIG_DIR=/etc/tcl-collect
CREDENTIALS_FILE="$CONFIG_DIR/credentials"
POLKIT_RULE=/etc/polkit-1/rules.d/50-tcl.rules
# Dossier d'état des services : requêtes de recalcul et de mise à jour, HOME de tcl.
STATE_DIR=/var/lib/tcl
PROJECT_ENV="$PROJECT_DIR/.env"

installed_dir() {
    # $1 : unité installée ; $2 : variable d'environnement de la nouvelle unité.
    local unit="$SYSTEMD_DIR/$1"
    [ -f "$unit" ] || return 0
    local found
    found="$(grep -oP -- "${2}=\\K[^\" ]+" "$unit" | head -n 1 || true)"
    [ -n "$found" ] || found="$(grep -oP -- '--output-dir \K\S+' "$unit" | head -n 1 || true)"
    printf '%s' "$found"
}

DATA_DIR="${TCL_DATA_DIR:-$(installed_dir tcl-collect.service TCL_DATA_DIR)}"
DATA_DIR="${DATA_DIR:-$PROJECT_DIR/data/tcl-passages}"
DATA_DIR="${DATA_DIR%/}"

VEHICLES_DIR="${TCL_VEHICLES_DIR:-$(installed_dir tcl-collect-vehicles.service TCL_VEHICLES_DIR)}"
VEHICLES_DIR="${VEHICLES_DIR:-$DATA_DIR-vehicles}"
VEHICLES_DIR="${VEHICLES_DIR%/}"
case "$VEHICLES_DIR/" in
    "$DATA_DIR/"*) echo "❌ TCL_VEHICLES_DIR ($VEHICLES_DIR) ne doit pas être dans TCL_DATA_DIR." >&2; exit 1 ;;
esac

# ProtectHome= : « yes » masque /home, /root et /run/user ; « read-only » si le dépôt ou
# les données y sont (les dossiers en écriture restent ouverts par ReadWritePaths=).
PROTECT_HOME=yes
for path in "$PROJECT_DIR" "$DATA_DIR" "$VEHICLES_DIR"; do
    case "$path/" in
        /home/*|/root/*|/run/user/*) PROTECT_HOME=read-only ;;
    esac
done

# Premier dossier parent existant de $2 que l'utilisateur $1 ne peut pas traverser
# (droit x) ; rien si tous le sont. Les dossiers absents sont ignorés : ils seront
# créés par root (755). TCL_RUNUSER : pour les tests seulement.
untraversable_parent() {
    local user="$1" parent
    parent="$(dirname "$2")"
    while [ "$parent" != "/" ]; do
        if [ -d "$parent" ] && ! "${TCL_RUNUSER:-runuser}" -u "$user" -- test -x "$parent"; then
            printf '%s' "$parent"
            return 0
        fi
        parent="$(dirname "$parent")"
    done
}
