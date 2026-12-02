#!/bin/bash
# Mise à jour du projet (make update) : ne redémarre que ce que les fichiers modifiés
# par le git pull exigent.
#
# - frontend : en mode développement, le dossier frontend/ est monté dans le conteneur
#   et Next.js recharge seul les .tsx/.css. Dépendances npm et image ne sont refaites
#   que si package.json, package-lock.json ou le Dockerfile changent ; le conteneur
#   n'est recréé que si sa configuration change (docker-compose.yml, next.config.mjs).
# - Python : dépendances réinstallées si requirements.txt change.
# - systemd : unités réinstallées et collecte redémarrée si scripts/ ou deployment/
#   changent (la collecte tourne en continu et ne prendrait pas le nouveau code).
#
# Variables : COMPOSE et MAKE (fournies par le Makefile), FORCE=1 pour tout refaire.
set -euo pipefail

COMPOSE="${COMPOSE:-docker compose}"
MAKE="${MAKE:-make}"
FORCE="${FORCE:-}"

old_head="$(git rev-parse HEAD)"
git pull --ff-only
new_head="$(git rev-parse HEAD)"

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
else
    echo "→ Frontend : rechargé à chaud par Next.js, pas de redémarrage"
    $COMPOSE up -d
fi

if [ -f /etc/systemd/system/tcl-collect.service ]; then
    if touches '^(scripts/|deployment/|requirements\.txt$)'; then
        echo "→ Services systemd : réinstallation des unités et redémarrage de la collecte (sudo)"
        sudo bash deployment/install.sh
    else
        echo "→ Services systemd : code de collecte inchangé, pas de redémarrage"
    fi
else
    echo "→ Services systemd non installés : étape ignorée"
fi
