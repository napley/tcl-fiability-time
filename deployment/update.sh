#!/bin/bash
# Mise à jour du projet (make update) : ne redémarre que ce que les fichiers modifiés
# par le git pull exigent.
#
# - frontend : le dossier frontend/ est monté dans le conteneur. En mode développement
#   (FRONTEND_MODE du .env), Next.js recharge seul les .tsx/.css ; en mode production,
#   tout changement sous frontend/ redémarre le conteneur, qui refait le build. Dépendances npm et image ne sont refaites
#   que si package.json, package-lock.json ou le Dockerfile changent ; le conteneur
#   n'est recréé que si sa configuration change (docker-compose.yml, next.config.mjs).
#   Version déployée et CHANGELOG copiés dans frontend/generated/ (site_info.sh), lus
#   par le site à chaque requête.
# - Python : dépendances réinstallées si requirements.txt change.
# - systemd : collecte redémarrée si scripts/, deployment/run.sh ou requirements.txt
#   changent (elle tourne en continu et ne prendrait pas le nouveau code), sans sudo
#   (règle polkit du groupe tcl). Une modification des unités, de la règle polkit ou des
#   scripts d'installation n'est pas appliquée : elle demande sudo make install-units.
#
# Sur le serveur, ce script tourne sous tcl dans tcl-update.service (make update) ;
# ailleurs, directement (make update-here).
# Variables : COMPOSE et MAKE (fournies par le Makefile), FORCE=1 pour tout refaire,
# UPDATE_REF=<tag> pour avancer main jusqu'à ce tag au lieu de git pull (déploiement
# automatique, scripts/auto_update.py).
set -euo pipefail

# Tout le script est dans main(), appelée à la dernière ligne : bash lit ainsi le fichier
# en entier avant de l'exécuter, alors que git pull peut le remplacer en cours de route.
main() {
    if id tcl &>/dev/null && [ "$(id -un)" != tcl ]; then
        echo "Sur ce serveur, la mise à jour tourne sous tcl : lancez « make update » (service tcl-update)." >&2
        exit 1
    fi

    COMPOSE="${COMPOSE:-docker compose}"
    MAKE="${MAKE:-make}"
    FORCE="${FORCE:-}"
    UPDATE_REF="${UPDATE_REF:-}"

    old_head="$(git rev-parse HEAD)"
    if [ -n "$UPDATE_REF" ]; then
        if [ "$(git rev-parse --abbrev-ref HEAD)" != main ]; then
            echo "UPDATE_REF : le dépôt doit être sur main." >&2
            exit 1
        fi
        git fetch --tags origin
        git merge --ff-only "refs/tags/$UPDATE_REF^{commit}"
    else
        git pull --ff-only
    fi
    new_head="$(git rev-parse HEAD)"

    # Version et journal des changements affichés par le site, même sans nouveau commit.
    bash deployment/site_info.sh

    if [ "$old_head" = "$new_head" ] && [ -z "$FORCE" ]; then
        echo "Déjà à jour ($new_head) : rien à redémarrer. FORCE=1 pour tout refaire."
        $COMPOSE up -d   # relance les conteneurs s'ils étaient arrêtés, sans les recréer
        exit 0
    fi

    if [ -n "$FORCE" ]; then
        changed="FORCE"
    else
        changed="$(git diff --name-only "$old_head" "$new_head")"
        echo "Fichiers modifiés :"
        echo "$changed" | sed 's/^/  /'
    fi

    frontend_mode() {
        # FRONTEND_MODE du .env (le dernier l'emporte, comme pour Compose), development par défaut.
        local mode
        mode="$(sed -n 's/^FRONTEND_MODE=//p' .env 2>/dev/null | tail -n 1 | tr -d "\"' ")"
        echo "${mode:-development}"
    }

    touches() {
        # Vrai si un fichier modifié correspond au motif (expression régulière étendue).
        [ "$changed" = "FORCE" ] || echo "$changed" | grep -Eq "$1"
    }

    if touches '^requirements\.txt$' || [ ! -x .venv/bin/python ]; then
        echo "→ Dépendances Python"
        "$MAKE" install
    fi

    if touches '^(scripts/import_to_db\.py|postgres/)'; then
        # Avant le frontend : il lit les nouvelles colonnes dès le rechargement à chaud.
        echo "→ Base : migrations du schéma"
        $COMPOSE up -d db
        "$MAKE" db-migrate
    fi

    if touches '^frontend/(package\.json|package-lock\.json|Dockerfile)$'; then
        echo "→ Frontend : dépendances npm et image (arrêt de quelques dizaines de secondes)"
        $COMPOSE stop frontend
        "$MAKE" frontend-install
        $COMPOSE up --build -d
    elif touches '^(docker-compose\.yml|frontend/next\.config\.mjs)$'; then
        echo "→ Conteneurs : configuration modifiée"
        $COMPOSE up -d
        $COMPOSE restart frontend
    elif [ "$(frontend_mode)" = production ] && touches '^frontend/'; then
        echo "→ Frontend (mode production) : reconstruction, site indisponible environ une minute"
        $COMPOSE up -d
        $COMPOSE restart frontend
    else
        echo "→ Frontend : rechargé à chaud par Next.js (ou inchangé), pas de redémarrage"
        $COMPOSE up -d
    fi

    if grep -qs 'deployment/run.sh' /etc/systemd/system/tcl-collect.service; then
        if touches '^deployment/(.*\.(service|timer)|tcl\.rules|install\.sh|paths\.sh)$'; then
            echo "⚠️  Unités systemd ou règle polkit modifiées : relisez le changement, puis lancez"
            echo "   sudo make install-units   (non appliqué automatiquement : demande root)"
        fi
        if touches '^(scripts/|deployment/run\.sh$|requirements\.txt$)'; then
            echo "→ Collecte redémarrée pour le nouveau code (une capture peut manquer)"
            systemctl restart tcl-collect.service tcl-collect-vehicles.service
        else
            echo "→ Services systemd : code de collecte inchangé, pas de redémarrage"
        fi
    elif [ -f /etc/systemd/system/tcl-collect.service ]; then
        # Anciennes unités, en root (avant la migration vers l'utilisateur tcl).
        if touches '^(scripts/|deployment/|requirements\.txt$)'; then
            echo "⚠️  Anciennes unités en root : migration vers l'utilisateur tcl à faire"
            echo "   (doc/exploitation.md, « Installation sur un serveur »). En attendant, collecte redémarrée (sudo)."
            sudo systemctl restart tcl-collect.service tcl-collect-vehicles.service
        else
            echo "→ Services systemd : code de collecte inchangé, pas de redémarrage"
        fi
    else
        echo "→ Services systemd non installés : étape ignorée"
    fi
}

main "$@"
exit $?
