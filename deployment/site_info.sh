#!/bin/bash
# Informations publiques du site (encart « Les données du projet ») : version déployée et
# journal des changements, écrits dans frontend/generated/ (ignoré par git), seul dossier
# du dépôt visible dans le conteneur du frontend. Le site les lit à chaque requête : pas
# de rebuild quand seul le CHANGELOG change.
#
# Lancé par deployment/update.sh après chaque mise à jour, et par make site-info.
# N'écrit rien de propre à l'installation (ni chemin, ni machine) : le contenu est public.
set -euo pipefail

cd "$(dirname "$0")/.."
target=frontend/generated
mkdir -p "$target"

# Tag exact (v2026.12.11.2) ou dernier tag suivi du nombre de commits (v2026.12.11.2-3-gabc1234).
version="$(git describe --tags --match 'v[0-9]*' 2>/dev/null || true)"
commit="$(git rev-parse HEAD)"
committed_at="$(git log -1 --format=%cI HEAD)"

tmp="$(mktemp "$target/.version.XXXXXX")"
printf '{"version": "%s", "commit": "%s", "committed_at": "%s"}\n' \
    "$version" "$commit" "$committed_at" > "$tmp"
chmod 644 "$tmp"
mv "$tmp" "$target/version.json"

tmp="$(mktemp "$target/.changelog.XXXXXX")"
cp CHANGELOG.md "$tmp"
chmod 644 "$tmp"
mv "$tmp" "$target/CHANGELOG.md"
