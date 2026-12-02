.DEFAULT_GOAL := help

PYTHON ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)
PYTHON_BOOTSTRAP ?= python3
COMPOSE ?= $(shell if command -v podman >/dev/null 2>&1 && podman compose version >/dev/null 2>&1; then printf '%s' 'podman compose'; elif command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then printf '%s' 'docker compose'; else printf '%s' '__compose_unavailable__'; fi)
FRONTEND_RUN = $(COMPOSE) run --rm --no-deps -T frontend

COLLECT_ARGS ?=
AGGREGATE_ARGS ?=
IMPORT_ARGS ?=
DETECT_GAPS_ARGS ?=
DIAGNOSE_ARGS ?=

.PHONY: help install update collect aggregate import pipeline detect-gaps gtfs-list gtfs-refresh gtfs-add diagnose test frontend-image frontend-install frontend-dev frontend-lint frontend-typecheck frontend-build frontend-check check compose-check compose-config up down status logs logs-db logs-frontend db-shell

help:
	@printf '%s\n' \
	  'Usage: make <target> [VARIABLE=value]' \
	  '' \
	  'Setup and data:' \
	  '  install             Create .venv and install Python dependencies' \
	  '  update              Pull main, then refresh Python deps, frontend and systemd services' \
	  '  collect             Collect live TCL snapshots (COLLECT_ARGS="...")' \
	  '  aggregate           Aggregate JSON/.tar.gz (AGGREGATE_ARGS accepts --input-dir/--output-dir)' \
	  '  import              Import the aggregate into PostgreSQL (IMPORT_ARGS="...")' \
	  '  pipeline            Stream/import by service date (AGGREGATE_ARGS accepts --service-date or --service-date-from/--service-date-to)' \
	  '  detect-gaps         Scan snapshot timestamps, including processed archives (DETECT_GAPS_ARGS="...")' \
	  '  gtfs-list           List archived GTFS versions and their validity periods' \
	  '  gtfs-refresh        Download the published GTFS and archive it if it changed (.env or /etc/tcl-collect/credentials)' \
	  '  gtfs-add            Archive a past GTFS (GTFS_FILE=path.zip GTFS_FIRST_SEEN=YYYY-MM-DD)' \
	  '  diagnose            Check feed hypotheses at trip endpoints (DIAGNOSE_ARGS="--date-from YYYY-MM-DD ...")' \
	  '  test                Run the Python unit tests' \
	  '' \
	  'Frontend:' \
	  '  frontend-image      Build the frontend image (npm dependencies stay in Docker)' \
	  '  frontend-install    Install frontend dependencies in its container volume' \
	  '  frontend-dev        Run the Next.js Compose service in the foreground' \
	  '  frontend-lint       Run ESLint in a one-off container' \
	  '  frontend-typecheck  Run the TypeScript check in a one-off container' \
	  '  frontend-build      Build Next.js in an isolated one-off container' \
	  '  frontend-check      Run frontend checks in containers' \
	  '  check               Run Python tests and frontend checks' \
	  '' \
	  'Compose (auto: Podman first, then Docker; override with COMPOSE="docker compose"):' \
	  '  compose-config      Validate the Compose configuration' \
	  '  up                  Build and start PostgreSQL and Next.js' \
	  '  down                Stop services without deleting persistent data' \
	  '  status              Show service status' \
	  '  logs                Follow all service logs' \
	  '  logs-db             Follow PostgreSQL logs' \
	  '  logs-frontend       Follow Next.js logs' \
	  '  db-shell            Open a PostgreSQL shell in the db container'

install:
	$(PYTHON_BOOTSTRAP) -m venv .venv
	./.venv/bin/python -m pip install -r requirements.txt

# Mise à jour complète : code, dépendances, conteneurs et services systemd.
# Les étapes suivantes passent par $(MAKE) pour utiliser le Makefile mis à jour.
update: compose-check
	git pull --ff-only
	$(MAKE) install
	$(COMPOSE) stop frontend
	$(MAKE) frontend-install
	$(COMPOSE) up --build -d
	@if [ -f /etc/systemd/system/tcl-collect.service ]; then \
	  printf '%s\n' 'Services systemd : réinstallation des unités et redémarrage de la collecte (sudo).'; \
	  sudo bash deployment/install.sh; \
	else \
	  printf '%s\n' 'Services systemd non installés : étape ignorée.'; \
	fi

collect:
	$(PYTHON) scripts/collect_tcl_passages.py $(COLLECT_ARGS)

aggregate:
	$(PYTHON) scripts/aggregate_tcl_passages.py $(AGGREGATE_ARGS)

import:
	$(PYTHON) scripts/import_to_db.py $(IMPORT_ARGS)

pipeline:
	$(PYTHON) scripts/aggregate_tcl_passages.py --daily-import $(AGGREGATE_ARGS)

detect-gaps:
	$(PYTHON) scripts/collection_gaps.py $(DETECT_GAPS_ARGS)

gtfs-list:
	$(PYTHON) scripts/gtfs_versions.py list

diagnose:
	$(PYTHON) scripts/diagnose_journeys.py $(DIAGNOSE_ARGS)

gtfs-refresh:
	$(PYTHON) scripts/gtfs_versions.py refresh

gtfs-add:
	$(PYTHON) scripts/gtfs_versions.py add "$(GTFS_FILE)" --first-seen "$(GTFS_FIRST_SEEN)"

test:
	$(PYTHON) -m unittest discover -v

frontend-image: compose-check
	$(COMPOSE) build frontend

frontend-install: frontend-image
	$(FRONTEND_RUN) npm ci

frontend-dev: compose-check
	$(COMPOSE) up --build frontend

frontend-lint: frontend-install
	$(FRONTEND_RUN) npm run lint

frontend-typecheck: frontend-install
	$(FRONTEND_RUN) npm run typecheck

frontend-build: frontend-install
	$(COMPOSE) run --rm --no-deps -T -e NODE_ENV=production -e NEXT_BUILD_DIR=.next-make-build frontend sh -c 'set -e; backup_dir=$$(mktemp -d); cp next-env.d.ts "$$backup_dir/next-env.d.ts"; cp tsconfig.json "$$backup_dir/tsconfig.json"; trap '\''cp "$$backup_dir/next-env.d.ts" next-env.d.ts; cp "$$backup_dir/tsconfig.json" tsconfig.json; rm -rf "$$backup_dir" .next-make-build'\'' EXIT; npm run build'

frontend-check: frontend-lint frontend-typecheck frontend-build

check: test frontend-check

compose-check:
	@if [ "$(COMPOSE)" = "__compose_unavailable__" ]; then \
	  printf '%s\n' 'Erreur : ni « podman compose » ni « docker compose » n’est disponible.'; \
	  printf '%s\n' 'Installez un moteur Compose ou choisissez-en un avec COMPOSE="commande compose".'; \
	  exit 1; \
	fi

compose-config: compose-check
	$(COMPOSE) config

up: compose-config
	$(COMPOSE) up --build -d

down: compose-check
	$(COMPOSE) down

status: compose-check
	$(COMPOSE) ps

logs: compose-check
	$(COMPOSE) logs -f

logs-db: compose-check
	$(COMPOSE) logs -f db

logs-frontend: compose-check
	$(COMPOSE) logs -f frontend

db-shell: compose-check
	$(COMPOSE) exec db sh -lc 'exec psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"'