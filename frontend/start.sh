#!/bin/sh
# Démarrage du conteneur frontend selon FRONTEND_MODE (variable du .env, via Compose) :
# - development (défaut) : next dev, rechargement à chaud du dossier monté ;
# - production : next build puis next start (site indisponible pendant le build,
#   environ une minute ; sans indicateur ni messages d'erreur détaillés de Next.js).
set -e

case "${FRONTEND_MODE:-development}" in
  production)
    export NODE_ENV=production
    npm run build
    exec npm run start
    ;;
  development)
    export NODE_ENV=development
    exec npm run dev
    ;;
  *)
    echo "FRONTEND_MODE inconnu : « ${FRONTEND_MODE} » (attendu : development ou production)" >&2
    exit 1
    ;;
esac
