.DEFAULT_GOAL := help

PYTHON ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)
PYTHON_BOOTSTRAP ?= python3
NPM ?= npm
COMPOSE ?= podman compose

COLLECT_ARGS ?=
AGGREGATE_ARGS ?=
IMPORT_ARGS ?=
DETECT_GAPS_ARGS ?=
DIAGNOSE_ARGS ?=

.PHONY: help install collect aggregate import pipeline detect-gaps gtfs-list gtfs-refresh diagnose test frontend-install frontend-dev frontend-lint frontend-typecheck frontend-build frontend-check check compose-config up down status logs logs-db logs-frontend db-shell

help:
	@printf '%s\n' \
	  'Usage: make <target> [VARIABLE=value]' \
	  '' \
	  'Setup and data:' \
	  '  install             Create .venv (Python) and install frontend dependencies if npm is available' \
	  '  collect             Collect live TCL snapshots (COLLECT_ARGS="...")' \
	  '  aggregate           Aggregate JSON/.tar.gz (AGGREGATE_ARGS accepts --input-dir/--output-dir)' \
	  '  import              Import the aggregate into PostgreSQL (IMPORT_ARGS="...")' \
	  '  pipeline            Stream/import by service date (AGGREGATE_ARGS accepts --service-date or --service-date-from/--service-date-to)' \
	  '  detect-gaps         Scan snapshot timestamps, including processed archives (DETECT_GAPS_ARGS="...")' \
	  '  gtfs-list           List archived GTFS versions and their validity periods' \
	  '  gtfs-refresh        Download the published GTFS and archive it if it changed (reads .env)' \
	  '  diagnose            Check feed hypotheses at trip endpoints (DIAGNOSE_ARGS="--date-from YYYY-MM-DD ...")' \
	  '  test                Run the Python unit tests' \
	  '' \
	  'Frontend:' \
	  '  frontend-install    Install frontend dependencies' \
	  '  frontend-dev        Run Next.js on the host' \
	  '  frontend-lint       Run ESLint' \
	  '  frontend-typecheck  Run the TypeScript check' \
	  '  frontend-build      Build the Next.js application' \
	  '  frontend-check      Run lint, typecheck, and build' \
	  '  check               Run Python tests and frontend checks' \
	  '' \
	  'Compose (default: podman compose; override with COMPOSE="docker compose"):' \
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
	@if command -v $(NPM) >/dev/null 2>&1; then \
	  $(NPM) ci --prefix frontend; \
	else \
	  echo "npm absent : dépendances du frontend non installées (inutile sur le serveur, le frontend tourne dans son conteneur)."; \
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
	set -a; [ ! -f .env ] || . ./.env; set +a; $(PYTHON) scripts/gtfs_versions.py refresh

test:
	$(PYTHON) -m unittest discover -v

frontend-install:
	$(NPM) ci --prefix frontend

frontend-dev:
	$(NPM) --prefix frontend run dev

frontend-lint:
	$(NPM) --prefix frontend run lint

frontend-typecheck:
	$(NPM) --prefix frontend run typecheck

frontend-build:
	$(NPM) --prefix frontend run build

frontend-check: frontend-lint frontend-typecheck frontend-build

check: test frontend-check

compose-config:
	$(COMPOSE) config

up: compose-config
	$(COMPOSE) up --build -d

down:
	$(COMPOSE) down

status:
	$(COMPOSE) ps

logs:
	$(COMPOSE) logs -f

logs-db:
	$(COMPOSE) logs -f db

logs-frontend:
	$(COMPOSE) logs -f frontend

db-shell:
	$(COMPOSE) exec db sh -lc 'exec psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"'