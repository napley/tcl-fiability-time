.DEFAULT_GOAL := help

PYTHON ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)
PYTHON_BOOTSTRAP ?= python3
COMPOSE ?= $(shell if command -v podman >/dev/null 2>&1 && podman compose version >/dev/null 2>&1; then printf '%s' 'podman compose'; elif command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then printf '%s' 'docker compose'; else printf '%s' '__compose_unavailable__'; fi)
FRONTEND_RUN = $(COMPOSE) run --rm --no-deps -T frontend

COLLECT_ARGS ?=
AGGREGATE_ARGS ?=
IMPORT_ARGS ?=
DETECT_GAPS_ARGS ?=
RECOMPRESS_ARGS ?=
DIAGNOSE_ARGS ?=
COMPARE_ARGS ?=
DIAGNOSE_SHAPES_ARGS ?=
DIAGNOSE_DETOURS_ARGS ?=
AUDIENCE_ARGS ?=
SHAPES_BACKFILL_ARGS ?=

.PHONY: help install update update-here install-units collect aggregate import pipeline pipeline-background detect-gaps recompress-archives recompress-vehicle-archives planned-offer gtfs-list gtfs-refresh gtfs-add gtfs-prune diagnose compare-positions shapes-archive diagnose-shapes diagnose-detours shapes-backfill test frontend-image frontend-install frontend-dev frontend-lint frontend-typecheck frontend-test frontend-build frontend-check check compose-check compose-config up site-info down status logs logs-db logs-frontend db-shell db-migrate db-sync-alerts db-backup db-restore audience

help:
	@printf '%s\n' \
	  'Usage: make <target> [VARIABLE=value]' \
	  '' \
	  'Setup and data:' \
	  '  install             Create .venv and install Python dependencies' \
	  '  update              Pull main, then restart only what changed (FORCE=1 to redo everything; server: via tcl-update.service)' \
	  '  install-units       Install systemd units and the polkit rule (root: sudo make install-units)' \
	  '  collect             Collect live TCL snapshots (COLLECT_ARGS="...")' \
	  '  aggregate           Aggregate JSON/.tar.gz (AGGREGATE_ARGS accepts --input-dir/--output-dir)' \
	  '  import              Import the aggregate into PostgreSQL (IMPORT_ARGS="...")' \
	  '  pipeline            Stream/import by service date (AGGREGATE_ARGS accepts --service-date or --service-date-from/--service-date-to)' \
	  '  pipeline-background Same as pipeline, detached in the systemd unit tcl-pipeline (logs: journalctl -u tcl-pipeline -f)' \
	  '  detect-gaps         Scan snapshot timestamps, including processed archives (DETECT_GAPS_ARGS="...")' \
	  '  recompress-archives Convert legacy .tar.gz daily archives to .tar.xz (RECOMPRESS_ARGS="--dry-run")' \
	  '  recompress-vehicle-archives Convert legacy .vm.tar vehicle archives to .vm.tar.xz (RECOMPRESS_ARGS="--dry-run")' \
	  '  gtfs-list           List archived GTFS versions and their validity periods' \
	  '  planned-offer       Planned trips vs the GTFS of a week before (PLANNED_OFFER_ARGS="--service-date-from … --service-date-to …")' \
	  '  gtfs-refresh        Download the published GTFS and archive it if it changed (.env or /etc/tcl-collect/credentials)' \
	  '  gtfs-add            Archive a past GTFS (GTFS_FILE=path.zip GTFS_FIRST_SEEN=YYYY-MM-DD)' \
	  '  gtfs-prune          Shrink replaced GTFS versions to the days they serve (dry run; GTFS_PRUNE_ARGS="--apply")' \
	  '  diagnose            Check feed hypotheses at trip endpoints (default: yesterday UTC; DIAGNOSE_ARGS="--date-from YYYY-MM-DD ...")' \
	  '  compare-positions   Compare E estimates with passages dated by vehicle positions (default: yesterday; COMPARE_ARGS="--lines T1,115 ...")' \
	  '  shapes-archive      Archive Grand Lyon WFS line shapes when they change' \
	  '  diagnose-shapes     Measure how well trips match WFS line shapes (DIAGNOSE_SHAPES_ARGS="--lines T1 --details")' \
	  '  diagnose-detours    Measure bus detours seen by GPS (DIAGNOSE_DETOURS_ARGS="--date-from 2026-12-09 --lines 115")' \
	  '  audience            Show the site audience counters (AUDIENCE_ARGS="--days 90")' \
	  '  shapes-backfill     Compute trip-pattern map segments for past days (SHAPES_BACKFILL_ARGS="--date-from 2026-12-01 --date-to 2026-12-20")' \
	  '  test                Run the Python unit tests' \
	  '' \
	  'Frontend:' \
	  '  frontend-image      Build the frontend image (npm dependencies stay in Docker)' \
	  '  frontend-install    Install frontend dependencies in its container volume' \
	  '  frontend-dev        Run the Next.js Compose service in the foreground' \
	  '  frontend-lint       Run ESLint in a one-off container' \
	  '  frontend-typecheck  Run the TypeScript check in a one-off container' \
	  '  frontend-test       Run the frontend unit tests in a one-off container' \
	  '  frontend-build      Build Next.js in an isolated one-off container' \
	  '  frontend-check      Run frontend checks in containers' \
	  '  check               Run Python tests and frontend checks' \
	  '' \
	  'Compose (auto: Podman first, then Docker; override with COMPOSE="docker compose"):' \
	  '  compose-config      Validate the Compose configuration' \
	  '  up                  Build and start PostgreSQL and Next.js' \
	  '  site-info           Write the deployed version and changelog for the site' \
	  '  down                Stop services without deleting persistent data' \
	  '  status              Show service status' \
	  '  logs                Follow all service logs' \
	  '  logs-db             Follow PostgreSQL logs' \
	  '  logs-frontend       Follow Next.js logs' \
	  '  db-shell            Open a PostgreSQL shell in the db container' \
	  '  db-migrate          Apply missing database schema migrations (no import)' \
	  '  db-sync-alerts      Rebuild service_alerts from all alert snapshots (preview; CONFIRM=oui to write)' \
	  '  db-backup           Dump the database (pg_dump -Fc) to TCL_DATA_DIR/backups/postgres, keep 14' \
	  '  db-restore          Replace the database with BACKUP_FILE=path.dump (CONFIRM=oui)'

install:
	$(PYTHON_BOOTSTRAP) -m venv .venv
	./.venv/bin/python -m pip install -r requirements.txt

# Mise à jour : git pull puis seulement ce que les fichiers modifiés exigent
# (voir deployment/update.sh) ; FORCE=1 pour tout refaire. Sur le serveur (unités sous
# tcl), elle tourne dans tcl-update.service : sous tcl, avec accès à Docker, sans sudo
# (règle polkit) ; le journal de ce passage est affiché à la fin.
TCL_STATE_DIR ?= /var/lib/tcl
TCL_UNITS_INSTALLED = $(shell grep -qs 'deployment/run.sh' /etc/systemd/system/tcl-collect.service && echo oui)

# Journal du passage filtré par l'heure de départ : une unité oneshot terminée peut être
# déchargée, son InvocationID n'est alors plus lisible. La demande FORCE n'est déposée que
# si aucune mise à jour ne tourne, et retirée si le démarrage échoue.
update:
ifeq ($(TCL_UNITS_INSTALLED),oui)
	@if systemctl is-active --quiet tcl-update.service; then \
	  echo "Une mise à jour tourne déjà (journalctl -u tcl-update -f)."; exit 1; fi
	@if [ -n "$(FORCE)" ]; then touch "$(TCL_STATE_DIR)/update-force"; fi
	@since=$$(date +%s); systemctl start tcl-update.service; status=$$?; \
	  if [ $$status -ne 0 ]; then rm -f "$(TCL_STATE_DIR)/update-force"; fi; \
	  journalctl --no-pager -o cat -u tcl-update.service --since "@$$since"; \
	  exit $$status
else
	@$(MAKE) --no-print-directory update-here
endif

update-here: compose-check
	COMPOSE="$(COMPOSE)" FORCE="$(FORCE)" bash deployment/update.sh

# Unités systemd et règle polkit (root) : après la création de tcl (doc/exploitation.md), puis à chaque
# modification des unités signalée par make update.
install-units:
	bash deployment/install.sh

collect:
	$(PYTHON) scripts/collect_tcl_passages.py $(COLLECT_ARGS)

aggregate:
	$(PYTHON) scripts/aggregate_tcl_passages.py $(AGGREGATE_ARGS)

import:
	$(PYTHON) scripts/import_to_db.py $(IMPORT_ARGS)

pipeline:
	$(PYTHON) scripts/aggregate_tcl_passages.py --daily-import $(AGGREGATE_ARGS)

# Recalcul détaché de la session (survit à la déconnexion SSH), mêmes réglages que
# tcl-aggregate.service ; un second lancement est refusé tant que le premier tourne.
# Sur le serveur : demande écrite dans TCL_STATE_DIR (arguments validés par
# scripts/pipeline_request.py), puis tcl-pipeline.service, sans sudo (règle polkit).
# Ailleurs : unité temporaire systemd-run (sudo), comme avant.
pipeline-background:
ifeq ($(TCL_UNITS_INSTALLED),oui)
	@if systemctl is-active --quiet tcl-pipeline.service; then \
	  echo "Un recalcul tourne déjà (journalctl -u tcl-pipeline -f ; arrêt : systemctl stop tcl-pipeline)."; exit 1; fi
	$(PYTHON) scripts/pipeline_request.py write "$(TCL_STATE_DIR)/pipeline-request.json" $(AGGREGATE_ARGS)
	systemctl start --no-block tcl-pipeline.service
	@echo "Journal : journalctl -u tcl-pipeline -f    État : systemctl status tcl-pipeline    Arrêt : systemctl stop tcl-pipeline"
else
	sudo systemd-run --unit=tcl-pipeline --collect --working-directory=$(CURDIR) \
	  --property=Nice=10 --property=IOSchedulingClass=idle \
	  --property=EnvironmentFile=-/etc/tcl-collect/credentials --setenv=PYTHONUNBUFFERED=1 \
	  $(abspath $(PYTHON)) -u $(CURDIR)/scripts/aggregate_tcl_passages.py --daily-import $(AGGREGATE_ARGS)
	@echo "Journal : journalctl -u tcl-pipeline -f    État : systemctl status tcl-pipeline    Arrêt : sudo systemctl stop tcl-pipeline"
endif

detect-gaps:
	$(PYTHON) scripts/collection_gaps.py $(DETECT_GAPS_ARGS)

recompress-archives:
	$(PYTHON) scripts/recompress_archives.py $(RECOMPRESS_ARGS)

recompress-vehicle-archives:
	$(PYTHON) scripts/collect_vehicle_positions.py --convert-archives $(RECOMPRESS_ARGS)

gtfs-list:
	$(PYTHON) scripts/gtfs_versions.py list

# Offre prévue face à la version du GTFS d'une semaine avant, sans relancer le pipeline :
# PLANNED_OFFER_ARGS="--service-date-from 2026-12-01 --service-date-to 2026-12-10" (--dry-run : sans écrire).
planned-offer:
	$(PYTHON) scripts/planned_offer.py $(PLANNED_OFFER_ARGS)

diagnose:
	$(PYTHON) scripts/diagnose_journeys.py $(DIAGNOSE_ARGS)

compare-positions:
	$(PYTHON) scripts/compare_positions.py $(COMPARE_ARGS)

shapes-archive:
	$(PYTHON) scripts/shapes_archive.py

diagnose-shapes:
	$(PYTHON) scripts/diagnose_shapes.py $(DIAGNOSE_SHAPES_ARGS)

diagnose-detours:
	$(PYTHON) scripts/diagnose_detours.py $(DIAGNOSE_DETOURS_ARGS)

audience:
	$(PYTHON) scripts/audience_report.py $(AUDIENCE_ARGS)

shapes-backfill:
	$(PYTHON) scripts/pattern_shapes.py $(SHAPES_BACKFILL_ARGS)

gtfs-refresh:
	$(PYTHON) scripts/gtfs_versions.py refresh

gtfs-add:
	$(PYTHON) scripts/gtfs_versions.py add "$(GTFS_FILE)" --first-seen "$(GTFS_FIRST_SEEN)"

# Versions remplacées réduites aux jours qu'elles servent (ROADMAP, étape 13) ; simulation
# par défaut, GTFS_PRUNE_ARGS="--apply" pour remplacer les archives (sous tcl).
gtfs-prune:
	$(PYTHON) scripts/gtfs_prune.py $(GTFS_PRUNE_ARGS)

test:
	$(PYTHON) -m unittest discover -v

frontend-image: compose-check
	$(COMPOSE) build frontend

frontend-install: frontend-image
	$(FRONTEND_RUN) npm ci

frontend-dev: compose-check site-info
	$(COMPOSE) up --build frontend

frontend-lint: frontend-install
	$(FRONTEND_RUN) npm run lint

frontend-typecheck: frontend-install
	$(FRONTEND_RUN) npm run typecheck

frontend-test: frontend-install
	$(FRONTEND_RUN) npm test

frontend-build: frontend-install
	$(COMPOSE) run --rm --no-deps -T -e NODE_ENV=production -e NEXT_BUILD_DIR=.next-make-build frontend sh -c 'set -e; backup_dir=$$(mktemp -d); cp next-env.d.ts "$$backup_dir/next-env.d.ts"; cp tsconfig.json "$$backup_dir/tsconfig.json"; trap '\''cp "$$backup_dir/next-env.d.ts" next-env.d.ts; cp "$$backup_dir/tsconfig.json" tsconfig.json; rm -rf "$$backup_dir" .next-make-build'\'' EXIT; npm run build'

frontend-check: frontend-lint frontend-typecheck frontend-test frontend-build

check: test frontend-check

compose-check:
	@if [ "$(COMPOSE)" = "__compose_unavailable__" ]; then \
	  printf '%s\n' 'Erreur : ni « podman compose » ni « docker compose » n’est disponible.'; \
	  printf '%s\n' 'Installez un moteur Compose ou choisissez-en un avec COMPOSE="commande compose".'; \
	  exit 1; \
	fi

compose-config: compose-check
	$(COMPOSE) config

up: compose-config site-info
	$(COMPOSE) up --build -d

# Version et journal des changements affichés par le site (fait aussi par make update).
site-info:
	bash deployment/site_info.sh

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

db-migrate:
	$(PYTHON) scripts/import_to_db.py --migrate-only

db-sync-alerts:
	$(PYTHON) scripts/aggregate_tcl_passages.py --sync-alerts $(if $(filter oui,$(CONFIRM)),--apply,)

db-backup: compose-check
	COMPOSE="$(COMPOSE)" BACKUP_DIR="$(BACKUP_DIR)" BACKUP_KEEP="$(BACKUP_KEEP)" bash deployment/db_backup.sh

# Remplace toute la base : à lancer agrégation et recalcul arrêtés.
db-restore: compose-check
	@test -n "$(BACKUP_FILE)" || { printf '%s\n' 'Indiquez la sauvegarde : make db-restore BACKUP_FILE=chemin.dump CONFIRM=oui'; exit 1; }
	@test -f "$(BACKUP_FILE)" || { printf '%s\n' 'Fichier introuvable : $(BACKUP_FILE)'; exit 1; }
	@test "$(CONFIRM)" = "oui" || { printf '%s\n' 'Cette commande remplace toute la base par $(BACKUP_FILE). Relancez avec CONFIRM=oui.'; exit 1; }
	$(COMPOSE) exec -T db sh -c 'exec pg_restore --clean --if-exists --no-owner --no-privileges -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"' < "$(BACKUP_FILE)"
