# tcl-fiability-time

Tableau de bord de fiabilité du réseau TCL (Transports en Commun Lyonnais) et de Rhônexpress.

Le projet collecte toutes les 2 minutes les prochains passages temps réel publiés par data.grandlyon.com, les rapproche des horaires théoriques (GTFS), calcule chaque jour des statistiques horaires par ligne et des fiches par course, les importe dans PostgreSQL et les affiche dans une grille Next.js.

**Documentation** — ce README est la référence unique du fonctionnement. Les autres documents :

| Fichier | Contenu |
|---|---|
| [`ROADMAP.md`](ROADMAP.md) | État, prochaines étapes, V2 (positions des véhicules), V3 (détail par arrêt), V4 (carte) |
| [`doc/api-donnees-grand-lyon.md`](doc/api-donnees-grand-lyon.md) | Format réel des trois sources, du tracé des lignes, des annexes SIRI Lite / NeTEx et des données de bus-tracker.fr (GTFS enrichi, GTFS-RT, historique), extraits, hypothèses ouvertes |
| [`doc/plan-v2.md`](doc/plan-v2.md) | Plan d’implémentation pas à pas de la V2 (départ et arrivée mesurés par la position des véhicules) |
| [`doc/plan-v3.md`](doc/plan-v3.md) | Plan d’implémentation pas à pas de la V3 (détail d’une course arrêt par arrêt) |
| [`doc/plan-v4.md`](doc/plan-v4.md) | Plan d’implémentation pas à pas de la V4 (carte de la course) |
| [`AGENTS.md`](AGENTS.md) | Consignes pour les agents qui modifient le code |

## Sommaire

1. [État du projet](#état-du-projet)
2. [Architecture](#architecture)
3. [Arborescence](#arborescence)
4. [Démarrage rapide](#démarrage-rapide)
5. [Sources de données](#sources-de-données)
6. [Collecte](#collecte)
7. [Calculs](#calculs)
8. [Agrégation et import](#agrégation-et-import)
9. [GTFS et versions](#gtfs-et-versions)
10. [Alertes trafic](#alertes-trafic)
11. [Coupures de collecte](#coupures-de-collecte)
12. [Base de données](#base-de-données)
13. [Frontend](#frontend)
14. [Déploiement sur le serveur](#déploiement-sur-le-serveur)
15. [Configuration](#configuration)
16. [Tests et vérifications](#tests-et-vérifications)
17. [Licence](#licence)

## État du projet

La V1 est implémentée :

- collecte 24 h/24 et agrégation quotidienne en Python sur l’hôte (services systemd), mise à jour en une commande (`make update`) ;
- import PostgreSQL transactionnel par date de service, avec rattrapage des journées manquées ;
- GTFS versionné : chaque date de service est calculée avec la version en vigueur ce jour-là, rapprochement des courses par `trip_id` exact ;
- retards estimés au départ et à l’arrivée (repli jusqu’à 20 min avant le terminus), toutes les courses prévues affichées, vues ou non ;
- coupures de collecte détectées et classées par cause (serveur ou collecteur arrêté, API indisponible) ;
- PostgreSQL 16 et frontend Next.js dans deux services Docker Compose.

Les changements qui modifient les chiffres ou l’affichage sont datés dans le [journal des changements](CHANGELOG.md).

**Limite connue** : le versionnement du GTFS a commencé le 01/12/2026 et aucune version ne décrit novembre 2026 (voir [GTFS et versions](#gtfs-et-versions)). Les journées de novembre ne sont pas recalculables ; les calculs fiables commencent au 01/12/2026. La version en vigueur en novembre existe chez Transitland, mais son téléchargement est payant : récupération abandonnée le 11/12/2026, les journées de novembre gardent l’ancien calcul (voir [GTFS et versions](#gtfs-et-versions)). Suite du projet : [`ROADMAP.md`](ROADMAP.md).

## Architecture

Deux conteneurs Docker Compose (base et site) ; la collecte et les calculs tournent **sur l’hôte**, en Python (`.venv`), lancés par systemd.

```mermaid
flowchart LR
    subgraph API["data.grandlyon.com"]
        PAS["Prochains passages"]
        ALE["Alertes trafic"]
        GTFS["GTFS (horaires théoriques)"]
        VM["SIRI Lite Vehicle Monitoring"]
    end

    subgraph HOTE["Serveur : services systemd (Python, .venv)"]
        COL["tcl-collect.service<br/>passages 120 s, alertes à chaque cycle"]
        COLV["tcl-collect-vehicles.service<br/>positions 30 s (essai)"]
        AGR["tcl-aggregate.timer → .service<br/>05:30 (relance 12:00), agrégation et import"]
        BAK["tcl-db-backup.timer → .service<br/>06:00, sauvegarde"]
        DATA[("TCL_DATA_DIR<br/>captures, alertes, .error,<br/>archives .tar.xz, gtfs/, backups/")]
        VEH[("TCL_VEHICLES_DIR<br/>positions .vm.json.xz, .vm.tar.xz")]
    end

    subgraph COMPOSE["Docker Compose"]
        DB[("db : PostgreSQL 16<br/>127.0.0.1:5432<br/>volume tcl-fiability-postgres-data")]
        FE["frontend : Next.js (FRONTEND_MODE : dev ou build + start)<br/>127.0.0.1:3000 (FRONTEND_BIND)<br/>volumes node_modules, .next"]
    end

    NAV["Navigateur"]

    PAS --> COL
    ALE --> COL
    COL --> DATA
    VM --> COLV --> VEH
    GTFS --> AGR
    DATA --> AGR
    AGR -->|"import (localhost:5432)"| DB
    DB --> BAK -->|"pg_dump"| DATA
    FE -->|"DB_HOST=db (réseau Compose)"| DB
    NAV -->|"proxy HTTPS (nginx…) → 127.0.0.1:3000"| FE
```

| Élément | Où | Rôle |
|---|---|---|
| `db` | conteneur `postgres:16`, volume `tcl-fiability-postgres-data` | Statistiques, courses, alertes, coupures. Publiée sur `127.0.0.1:5432` seulement (importeur, `make db-shell`) ; schéma initial `postgres/init.sql`, migrations par l’importeur |
| `frontend` | conteneur Next.js en mode développement, dossier `frontend/` monté | Grille, panneaux et routes `/api/*` ; lit la base par le réseau interne de Compose (`DB_HOST=db`), avec un rôle en lecture seule si `FRONTEND_DB_USER` est défini ; port 3000 publié sur `127.0.0.1` seulement (`FRONTEND_BIND`), le site public passant par un proxy HTTPS |
| Collecte | hôte, `tcl-collect.service` | Passages et alertes vers `TCL_DATA_DIR`, archive quotidienne |
| Positions (essai) | hôte, `tcl-collect-vehicles.service` | Positions vers `TCL_VEHICLES_DIR`, hors de `TCL_DATA_DIR` |
| Agrégation | hôte, `tcl-aggregate.timer` (05:30, relance à 12:00) | Lit les captures et le GTFS, calcule et importe dans `db` (rattrapage des dates manquées), puis réduit les versions du GTFS remplacées depuis plus de 30 jours (`gtfs_prune.py`) |
| Tracés (V4) | hôte, `tcl-shapes-archive.timer` (07:30) | Archive les tracés des lignes du WFS Grand Lyon dans `TCL_DATA_DIR/shapes/` quand ils changent |
| Sauvegarde | hôte, `tcl-db-backup.timer` (06:00) | `pg_dump` de `db` vers `TCL_DATA_DIR/backups/postgres/` (14 dernières conservées) |

## Arborescence

```
tcl-fiability-time/
├── README.md, ROADMAP.md, AGENTS.md
├── doc/
│   ├── api-donnees-grand-lyon.md     # Format réel des sources (API, WFS, SIRI Lite, NeTEx, GTFS)
│   ├── plan-v2.md                    # Plan d'implémentation de la V2
│   ├── plan-v3.md                    # Plan d'implémentation de la V3
│   └── plan-v4.md                    # Plan d'implémentation de la V4
├── .env.example                      # Modèle de configuration (.env ignoré par Git)
├── Makefile                          # Toutes les commandes (make help)
├── requirements.txt                  # psycopg (import PostgreSQL)
├── docker-compose.yml                # PostgreSQL et Next.js (restart: unless-stopped)
├── postgres/init.sql                 # Schéma initial (migrations : scripts/import_to_db.py)
├── scripts/
│   ├── collect_tcl_passages.py       # Collecte toutes les 2 min, marqueurs .error, archivage quotidien
│   ├── collect_vehicle_positions.py  # Essai : positions des véhicules toutes les 30 s (hors TCL_DATA_DIR)
│   ├── aggregate_tcl_passages.py     # CLI de l'agrégation (export JSON, --daily-import, --catch-up, --sync-alerts)
│   ├── aggregation/                  # Logique d'agrégation
│   │   ├── sources.py                # Lecture chronologique des JSON et archives (.tar.xz, .tar.gz)
│   │   ├── positions.py              # Départ et arrivée mesurés par la position des véhicules (V2)
│   │   ├── observations.py           # Champs d'un passage : dates, attente, fraîcheur, type E/T
│   │   ├── service_dates.py          # Rapprochement GTFS (trip_id exact) et dates de service
│   │   ├── store.py                  # Dédoublonnage (mémoire ou SQLite temporaire)
│   │   ├── journeys.py               # Retards estimés au départ et à l'arrivée, durée
│   │   ├── hourly.py                 # Statistiques horaires, courses prévues, alertes
│   │   ├── pipeline.py               # Pipeline journalier par date de service, coupures
│   │   ├── reporting.py              # Affichage console
│   │   └── constants.py              # Fuseau, fraîcheur, fenêtres d'estimation des retards
│   ├── gtfs_loader.py                # Lecture du GTFS (horaires de tous les arrêts)
│   ├── gtfs_versions.py              # Versions du GTFS et période couverte (CLI list/refresh)
│   ├── gtfs_prune.py                 # Réduction des versions remplacées (make gtfs-prune)
│   ├── planned_offer.py              # Offre prévue face au GTFS d'une semaine avant (make planned-offer)
│   ├── shapes_archive.py             # Archive des tracés des lignes par version (make shapes-archive, V4)
│   ├── shape_matching.py             # Rapprochement d'une course et d'un tracé WFS (V4)
│   ├── diagnose_shapes.py            # Qualité de ce rapprochement (make diagnose-shapes)
│   ├── alerts_loader.py              # Alertes trafic
│   ├── collection_gaps.py            # Détection et cause des coupures (CLI d'audit)
│   ├── recompress_archives.py        # Conversion des archives .tar.gz en .tar.xz
│   ├── diagnose_journeys.py          # Diagnostic du flux et des retards (make diagnose)
│   ├── compare_positions.py          # Estimations E face aux positions des véhicules (make compare-positions)
│   ├── env_files.py                  # Lecture de .env et /etc/tcl-collect/credentials
│   ├── snapshot_lock.py              # Verrou collecte ↔ agrégation
│   ├── progress.py                   # Progression par archive des commandes longues
│   └── import_to_db.py               # Import → PostgreSQL, migrations (ensure_schema)
├── frontend/                         # Next.js App Router (TypeScript), Node 26
│   ├── Dockerfile, next.config.mjs   # Image ; allowedDevOrigins, en-têtes de sécurité (CSP en production)
│   └── src/
│       ├── app/page.tsx, layout.tsx, globals.css
│       ├── app/api/{lines,stats,trips,trips/stops}/route.ts  # Routes API
│       ├── components/               # Dashboard, LineSelector, EndDatePicker, HourlyGrid, HourlyBar,
│       │                             # SlotSummary, TripTable, TripView, DelayCurve, HourTrips,
│       │                             # SidePanel, TripsPanel, DayPanel, AlertBadge,
│       │                             # CollectionGapBadge, HoverPopover
│       ├── lib/                      # delays.ts (seuils, couleurs), journeys.ts (courses),
│       │                             # tripStops.ts (arrêts d'une course), collectionGaps.ts, db.ts
│       └── types.ts
├── deployment/                       # Unités tcl-*.{service,timer} (sous l'utilisateur tcl), run.sh
│                                     # (lanceur et réglages), tcl.rules (polkit), install.sh,
│                                     # paths.sh, uninstall.sh, update.sh (make update),
│                                     # db_backup.sh (make db-backup), site_info.sh
│                                     # (version et CHANGELOG pour le site)
├── tests/                            # unittest (données au format réel)
└── data/                             # Données locales, ignorées par Git

$TCL_DATA_DIR/                        # Dossier unique des données collectées (serveur : par ex. /srv/tcl/data)
├── AAAAMMJJTHHMMSS.ffffffZ.json      # Captures, .error, .alerts.json du jour
├── AAAA-MM-JJ.tar.xz                 # Archives quotidiennes (captures, marqueurs, alertes)
├── gtfs/GTFS_TCL.ZIP, gtfs/versions/ # GTFS courant et versions archivées
├── backups/postgres/                 # Sauvegardes quotidiennes de la base (14 dernières)
├── shapes/                           # Tracés des lignes archivés par version (V4, make shapes-archive)
└── daily_pipeline_state.json         # Dernière date importée par le rattrapage
```

Sans `TCL_DATA_DIR`, les mêmes fichiers vont dans `data/` du projet : captures dans `data/tcl-passages/`, GTFS dans `data/gtfs/`, état dans `data/daily_pipeline_state.json`. L’export JSON du mode export reste dans `data/` du projet (`aggregated_tcl_passages.json`). Les anciens sous-dossiers `processed_archives/` (relu sur place) et `alerts_archive/` (ignoré) peuvent subsister dans le dossier des captures.

## Démarrage rapide

```bash
cp .env.example .env    # puis renseigner GRANDLYON_API_USERNAME / GRANDLYON_API_PASSWORD
make install            # .venv et dépendances Python
make up                 # PostgreSQL + Next.js (http://localhost:3000)
make collect            # collecte manuelle (Ctrl+C pour arrêter)
make update             # mise à jour complète (code, dépendances, conteneurs, services)
make pipeline           # agrégation et import par date de service
make test               # tests Python
make help               # toutes les cibles
```

Le `Makefile` détecte automatiquement le moteur Compose disponible : il privilégie `podman compose`, puis utilise `docker compose` si Podman Compose n’est pas disponible. Si les deux sont installés, Podman est choisi. Pour forcer Docker (ou un autre fournisseur Compose), utilisez `make COMPOSE='docker compose' up`. Si aucun moteur n’est trouvé, les cibles Compose affichent une erreur explicite. Les arguments passent par `COLLECT_ARGS`, `AGGREGATE_ARGS`, `IMPORT_ARGS` et `DETECT_GAPS_ARGS`, par exemple `make pipeline AGGREGATE_ARGS="--service-date 2026-12-02"`.

Les commandes frontend (`frontend-install`, `frontend-lint`, `frontend-typecheck`, `frontend-test` et `frontend-build`) s’exécutent dans des conteneurs Compose ponctuels; `frontend-dev` lance le service Next.js dans Compose. Node.js/npm n’ont donc pas besoin d’être installés sur l’hôte. `make install` ne prépare que l’environnement Python. Les vérifications frontend ne nécessitent pas que le serveur Next.js tourne déjà; le build utilise temporairement `.next-make-build`, séparé de `.next`, pour ne pas perturber le serveur de développement.

## Sources de données

**Données** : SYTRAL Mobilités et Métropole de Lyon, via [data.grandlyon.com](https://data.grandlyon.com) (prochains passages, alertes trafic, horaires théoriques GTFS, positions des véhicules), sous les conditions d’utilisation du portail (citation de la source obligatoire, rappelée en pied de page du site). Projet indépendant, sans lien avec SYTRAL Mobilités, Keolis Lyon ou TCL.

Les trois sources utilisées exigent une authentification HTTP Basic (`GRANDLYON_API_USERNAME`, `GRANDLYON_API_PASSWORD`). Leur format réel, avec extraits, est décrit dans [`doc/api-donnees-grand-lyon.md`](doc/api-donnees-grand-lyon.md), avec les sources étudiées mais pas encore utilisées : tracés WFS, SIRI Lite (dont les positions des véhicules), NeTEx, GTFS enrichi de tracés.

| Source | Jeu de données | Usage |
|---|---|---|
| Prochains passages | `tcl_sytral.tclpassagearret` | Temps réel, collecté toutes les 2 min : passages des ~90 prochaines minutes, estimés (`E`) pour les deux prochaines dessertes de chaque ligne à chaque arrêt, théoriques (`T`) au-delà ; de 0 la nuit à ~38 000 par capture aux heures de pointe |
| Alertes trafic | `tcl_sytral.tclalertetrafic_2` | Annotation des créneaux |
| Horaires théoriques | `tcl_sytral.tcltheorique/GTFS_TCL.ZIP` | Horaires, terminus, jours de circulation |

Une ligne du flux temps réel = un passage prévu d’une course à **un** arrêt :

| Champ | Exemple | Signification |
|---|---|---|
| `ligne` | `T4`, `3085` | Code de ligne (parfois le code d’exploitation) |
| `direction` | `Debourg` | Libellé du terminus |
| `id` | `60080` | Arrêt où a lieu le passage |
| `idtarretdestination` | `46160` | Arrêt terminus de la course (`id == idtarretdestination` : passage au terminus) |
| `coursetheorique` | `520_T1A-080AM_00402014` | Identifiant de course, à rapprocher du `trip_id` GTFS |
| `heurepassage` | `2026-12-01 16:05:15` | Heure de passage **estimée**, heure de Paris |
| `delaipassage` | `11 min`, `Proche`, `16h55` | **Temps d’attente** affiché, pas un retard |
| `type` | `E`, `T` | `E` = estimation temps réel, `T` = horaire théorique (pas le mode de transport) |
| `last_update_fme` | `2026-12-01 15:54:00` | Heure de génération du flux, identique pour toute la capture |

Points d’attention :

- **`delaipassage` n’est pas un retard** : c’est `heurepassage` moins l’heure de génération du flux. Le retard se calcule toujours par rapport au GTFS.
- **Aucun identifiant de véhicule** dans les trois sources utilisées : `vehicle_label` contient l’identifiant de course. Le flux SIRI Lite *Vehicle Monitoring* en fournit un : il est collecté à l’essai depuis le 04/12/2026 (voir « Positions des véhicules »), sans être encore utilisé par le pipeline (V2).
- **`type` = `T` est l’horaire théorique** : son heure annoncée est toujours égale à l’horaire GTFS (vérifié le 01/12/2026 sur 618 000 relevés). Au terminus, 87 % des courses n’ont que des passages `T`.
- Le flux ne donne pas d’événement de passage : les retards sont des **estimations** de TCL (voir [Calculs](#calculs)), pas des mesures GPS.

## Collecte

`scripts/collect_tcl_passages.py` appelle l’API toutes les 120 s (`--interval`) et écrit dans `--output-dir` (défaut : `TCL_DATA_DIR`, sinon `data/tcl-passages`) :

| Fichier | Contenu |
|---|---|
| `YYYYMMDDTHHMMSS.ffffffZ.json` | Réponse brute, horodatage UTC, écrite de façon atomique (fichier temporaire, `fsync`, renommage, `fsync` du dossier : un arrêt brutal ne laisse pas de fichier vide) |
| `YYYYMMDDTHHMMSS.ffffffZ.error` | Marqueur d’appel raté (motif court) : erreur HTTP ou réseau, délai de 20 s, JSON invalide, réponse > 100 Mo |
| `YYYYMMDDTHHMMSS.ffffffZ.alerts.json` | Relevé des alertes trafic, à chaque cycle de collecte (2 min, `--alerts-interval`, 0 pour désactiver), écrit seulement si les alertes ont changé (hors `n` et `last_update_fme`) ou s’il est le premier du jour (UTC) ; garde le total annoncé par l’API (`nb_results`) ; un relevé suspect (moins d’alertes qu’annoncé, ou plus d’un tiers de moins que le dernier relevé complet, référence valable une heure) est refait 30 s plus tard, puis archivé avec `"incomplete": true` s’il le reste ; un échec de relevé n’interrompt pas la collecte |
| `YYYY-MM-DD.tar.xz` | Archive d’un jour UTC terminé (JSON et marqueurs), créée au premier cycle après minuit UTC, en xz niveau 7 : environ 50 Mo par jour au lieu de 257 Mo en gzip (3,7 Go bruts). Elle est vérifiée et écrite sur le disque (`fsync`) avant la suppression des captures. Les anciennes archives `.tar.gz` restent lues ; `make recompress-archives` les convertit (voir ci-dessous) |
| `.snapshots.lock` | Verrou : l’archivage le prend en exclusif, l’agrégation journalière en partagé pendant sa lecture |

- **Statut public** : à chaque capture réussie, le collecteur enregistre l’heure dans `task_runs` (au plus une fois par minute, première capture écrite tout de suite), dans un thread à part avec `connect_timeout=2`, requêtes bornées à 5 s et attente de verrou à 2 s (une écriture bloquée ne retient pas le collecteur à l’arrêt) : la collecte ne dépend jamais de la base, qui peut être arrêtée ou sans la table (`scripts/task_status.py`, erreur ignorée). Un refus 401 ou un appel raté n’enregistre rien. Même règle pour les positions.
- L’archivage tourne dans un thread séparé, vérifie l’archive octet par octet avant de supprimer les sources, et conserve les fichiers en cas d’échec.
- Identifiants refusés (HTTP 401) : marqueur `.error` et nouvel essai au cycle suivant ; arrêt avec le code 78 (systemd ne relance pas le service) seulement si les refus durent 30 min sans aucun succès (`AUTH_FAILURE_TOLERANCE`). Un 401 isolé peut venir de l’API : le 05/12/2026 à 00:36 UTC, un seul 401, avec des identifiants valides, a arrêté la collecte des positions pendant deux jours et demi, quand le premier refus suffisait à l’arrêter. Vérifié le 15/12/2026 : 19 refus de suite sur le flux des positions, de 00:10 à 00:19 UTC, sans arrêt ; la collecte a repris seule à 00:19:49 UTC (trou d’environ 10 min).
- **Conversion des anciennes archives** : `make recompress-archives` (`scripts/recompress_archives.py`) convertit chaque `AAAA-MM-JJ.tar.gz` du dossier des données (sous-dossiers compris) en `.tar.xz` : membres recopiés dans le même ordre, vérification nom par nom (taille, SHA-256), `fsync`, renommage, puis suppression du `.tar.gz`. Mesuré sur le 23/11/2026 : 251 Mo → 49 Mo, environ 8 min par journée. Chaque conversion se fait sous le verrou exclusif du dossier (collecte et agrégation n’y voient jamais les deux formats d’une même journée) ; une journée qui a déjà son `.tar.xz` n’est pas touchée. `RECOMPRESS_ARGS="--dry-run"` liste sans rien modifier, `--keep-original` garde les `.tar.gz`.
- En production, la collecte tourne **24 h/24** (le réseau circule la nuit). Avant le 01/12/2026, elle s’arrêtait de 01:00 à 04:30 (voir `COLLECTION_PAUSE_UNTIL`).

### Positions des véhicules (collecte d’essai)

`scripts/collect_vehicle_positions.py` (service `tcl-collect-vehicles.service`, depuis le 04/12/2026) relève toutes les **30 s** (`--interval` ; 60 s jusqu’au 09/12/2026) le flux SIRI Lite *Vehicle Monitoring* (`https://data.grandlyon.com/siri-lite/2.0/vehicle-monitoring.json`, mêmes identifiants), pour l’étape 2 de la V2 (voir ROADMAP) : mesurer la couverture du flux avant de s’en servir. Le pipeline s’en sert pour mesurer départs et arrivées (voir « Calculs »). Le flux se met à jour environ toutes les 30 s : à 60 s, une vague de positions sur deux était perdue ; 30 s divise par deux l’erreur de datation d’un passage (au plus la moitié de l’écart entre relevés) et rend plus sûrs les relais (écart de 5 min au plus) et la détection des demi-tours (2 min au plus). Ne descendez pas en dessous, pour ne pas charger l’API.

- **Dossier à part, jamais dans `TCL_DATA_DIR`** : `TCL_VEHICLES_DIR`, par défaut à côté (`/srv/tcl/data` → `/srv/tcl/data-vehicles`, ou `data-vehicles/` à la racine du projet). Le pipeline et `make detect-gaps` parcourent tout `TCL_DATA_DIR`, archives comprises : ~600 Ko par minute les ralentiraient ; `install.sh` refuse un dossier placé dedans.
- `YYYYMMDDTHHMMSS.ffffffZ.vm.json.xz` : réponse brute compressée dès l’écriture (~29 Ko au lieu de ~600 Ko ; 581 véhicules sur 128 lignes le 04/12/2026 à 11:41), soit ~42 Mo par jour à 60 s, ~84 Mo à 30 s ; `.error` pour un appel raté ; `YYYY-MM-DD.vm.tar.xz` : journée UTC terminée, **même format que les archives des passages** (JSON décompressés `.vm.json` et marqueurs, xz niveau 7 sur toute la journée), écrite en tâche de fond (environ 1 min) et vérifiée membre par membre avant suppression des fichiers. Mesuré le 08/12/2026 : 10,0 Mo pour la journée du 04/12 au lieu de 19,3 Mo en `.tar` d’instantanés compressés un par un (−44 % à −48 %), les instantanés successifs se ressemblant ; environ le double attendu à 30 s.
- **Anciennes archives `.vm.tar`** (jusqu’au 08/12/2026) : `make recompress-vehicle-archives` les convertit en `.vm.tar.xz` (`--convert-archives` de `collect_vehicle_positions.py`, environ 1 min par journée ; `RECOMPRESS_ARGS="--dry-run"` pour lister), vérification par SHA-256 du contenu décompressé, puis suppression de l’original. Chaque archive est verrouillée pendant sa conversion : une seconde commande lancée en parallèle passe les archives en cours ou déjà converties.
- Un échec n’affecte pas la collecte des passages (service distinct) ; identifiants refusés pendant 30 min : arrêt avec le code 78 (même règle que les passages).

## Calculs

### Journée de service

La date de service d’une course est la **date civile de son départ prévu** (heure de Paris) : la journée D regroupe les départs de 00:00 à 23:59. Un horaire GTFS au-delà de 24:00 (course de nuit rattachée au calendrier de la veille, ex. `25:00`) tombe donc sur le jour suivant : un bus de nuit du samedi à 01:00 apparaît dans la colonne du dimanche. Le calendrier actif est vérifié sur le jour du calendrier GTFS de la course. Ce jour est choisi parmi la veille, le jour et le lendemain du passage : le plus proche de l’horaire de la course **parmi ceux où elle circule** (`calendar_service_date_for_trip`, `scripts/aggregation/service_dates.py`), sinon le plus proche. Sans ce contrôle, la course 420 du car 5001 (20:14, certains jours du mois seulement), annoncée en théorique le 09/12/2026 à 06:30, était rattachée au 08/12 à 20:14, jour où elle ne circule pas, et bloquait l’import des 08 et 09/12 (« Une observation du 2026-12-08 est arrivée après… »). Ce contrôle ne joue que pour un passage à plus de 6 h de l’horaire du jour le plus proche (`OBVIOUS_CALENDAR_DAY_MAX_SEC`) : plus près, ce jour est retenu quoi qu’en dise le calendrier, car le calendrier d’une version du GTFS ne vaut pas pour les jours suivants. Sans cette limite, la PL1 de 03:40 annoncée le 05/12, retirée les 05 et 06/12 dans le GTFS du 04/12, était rattachée au 04/12 à 03:40, 24 h avant, et ses 191 passages écartés au recalcul du 11/12/2026. D est **close** après l’arrivée de sa dernière course (souvent après minuit) plus une marge (2 h par défaut, `--service-date-close-buffer-hours`) et 10 min de fraîcheur, soit tôt le matin de D+1. Avant le 01/12/2026, la journée allait de 03:01 à 03:00 ; les journées de novembre ne peuvent pas être recalculées, faute de GTFS (voir [GTFS et versions](#gtfs-et-versions)).

### Rapprochement avec le GTFS

Pour chaque passage (`coursetheorique` + `ligne`) :

1. `trip_id` exact, après décodage des caractères échappés du flux (`_x0040_` → `@`, `_x00A3_` → `£`) ;
2. pas de repli sur le dernier segment du `trip_id` (ex. `02201005`) : il numérote une course **dans chaque service** et désigne des courses différentes d’un service à l’autre. Constaté sur les archives : `510_T7-050AT_00201010` (absente du GTFS) partage `00201010` avec des dizaines de courses T7, et `550_T4A-174AB_02201005`, observée vers 05:10, a pour seul homonyme `550_T4A-172AE_02201005`, prévue à 17:24. Jusqu’au 02/12/2026, ce repli rattachait de tels passages à une course arbitraire, souvent la veille : retards faux et erreur « Une observation du … est arrivée après que ce service date a été importé ». Avec la version du GTFS en vigueur, les courses ont un `trip_id` exact (13 981 sur 13 981 le 01/12/2026) ;
3. sinon pas de correspondance : la course est classée à l’heure de sa première observation, sans durée ni retard (`--require-gtfs` interdit ce repli en mode export; le mode journalier exige le GTFS).

### Classement par heure de départ théorique

Chaque course est rangée dans le créneau (`hour_slot`) de son **heure de départ théorique au terminus**, pas de son arrivée : un bus parti à 7h50 avec 20 min de retard reste dans le créneau 7h, ce qui évite de rougir artificiellement l’heure suivante et garde la « pyramide » comparable d’un jour à l’autre.

### Retards au départ et à l’arrivée

Le flux ne fournit ni GPS ni événement de passage. Pour chaque course, on retient la **dernière estimation temps réel** (`type` = `E`) faite juste avant le passage, et on la compare à l’horaire GTFS **du même arrêt** :

| Mesure | Arrêt utilisé | Formule |
|---|---|---|
| `start_delay_sec` | premier arrêt, sinon premier arrêt avec une estimation dans les 10 premières minutes prévues du trajet | heure estimée − départ GTFS de l’arrêt |
| `end_delay_sec` | terminus, sinon dernier arrêt avec une estimation dans les 20 dernières minutes prévues (l’arrêt le plus proche du terminus l’emporte) ; en dernier recours, dernière position GPS à 20 min prévues au plus du terminus (repli GPS, voir plus bas) | heure estimée − arrivée GTFS de l’arrêt |

- L’estimation doit être fraîche (`last_update_fme` vieux de 10 min au plus) et observée entre 10 min avant et 10 min après le passage annoncé (`ENDPOINT_ESTIMATE_MAX_LEAD`, `ENDPOINT_ESTIMATE_MAX_LAG`, `ENDPOINT_STOP_WINDOW` pour le départ, `ARRIVAL_FALLBACK_WINDOW` pour l’arrivée, dans `scripts/aggregation/constants.py`). Seule `heurepassage` compte : `Proche` ou `23h34` dans `delaipassage` n’empêchent pas le calcul.
- `start_delay_stop_id` et `end_delay_stop_id` indiquent l’arrêt de mesure, `end_delay_lead_sec` la durée prévue entre l’arrêt de mesure de l’arrivée et le terminus. Le terminus n’a une estimation que pour environ une course sur huit (17 % des arrivées mesurées au terminus le 01/12/2026) : la plupart des arrivées sont mesurées à l’avant-dernier arrêt ou peu avant.
- **Repli jusqu’à 20 min pour l’arrivée** (02/12/2026) : certains sens n’ont que l’horaire théorique sur leurs derniers arrêts (115 vers Bellecour : 16 dernières minutes, 0 % d’arrivées estimées avec 10 min, 81 % avec 20 min). Sur les courses qui ont à la fois une estimation à 10 min au plus et une à 15–20 min du terminus, l’écart entre les deux retards est nul en médiane, de 1,2 min en valeur absolue, sous 3,4 min pour 90 % d’entre elles. Couverture des arrivées : 64 % → 67 %. Au-delà de 20 min, l’erreur augmente pour un gain faible (68 % à 30 min). Les sens sans aucune estimation (métros A, B, D, funiculaires) restent non estimés : `T` donnerait un retard nul par construction. Une course suivie par GPS sans aucune de ces estimations peut encore recevoir le **repli GPS** (15/12/2026, voir plus bas).
- Les passages théoriques (`type` = `T`, égaux à l’horaire GTFS) ne servent jamais de mesure.
- **Annonces incohérentes** (`is_suspect`) : un départ ou une arrivée estimés **en avance de plus de 20 min** (`IMPLAUSIBLE_EARLY_SEC`) sont impossibles. Le 01/12/2026, aucun départ estimé entre 10 et 20 min d’avance, mais 71 au-delà (0,65 %) : le flux publie parfois une course sous l’identifiant d’une autre course du même véhicule (`31_31B-024AT_00702008`, prévue à 17:38, annoncée à 16:07, l’heure de `…_00702002`, jamais annoncée). La fiche garde les heures publiées et le statut « Annonce incohérente », mais la course sort de toutes les statistiques (médianes, couleurs, pourcentages), comme une course sans estimation. Rien n’est réattribué à une autre course.
- **Départ et arrivée mesurés par la position des véhicules** (V2, [`doc/plan-v2.md`](doc/plan-v2.md)) : pour chaque course suivie par le flux des véhicules (95 % des courses qui ont une estimation `E` le 04/12/2026), le départ est daté à la sortie d’un rayon de 250 m autour du premier arrêt et l’arrivée à l’entrée d’un rayon de 150 m autour du terminus (`measured_endpoints`, `scripts/aggregation/positions.py` ; la traversée du rayon de départ ajoute environ 30 s, gardées). Chaque extrémité prend la **mesure** si elle existe, sinon l’**estimation** `E` ; à l’arrivée, en dernier recours, le **repli GPS** (point suivant) ; sa source est enregistrée (`start_delay_source`, `end_delay_source`) et l’estimation gardée à côté (`start_delay_estimate_sec`, `end_delay_estimate_sec`). Garde-fous : départ mesuré entre −5 et +90 min, arrivée entre −20 et +120 min, départ avant l’arrivée, sinon l’estimation est gardée (un même véhicule apparaît parfois sous la course suivante). **Écart entre relevés à l’arrivée** : l’arrivée mesurée accepte jusqu’à 5 min entre les deux relevés qui encadrent l’entrée dans le rayon (`MAX_ARRIVAL_GAP`, décision du 09/12/2026), contre 3 min pour le départ et `compare_positions` : datée au milieu, elle se trompe au plus de la moitié de l’écart, qu’il y ait un bouchon ou non. Simulation du 08/12/2026 (relevés retirés d’arrivées mesurées à 1 min près) : erreur médiane 90 s et P90 120 s pour 4 à 5 min d’écart ; au-delà de 5 min, 46 % des erreurs dépassent 2 min. **Arrivée par relais** (constat du 08/12/2026) : le flux des véhicules publie parfois un véhicule sous sa course suivante avant qu’il atteigne le rayon du terminus (115 vers Musée des Confluences : trace arrêtée à 500 m du poteau ; 31 vers Cité Edouard Herriot : dernier relevé à 184 m, le suivant à 6 m sous la course suivante). Si la trace d’une course n’entre jamais dans le rayon du terminus, l’arrivée est datée sur les relevés du **même véhicule** (`VehicleRef`) publiés ensuite sous une autre course de la **même ligne** (`route_id`), dans les 30 min et jusqu’au premier relevé d’une autre ligne (`relayed_arrival`, `VehicleTracks.relays`), avec les mêmes règles et garde-fous ; source `mesure`. Le résumé du pipeline compte ces arrivées à part. Le 08/12/2026 : 678 arrivées mesurées en plus (5 588 → 6 266 sur 8 297 courses suivies), dont 665 par relais (surtout tramways, Rhônexpress, lignes 143 et 31) et 13 par l’écart porté à 5 min ; aucun départ perdu ; 4 mesures de plus écartées par les garde-fous. **Trajet modifié** (constat du 08/12/2026, décision du 09/12/2026) : un véhicule fait parfois demi-tour avant le terminus et repart en sens inverse sous la course suivante, en cours de route (régulation ; bus 2522 de la 115 : 16 min de retard, retourné à Gare d’Oullins au lieu de Musée des Confluences ; bus 2012 de la C13 : 19 min de retard, retourné à 520 m de Grange Blanche). Détection (`detect_turns`) : changement de course d’un même véhicule, même ligne (`route_id`), **sens inverse** (`direction_id`), au plus 2 min entre les deux relevés, distants de moins de 300 m (il a tourné sur place) et à plus de 500 m du terminus de la course quittée et du premier arrêt de la suivante : avec un relevé par minute, un passage au terminus entre deux relevés reste en deçà ; le 08/12/2026, 74,5 % des changements de course en sens inverse se font à moins de 150 m des terminus, 91,6 % à moins de 500 m. Un changement dans le **même sens** est une erreur d’étiquette (rames de T2 qui s’échangent trois courses consécutives), pas un trajet modifié. **Demi-tour pendant un trou de relevés** (17/12/2026, `_gap_turn`) : le bus 2704 de la 115, le 16/12, quitte la course vers Irigny à Gare d’Oullins, attend 40 min garé à 590 m du parcours, puis n’est plus relevé pendant 17 min et réapparaît à Gare d’Oullins sous la course vers Bellecour de 13:40, dont le flux des passages annonçait le départ d’Irigny à +24 min ; aller au terminus et revenir prenait 55 min prévues. Au-delà de 2 min ou de 300 m entre les deux relevés, le changement de sens est aussi un demi-tour si le **trajet prévu manquant** (du dernier relevé au terminus de la course quittée, puis du premier arrêt de la suivante au premier relevé, horaires interpolés le long du parcours) dure au moins 15 min (`TURN_MIN_MISSING` : les boucles de terminus de la 143 et de la 140, 4 à 9 min, peuvent se faire entre deux relevés) et si le trou en représente au plus la moitié (`TURN_MAX_GAP_RATIO`) : le véhicule n’a pas pu faire la boucle. Mêmes conditions de sens et de distance aux terminus ; le premier relevé de la course suivante est sur le parcours des deux courses (150 m), le dernier de la course quittée à 1 km au plus (`TURN_MAX_PARKED_M` : garé à l’écart ; au-delà, un véhicule au dépôt) ; aucun véhicule, quel qu’il soit, vu au terminus de la course quittée ni au départ de la suivante (erreur d’étiquette ; `_visited_endpoints`). Le demi-tour est placé au relevé le plus avancé sur la course quittée (rame T4 893 le 15/12 : vue à Lénine, reprise 26 min plus tard à Part-Dieu Villette en sens inverse), au point de reprise si le véhicule était garé hors du parcours. Contrôle manuel de 10 cas, puis du 10 au 16/12/2026 : 1 250 → 1 425 trajets modifiés (environ 25 de plus par jour, surtout T1, T2, C12), aucun de ceux déjà détectés perdu, une dizaine de départs et d’arrivées mesurés de plus par jour. Une course dont le véhicule est **entré dans le rayon de son terminus** n’est pas non plus un trajet modifié (11/12/2026) : le flux garde parfois l’ancienne course sur le véhicule qui repart en sens inverse et n’en change que loin du terminus (C14 de 21:10 le 10/12 : arrivée à Jean Macé, puis 41 relevés sous la même course) ; 22 des 148 « demi-tours » du 10/12 étaient de ce type, avec une arrivée mesurée à tort à un arrêt intermédiaire. **Attente avant le demi-tour** (17/12/2026, `turn_dwell`) : le bus 3343 de la C14, le 14/12, passe St-Vincent à l’heure à 19:45, reste garé 52 min à 100 m de là et ne fait demi-tour qu’à 20:38, à 146 m de La Feuillée ; l’arrivée était mesurée à La Feuillée à +51 min. Quand le véhicule reste au moins 10 min (`TURN_MIN_DWELL`) à 150 m au plus (`TURN_DWELL_M`) de son point de demi-tour, la course se termine à son arrivée dans cette zone : point de retournement à cet endroit, relevés gardés jusqu’à 2 min après (`TURN_DWELL_MARGIN` : l’entrée dans le rayon de l’arrêt peut suivre de peu, C16 du 16/12 à Grange Blanche). Du 14 au 16/12/2026 : 20 courses changées, dont 15 le 14/12 (C14 et 40 limitées à St-Vincent : arrivée absente ou à +22 à +57 min avant, entre −1 et +9 min après). La position du véhicule fait foi : départ et arrivée se mesurent aux **arrêts réellement desservis**, les plus proches du point de retournement (`served_stops`), comparés à leur horaire GTFS ; l’estimation `E` du premier arrêt ou du terminus prévus annonce un passage qui n’a pas eu lieu (115 : « départ 18:56 » à Musée des Confluences) : elle n’est pas reprise (gardée dans `*_delay_estimate_sec`), le côté modifié reste vide sans mesure ; pas de relais d’arrivée. La fiche décrit la partie desservie : `route_modified`, `scheduled_duration_sec` = durée prévue de cette partie (durée et écart de durée aussi), `served_start_offset_sec` = décalage prévu de son premier arrêt (heures affichées par `/api/trips`), `start_delay_stop_id`/`end_delay_stop_id` = arrêts desservis, `end_delay_lead_sec` = durée prévue restante jusqu’au terminus. Elle compte dans les statistiques comme les autres (décision du 09/12/2026). Le 08/12/2026 : 288 trajets modifiés (surtout C8, C10, C5, C13), 128 départs et 103 arrivées mesurés en plus. Une course prévue absente du flux des passages mais suivie par GPS devient observée. La règle des annonces incohérentes (`is_suspect`) ne porte que sur les estimations. **Durée mixte** (départ mesuré, arrivée estimée, ou l’inverse) : gardée et affichée comme estimée (◉ seulement si départ et arrivée sont mesurés), décision du 08/12/2026 ; elle peut être biaisée quand l’arrivée vient du repli jusqu’à 20 min avant le terminus (115 vers Bellecour : départ +3 mesuré, arrivée 0 estimée, trajet −3), biais à chiffrer en comparant `end_delay_estimate_sec` et `end_delay_sec` des courses dont l’arrivée est mesurée. Les statistiques (couleurs, pourcentages, médianes) utilisent les valeurs retenues. Les lignes absentes du flux des véhicules (métro, funiculaires, C3, cars 128, 149, 230, 232, 248, C200, C201…) gardent les estimations.
- **Repli GPS de l’arrivée** (15/12/2026) : 4ᵉ et dernier niveau, après la mesure GPS (rayon du terminus ou relais), l’estimation `E` au terminus et le repli `E` jusqu’à 20 min, pour une course suivie par GPS qui n’a **toujours aucune arrivée** et dont le trajet n’est pas modifié côté arrivée (`gps_fallback_arrival`, `scripts/aggregation/positions.py`). Le parcours est approché par des segments droits entre arrêts GTFS consécutifs ; chaque relevé de la course postérieur à la sortie du rayon de départ (250 m du premier arrêt) y est projeté, avec une progression qui ne revient jamais en arrière et n’avance pas plus vite que 30 m/s le long des arrêts depuis le relevé situé précédent, plus 150 m (`locate_track`, `GPS_MAX_SPEED_MPS` : un relevé isolé projeté loin en avant ne fige pas la progression ; un relevé à plus de 150 m de tout segment est hors parcours, `GPS_OFF_ROUTE_M` ; un segment dont un arrêt n’a pas de coordonnées est ignoré), et on retient le relevé du **point le plus avancé** sur le parcours, le premier à l’atteindre (le flux garde parfois un véhicule sous la course une heure après sans qu’il avance : C8 du 11/12/2026, prévue 19:08-19:57, relevés jusqu’à 21:04, repli à +85 min avec le dernier relevé ; contrôle sur le 11/12 : P90 du retard retenu 8,6 min contre 7,9 pour les arrivées mesurées), postérieur au départ mesuré s’il existe ; sans départ mesuré, postérieur au départ prévu et au-delà du premier segment (sinon le véhicule n’est peut-être pas parti). **Pas de repli si la trace est entrée dans le rayon de 150 m du terminus** après sa sortie du rayon de départ (même règle que le relais) : l’arrivée n’y est pas datable (plus de 5 min entre les relevés qui encadrent l’entrée, ou ligne en boucle dont le terminus est le premier arrêt), et le dernier relevé serait une attente au terminus comptée comme du retard. Retard = heure du relevé − horaire prévu interpolé à cet endroit (départ prévu de l’arrêt du segment + fraction du segment × durée prévue du segment), supposé conservé jusqu’au terminus ; seulement si le temps prévu restant est de 20 min au plus (`GPS_FALLBACK_WINDOW`) ; **−48 s pour les bus** (`is_bus_route_type` : `route_type` 3, 11, 700 à 799 et 800 du GTFS TCL, dont trolleybus, Junior Direct et Pleine Lune ; `GPS_FALLBACK_BUS_CORRECTION_SEC`), rien pour le tram (RX et TS compris), le métro et les funiculaires ; mêmes garde-fous que l’arrivée mesurée (−20 à +120 min). Fiche : `end_delay_source` = `repli_gps`, `end_delay_stop_id` = arrêt suivant le relevé, `end_delay_lead_sec` = temps prévu restant, `end_delay_estimate_sec` vide ; la course compte comme une **arrivée estimée** (statistiques, durée), la règle des annonces incohérentes ne s’y applique pas. Le résumé du pipeline compte ces arrivées (« Repli GPS : N arrivée(s) »). Analyse sur 4 journées (10, 11, 13 et 14/12/2026), en retirant les derniers relevés d’arrivées mesurées : P90 de l’erreur ≈ 2 min à 0–5 min restantes, 3,4 min à 5–10, 3,8 min à 10–15, 4,6 min à 15–20 ; biais des bus +0,8 min (constant de 0 à 25 min restantes, sans doute la marge des horaires en fin de parcours, d’où la correction), ≈ 0 pour le tram. Gain : environ 150 à 300 courses par jour sans aucune arrivée jusque-là, moins de 1 % des courses suivies. Pas de gain sur la 115 vers Bellecour : son dernier relevé est aussi loin du terminus que le repli `E`.
- **Retard au départ sous-estimé** (constaté le 08/12/2026) : au premier arrêt, l’estimation `E` reprend l’horaire prévu jusqu’au départ (médiane +0,0 min), alors que les positions des véhicules du 04/12 montrent des départs à +2,2 min en médiane sur T1 et +3,7 min sur 115 ; aux arrêts suivants, `E` reste en avance sur le passage réel (−1 à −2 min), l’écart se résorbant vers le terminus, où `E` et les positions concordent (−0,2 min sur T1). L’écart au départ et l’écart de durée (arrivée − départ, donc allongée d’environ 2 à 3 min) sont donc à lire avec prudence quand ils viennent d’estimations (courses non suivies par GPS, ou fiches calculées avant la V2) ; l’arrivée, qui donne les couleurs et les pourcentages, n’est pas concernée. Détail dans ROADMAP, étape 3.
- **Pourquoi pas la disparition du passage ?** Le flux retire un passage 2 à 7 minutes après son heure annoncée (médiane ≈ +2,4 min aux arrêts, +4,9 min au terminus), qu’il soit estimé ou théorique : la disparition date ce retrait, pas le passage du véhicule.

Ce sont des **estimations** temps réel de TCL faites au plus près du passage, pas des mesures.

### Retards à chaque arrêt (V3)

Depuis le 16/12/2026 (V3, [`doc/plan-v3.md`](doc/plan-v3.md) ; affichés dans la vue d’une course, voir [Frontend](#frontend)), chaque fiche de course porte `stop_delays` : les arrêts prévus de la course dans l’ordre (`stop_ids`), l’horaire prévu de chacun (`scheduled_sec`, départ au premier arrêt, arrivée aux autres, en secondes depuis le minuit du jour du calendrier GTFS, au-delà de 86 400 la nuit) et le retard à chacun (`delay_sec`, vide si inconnu, jamais 0 par défaut), avec **une seule source par course** (`source`), jamais mélangées : l’écart systématique entre les deux (`E` en avance de 0,7 à 2,5 min aux arrêts 2 à 6, constat du 08/12/2026) créerait une fausse dérive au changement de source.

- **`mesure`** : la course est suivie par GPS et au moins un de ses arrêts est daté par les positions (`measured_stop_delays`, `scripts/aggregation/positions.py`). Arrêt intermédiaire : les relevés sont situés sur le parcours comme pour le repli GPS (`locate_track`, segments droits entre les arrêts qui ont des coordonnées ; un relevé quelques mètres après un arrêt prend son abscisse sur le segment suivant), abscisse = début du segment + fraction × longueur ; le passage est le moment où l’abscisse atteint celle de l’arrêt **moins 30 m** (`STOP_APPROACH_M`), interpolé linéairement entre les deux relevés qui encadrent ce seuil, s’ils sont à 3 min au plus l’un de l’autre (`MAX_GAP`). Convention : **arrivée** à l’arrêt, comme l’horaire GTFS d’arrivée et les estimations `E` ; la marge de 30 m date un bus arrêté quelques mètres avant le poteau à son arrivée, pas à son redépart. Relevés antérieurs au premier relevé dans le rayon de départ (250 m) écartés (fin de la course précédente du véhicule). Garde-fou : retard entre −20 et +120 min. Arrêt sans coordonnées, jamais encadré ou hors de la partie desservie d’un trajet modifié : non daté. Premier et dernier arrêts desservis (arrêt de départ en cours de route compris) : départ et arrivée **mesurés** de la fiche (rayons de départ et du terminus, relais) ; une arrivée estimée (`E`, repli `E`, repli GPS) reste dans la fiche, pas dans la liste. Une course dont seuls des arrêts intermédiaires sont datés garde une fiche inchangée (extrémités estimées, `is_observed` inchangé).
- **`estimation`** : sinon, la dernière estimation `E` fraîche de chaque arrêt (`stop_delay_estimate`, `scripts/aggregation/journeys.py` : mêmes filtres que le départ et l’arrivée, passage `T` écarté, observation entre 10 min avant et 10 min après le passage annoncé, sans les fenêtres de 10 et 20 min des extrémités), comparée à l’horaire prévu du même arrêt ; trajet modifié : rien hors de la partie desservie.
- Sans aucun retard connu (course prévue absente du flux, sans positions) : `stop_delays` vide.
- **Boucles** : un arrêt desservi deux fois a un rang par passage (`stop_position` : le rang dont l’horaire est le plus proche ; abscisse propre à chaque rang côté GPS).
- Les fiches (`trip_journeys`), la grille et ses couleurs sont **inchangées** : les retards par arrêt sont une donnée ajoutée (test `UnchangedJourneysTests`). Journal du pipeline : « Retards par arrêt : N course(s) mesurée(s) par GPS, M estimée(s), P % des arrêts datés » (part calculée sur les arrêts des courses qui ont des retards par arrêt). Part des arrêts datés par source sur le 04/12/2026 : à relever après le recalcul (attendu : 64 à 77 % des arrêts de T1 par GPS).

### Durée complète et indicateurs

- `effective_duration_sec` = durée GTFS prévue + `end_delay_sec` − `start_delay_sec` ; `duration_delta_sec` = durée estimée − durée prévue.
- Par créneau : `median_duration_delta_sec`, `estimated_trip_count`, et sur les retards au départ `median_delay_sec`, `p90_delay_sec`, `on_time_ratio` (à l’heure : ≤ 2 min; stockés, pas encore affichés).
- `trip_count` = courses vues dans le flux (au moins une annonce, même théorique) ; `scheduled_trip_count` = départs prévus par le calendrier GTFS ; `observation_count` = passages dédoublonnés (diagnostic).
- Un départ prévu absent du flux a une fiche `is_observed = false` ; un créneau uniquement prévu a `trip_count = 0` et s’affiche en gris « prévu ».

### Couleurs

Mêmes seuils partout :

| Couleur | Écart | Hex |
|---|---|---|
| 🔵 Bleu | < −5 min (−300 s) | `#3b82f6` |
| 🟢 Vert | entre −5 et +5 min | `#22c55e` |
| 🟠 Orange | > +5 et ≤ +15 min (900 s) | `#f97316` |
| 🔴 Rouge | > +15 min | `#ef4444` |
| ⚪ Gris | non estimable | `#94a3b8` |

- **Grille** (`arrival_status_color`, calculé par `/api/stats` avec `frontend/src/lib/delays.ts`) : médiane de `end_delay_sec`, l’écart estimé à l’arrivée.
- **Pastille d’une journée** : part des courses arrivées à l’heure, avec ses propres seuils (voir [Frontend](#frontend)).
- **Tableau des courses** (panneau) : `duration_delta_sec`.
- **Export JSON** (`status_color`) : médiane de `duration_delta_sec`.

## Agrégation et import

`scripts/aggregate_tcl_passages.py` a deux modes.

**Progression** : une archive quotidienne se lit en 30 s environ (décompression xz). Les commandes qui en parcourent plusieurs l’annoncent ligne par ligne (`  Archive 3/37 : 2026-12-05.tar.xz`, `scripts/progress.py`) : `detect-gaps`, `db-sync-alerts`, le comptage de l’export, la recherche de la dernière capture avant la période (qui n’ouvre que les archives des jours antérieurs) ; le pipeline, l’export et `diagnose` affichent le nombre de captures lues toutes les 100. Sans message pendant plusieurs minutes, une session SSH inactive peut se fermer et interrompre la commande ; sur le serveur, les traitements longs se lancent de préférence dans `tmux`.

### Mode journalier (recommandé) : `make pipeline`

`--daily-import` lit les sources chronologiquement une seule fois, dédoublonne dans un SQLite temporaire par date de service, puis importe chaque date close dans sa propre transaction PostgreSQL (statistiques, courses, alertes, coupures).

```bash
make pipeline                                                     # toutes les sources
make pipeline AGGREGATE_ARGS="--service-date 2026-12-02"          # une date de service
make pipeline AGGREGATE_ARGS="--service-date-from 2026-12-01 --service-date-to 2026-12-07"
make pipeline AGGREGATE_ARGS="--catch-up"                         # dates closes non encore importées
make pipeline-background AGGREGATE_ARGS="--service-date-from 2026-12-04 --service-date-to 2026-12-08"  # même calcul, détaché (tcl-pipeline)
```

- **`make pipeline-background`** : lance le même calcul dans l’unité `tcl-pipeline`, détachée de la session : un recalcul long survit à la fermeture de la connexion SSH. Sur le serveur, **sans `sudo`** : la demande (arguments d’`AGGREGATE_ARGS`) est validée et écrite dans `/var/lib/tcl/pipeline-request.json` par `scripts/pipeline_request.py`, qui n’accepte que `--service-date`, `--service-date-from`, `--service-date-to`, `--line`, `--catch-up` et `--verbose` ; `tcl-pipeline.service` (sous `tcl`, mêmes réglages que `tcl-aggregate.service`) la relit, la valide de nouveau et lance `--daily-import` avec elle, sans shell. Un second lancement est refusé tant que le premier tourne. Suivi : `journalctl -u tcl-pipeline -f` ; état : `systemctl status tcl-pipeline` ; arrêt : `systemctl stop tcl-pipeline`. Sans les unités du serveur (poste de développement, anciennes unités), unité temporaire `systemd-run` avec `sudo`, comme avant.
- **Les archives ne sont jamais déplacées ni modifiées** : elles restent là où la collecte les écrit (sous-dossiers compris, comme un ancien `processed_archives/`).
- **Sans filtre** : toutes les sources sont lues et les lots encore ouverts sont importés en fin de lecture.
- **Avec une date ou une plage** : seules ces dates sont importées et **remplacées entièrement** en base (sauf avec `--line`, qui ne remplace que la ligne). Seules les captures de la veille au lendemain (UTC) sont lues (jusqu’au surlendemain avant le 09/12/2026 : inutile, la dernière course se clôt vers 02:00 UTC le lendemain) ; les archives `AAAA-MM-JJ.tar.xz` (ou `.tar.gz`) hors fenêtre ne sont pas ouvertes.
- **`--catch-up`** : calcule la dernière date close et traite toutes les dates depuis la dernière réussite enregistrée dans `--state-file` (défaut `TCL_DATA_DIR/daily_pipeline_state.json`, sinon `data/daily_pipeline_state.json`; première exécution : la dernière date close seulement). Un échec n’avance pas l’état; une date sans statistique est signalée sans bloquer la suite.
- Chaque date est calculée avec la **version du GTFS en vigueur** ce jour-là (voir [GTFS et versions](#gtfs-et-versions)).
- **Positions des véhicules** (V2) : pour chaque date de service, `--vehicles-dir` (défaut `TCL_VEHICLES_DIR`, passé par `tcl-aggregate.service`) fournit les positions de ses courses (`load_vehicle_tracks`, `scripts/aggregation/positions.py`) : instantanés de la veille 22:00 UTC au lendemain 03:00 UTC, triés sur leur nom sans être lus hors de cette fenêtre, gardés si le jour du calendrier GTFS (`DataFrameRef`) donne cette date de service ; un relevé inchangé d’un instantané à l’autre n’est gardé qu’une fois. Mesuré le 08/12/2026 sur la demi-journée collectée du 04/12 : 8 417 courses, 310 000 positions, 15 s, 10 Mo en mémoire (environ le double pour une journée entière). Dossier absent : avertissement, estimations seules. Le journal de chaque date donne le nombre de courses suivies, de départs et d’arrivées mesurés, et de mesures écartées par les garde-fous.
- Un passage rattaché à une date **déjà importée** (capturé après sa fermeture : annonce anormale, comme une course du soir publiée le lendemain matin) est **écarté** sans arrêter le traitement (avant le 10/12/2026, il arrêtait tout l’import : les 08 et 09/12 sont restés bloqués deux jours pour un seul passage). Le journal le détaille (date, ligne, course, arrêt, heure, première capture, nombre de captures) et le script sort avec le **code 3** : les dates sont importées et l’état du rattrapage avance, mais le service passe en échec, ce qui déclenche l’alerte par courriel (« Alertes d’échec »). Des passages écartés chaque jour désigneraient une marge trop courte (`--service-date-close-buffer-hours`). Relancer une date déjà importée est sans risque.
- `--date-from`/`--date-to` sont refusés dans ce mode (ils filtrent les captures, pas les journées).
- Une capture illisible (vide ou tronquée, par exemple après un arrêt brutal du serveur avant le 02/12/2026) est signalée (« ⚠ Capture illisible ignorée ») et ignorée, comme si elle manquait ; elle n’arrête plus le traitement.
- **Retards à chaque arrêt** (V3) : importés avec les courses, dans la même transaction (`trip_stop_delays`, remplacée avec `trip_journeys`) ; le journal de chaque date en donne le nombre de courses par source et la part des arrêts datés. Le **référentiel des arrêts** (`stops`) est mis à jour une fois par version du GTFS chargée dans l’exécution ; un échec d’écriture est signalé (« ⚠ Référentiel des arrêts non enregistré ») sans arrêter le pipeline.
- Journaux : progression toutes les 100 captures, résumé par date et ligne, détail des créneaux incomplets ou extrêmes (10 max par ligne); `--verbose` affiche tout.

### Mode export : `make aggregate` puis `make import`

```bash
python3 scripts/aggregate_tcl_passages.py                       # tout, vers data/aggregated_tcl_passages.json
python3 scripts/aggregate_tcl_passages.py --line T4
python3 scripts/aggregate_tcl_passages.py --date-from 2026-11-20 --date-to 2026-11-20   # dates UTC de capture
python3 scripts/aggregate_tcl_passages.py --input-dir data/tcl-passages --output-dir data/aggregates \
  --gtfs-dir data/gtfs --require-gtfs
python3 scripts/import_to_db.py --file data/aggregated_tcl_passages.json
```

- `--input-dir` (alias `--data-dir`) et `--output-dir` valent `data/` par défaut ; `--output` fixe un chemin exact. Le JSON est écrit atomiquement.
- Les archives ne sont jamais déplacées.
- `source_window.is_complete_aggregation` indique qu’aucun filtre n’a été appliqué. Pour un tel export, l’importeur remplace les statistiques et courses de chaque couple date/ligne couvert ; `--keep-existing-scope` désactive ce remplacement, `--replace-scope` le force.

Structure du JSON exporté (extrait) :

```json
{
  "generated_at": "2026-11-22T18:30:00+00:00",
  "source_window": {
    "service_dates": ["2026-11-21"], "line_ids": ["T4"], "is_complete_aggregation": true,
    "replacement_scopes": [{"service_date": "2026-11-21", "line_id": "T4"}],
    "snapshots_count": 13, "raw_passages_count": 86381, "valid_delays_count": 17900,
    "trip_journey_count": 1, "estimated_trip_journey_count": 1
  },
  "service_alerts": [{"alert_id": "a5094b4fdd45dd922", "starts_at": "2026-10-25 20:30:00", "ends_at": "2026-11-25 01:30:00",
                      "cause": "travaux", "title": "Travaux T10", "affected_lines": ["T4"],
                      "severity": "SIGNIFICANT_DELAYS", "message": "La ligne T4 est déviée entre…"}],
  "hourly_line_stats": [{"service_date": "2026-11-21", "line_id": "T4", "direction_id": "Hôp. Feyzin Vénissieux",
                         "hour_slot": 8, "trip_count": 1, "scheduled_trip_count": 1, "observation_count": 4,
                         "median_delay_sec": 60, "p90_delay_sec": 60, "on_time_ratio": 1.0,
                         "median_duration_delta_sec": 145, "estimated_trip_count": 1, "status_color": "vert",
                         "has_alert": true, "alert_label": "Travaux T10"}],
  "trip_journeys": [{"service_date": "2026-11-21", "line_id": "T4", "direction_id": "Hôp. Feyzin Vénissieux",
                     "hour_slot": 8, "trip_id": "550_T4A-1326T_01301060", "vehicle_label": "550_T4A-1326T_01301060",
                     "departure_time_sec": 28800, "start_stop_id": "39413", "end_stop_id": "48197",
                     "scheduled_duration_sec": 2400, "effective_duration_sec": 2545, "duration_delta_sec": 145,
                     "start_delay_sec": 60, "end_delay_sec": 205, "is_observed": true}]
}
```

`valid_delays_count` compte les passages exploitables (le nom est historique).

## GTFS et versions

`scripts/gtfs_loader.py` lit `trips.txt`, `stop_times.txt`, `routes.txt`, `stops.txt`, `calendar.txt` et `calendar_dates.txt` : pour chaque course, premier et dernier arrêt, horaires (au-delà de 24:00 pour la nuit), durée, jours de circulation. `load_gtfs()` vérifie la version publiée puis lit la dernière ; `load_gtfs_file()` lit une version précise.

TCL publie régulièrement un nouveau GTFS (versions hebdomadaires). `scripts/gtfs_versions.py` conserve chaque version distincte (empreinte SHA-256) dans `gtfs/versions/` du dossier des données (`TCL_DATA_DIR/gtfs/`, sinon `data/gtfs/`), avec un `.json` : date de première observation (`first_seen`) et période couverte (`valid_from`/`valid_to`). `gtfs/GTFS_TCL.ZIP` est une copie de la dernière version.

- Avec des identifiants, chaque agrégation retélécharge le GTFS et l’archive s’il a changé ; un échec conserve la version locale. `make gtfs-refresh` le fait à la demande, `make gtfs-list` liste les versions.
- Un `GTFS_TCL.ZIP` antérieur au versionnement est archivé à la première lecture (`first_seen` = date de modification).
- Une version passée obtenue par ailleurs s’archive avec `make gtfs-add GTFS_FILE=chemin.zip GTFS_FIRST_SEEN=AAAA-MM-JJ` (date de publication de cette version) ; la version courante n’est pas modifiée. Le fichier doit contenir au moins `trips.txt`, `stop_times.txt`, `routes.txt` et `calendar.txt`.
- Choix pour une date de service : parmi les versions qui la couvrent, la plus récente déjà observée ce jour-là, sinon la plus ancienne qui la couvre. Les dates consécutives d’une même version sont traitées ensemble. Chaque version est chargée au moment de traiter ses dates et libérée ensuite (environ 285 Mo en mémoire par version ; jusqu’au 17/12/2026, toutes étaient chargées avant de commencer, soit environ 5 Go pour un recalcul de 17 jours à une version par jour) ; seule la version courante reste chargée du début à la fin.

**Offre réduite** (`scripts/planned_offer.py`, 11/12/2026) : un jour de grève, TCL publie un plan de transport adapté dans le GTFS du jour même. Le 08/12/2026, la version du 08/12 prévoyait 15 070 courses sur 615 lignes ; celle du 04/12 en prévoyait 23 056 sur 773 pour la même date (−35 % ; A −33 %, C13 −30 %, 115 −21 %, T1 inchangé ; 159 lignes retirées, dont 110 scolaires JD). La ponctualité du jour porte alors sur une offre déjà réduite, et les courses retirées n’apparaissent nulle part. Pour chaque date importée, le pipeline compte les courses prévues par ligne dans la version du calcul et dans la **version en vigueur 7 jours avant** (`REFERENCE_LEAD_DAYS`), qui couvre déjà la date (chaque publication décrit environ quatre mois), et les écrit dans `planned_offer`. Seuls les changements de dernière minute ressortent : vacances scolaires et week-ends, prévus de longue date, sont identiques dans les deux versions ; une comparaison avec la veille ou la semaine précédente les signalerait à tort. La référence doit être publiée avant la date, une version purgeant les jours passés (la version du 10/12 ne garde que 1 762 courses du 08/12). Comptage par jour du calendrier GTFS (une course à 24:30 compte pour la veille, de la même façon dans les deux versions), en ne lisant que `trips.txt`, `routes.txt` et le calendrier (environ 1 s pour dix dates). Sans version publiée 7 jours avant (début de l’historique : avant le 29/11/2026), la référence est vide. Un échec n’arrête pas le pipeline (avertissement). `make planned-offer PLANNED_OFFER_ARGS="--service-date-from 2026-12-01 --service-date-to 2026-12-10"` la recalcule sans relancer le pipeline (`--dry-run` : résumé seul). Offre **réduite** au-dessous de 90 % de la référence (`REDUCED_OFFER_MAX_SHARE`, `frontend/src/lib/offer.ts`) ; les ajustements ordinaires d’une version à l’autre restent de l’ordre de 1 %.
- Une date qu’aucune version ne couvre n’est pas traitée : avertissement, et archives laissées en place.
- **Période couverte** = calendrier (`calendar.txt`, ajouts de `calendar_dates.txt`) **restreint à `feed_start_date` / `feed_end_date`** de `feed_info.txt`, recalculée à chaque lecture. Quelques services anciens étendent le calendrier : la version du 01/12/2026 allait du 31/10/2026 au 31/08/2027 d’après son calendrier, mais ne prévoyait que 601 à 1 748 courses par jour en novembre, contre environ 21 700 en décembre. Son `feed_info.txt` déclare 01/12/2026 → 31/03/2027. **Aucune version archivée ne décrit donc novembre 2026** (versionnement commencé le 01/12) : les journées de novembre ne sont plus recalculées, et celles déjà en base viennent d’un GTFS très incomplet (courses sans correspondance, départs prévus manquants).

Les statistiques déjà en base ne dépendent plus du GTFS : une nouvelle version ne change la base que si l’on relance le pipeline.

**Réduction des versions passées** (`scripts/gtfs_prune.py`, `make gtfs-prune`, 17/12/2026 ; ROADMAP, étape 13) : une version par jour, 21 à 27 Mo chacune, soit environ 9 Go par an, dont l’essentiel dans `stop_times.txt` (163 Mo décompressé sur 183). Une version remplacée ne sert plus qu’à ses **dates servies** (celles pour lesquelles le choix ci-dessus la retient), avec la veille et le lendemain de chacune (un passage se rattache au jour du calendrier le plus proche parmi les trois), et à ses **dates de référence** pour l’offre réduite (dates dont elle est la version d’une semaine avant, `reference_version`) : sans elles, un recalcul de l’offre la comparerait à une référence presque vide. `trips.txt` et `stop_times.txt` sont réduits aux courses dont le service circule l’un de ces jours ; les autres fichiers (calendrier, arrêts, lignes, `feed_info.txt`) sont gardés tels quels, la période couverte ne change donc pas. Garde-fous : la version la plus récente n’est jamais réduite ; une version ne l’est qu’une fois toutes ses dates servies et de référence passées depuis 2 jours (`MIN_AGE_DAYS`) ; avant de remplacer l’archive, les courses actives et leur nombre d’horaires sont comparés jour par jour avec l’original. Le `.json` garde l’empreinte d’origine (`sha256` : une version republiée à l’identique n’est pas réarchivée) et décrit la réduction (`pruned` : date, empreinte et taille, courses gardées sur le total, dates servies, de référence et jours gardés). Simulation par défaut ; `make gtfs-prune GTFS_PRUNE_ARGS="--apply"` (sous `tcl`) remplace les archives, sans retour possible (seule la base est sauvegardée, et TCL ne garde pas d’historique). **Chaque jour**, après le calcul du matin, dans le même service (`deployment/run.sh aggregate`, jamais pendant le téléchargement d’une version) : `--apply --min-age-days 30`, une version restant complète 30 jours après sa dernière date servie ou de référence (marge pour constater un problème) ; le passage de 12:00 ne trouve en général plus rien. Un échec de la réduction fait échouer le service (courriel), le calcul étant déjà importé. Essai du 17/12/2026 sur la version du 04/12 (dates servies 04 → 07/12 entre des versions espacées, de référence 11 → 14/12) : 78 714 courses sur 171 282, 26,8 → 12,5 Mo ; offre prévue du 04 au 16/12 et recalcul des captures du 05 au 07/12 (11 868 statistiques horaires, 34 475 courses) identiques avant et après. Avec une version par jour, environ quatre jours gardés par version.

**Version manquante de novembre 2026** (constaté le 04/12/2026) : le catalogue [Transitland](https://www.transit.land/data/feeds/f-u05-tcl~systral) (flux `f-u05-tcl~systral`, même `GTFS_TCL.ZIP`, GTFS statique seulement) a archivé la version **récupérée le 18/11/2026, valable du 18/11/2026 au 18/03/2027**, SHA-1 `e3452df5afc10f56e1a75a2bd61fe60b2b25fd4c` (la précédente date du 18/10/2025). Elle couvre les captures de novembre (à partir du 20/11), mais son téléchargement est **payant** : récupération abandonnée le 11/12/2026. Si elle devient accessible (ou si une autre source la fournit), vérifier son empreinte (`sha1sum`), l’archiver avec `make gtfs-add GTFS_FILE=… GTFS_FIRST_SEEN=2026-11-18`, puis relancer le pipeline sur `--service-date-from 2026-11-20 --service-date-to 2026-11-30` et contrôler le rapprochement avec `make diagnose` (une version intermédiaire entre le 18/11 et le 01/12 a pu exister).

## Alertes trafic

La collecte relève les alertes toutes les 2 minutes (toutes les 15 minutes avant le 04/12/2026 : une alerte courte, comme une « Reprise de la circulation » de 18 min, pouvait échapper aux relevés), n’écrit un relevé que si son contenu a changé, et archive ces relevés (`.alerts.json`) avec les captures du jour, dans le dossier des données puis dans l’archive quotidienne. L’agrégation les relit en même temps que les captures : pour chaque date de service, elle connaît les alertes **réellement publiées ce jour-là**, même terminées et retirées du flux depuis. Elle y ajoute le flux actuel (`scripts/alerts_loader.py`, pages de 1 000), utile pour les journées antérieures aux relevés ; si ce flux ne répond pas (erreur HTTP ou réseau, délai dépassé, réponse illisible), l’agrégation continue avec les seuls relevés. Une alerte est identifiée par `alert_key` : empreinte de sa ligne commerciale et d’exploitation, de son type d’objet, de son titre et de son début, préfixée par `a` (ex. `a5094b4fdd45dd922`). Le champ `n` de l’API n’est que le rang de l’alerte dans la réponse : il change au fil de la journée et désigne ensuite d’autres alertes (voir [`doc/api-donnees-grand-lyon.md`](doc/api-donnees-grand-lyon.md)) ; jusqu’au 04/12/2026, il servait de clé, d’où des doublons et des alertes écrasées (58 sur 354 le 02/12/2026). La fin et le message ne font pas partie de la clé, TCL les modifiant sur une alerte publiée : pour une même alerte, la version la plus récente l’emporte (`AlertBook`). Après chaque import, une ancienne alerte à identifiant numérique n’est retirée que si elle fait doublon (même titre, même début, mêmes lignes) avec une alerte actuelle ou une autre ancienne (celle qui finit le plus tard est gardée) ; les autres restent, car les alertes terminées avant le 01/12/2026 n’existent que sous cette forme et aucun recalcul ne peut les recréer. Les identifiants numériques d’anciens exports sont ignorés à l’import ; le frontend dédoublonne en plus par contenu (titre, cause, sévérité, période). Puis elle :

- **annote les créneaux** (`has_alert`, `alert_label`) qui chevauchent une alerte de la ligne ;
- **alimente `service_alerts`** (`extract_service_alerts`), avec le texte détaillé de l’alerte (`message`, espaces insécables et tabulations normalisés par `clean_alert_message` ; colonne ajoutée le 04/12/2026, vide pour les alertes importées avant).

Un recalcul retrouve donc les alertes de l’époque. Les journées collectées avant le 01/12/2026 n’ont pas de relevés : seules les alertes encore publiées au moment du calcul, ou déjà présentes dans `service_alerts`, s’y appliquent.

Les alertes `typeobjet` = `network` sont ignorées (`IGNORED_ALERT_OBJECT_TYPES`) : le 05/12/2026, l’API en a publié une copie par ligne avec un titre emprunté à une autre alerte et changeant à chaque relevé, soit ~48 fausses alertes par ligne du 05 au 09/12 (voir [`doc/api-donnees-grand-lyon.md`](doc/api-donnees-grand-lyon.md)). L’import ne faisant que mettre à jour ou ajouter des alertes, celles déjà en base se retirent avec `make db-sync-alerts` (voir « Base de données »).

Une alerte concerne une ligne par son code commercial (`ligne_cli`), son code d’exploitation (`ligne_com`) ou `listeobjet` quand `typeobjet` = `line` (pour `stop_point`, `listeobjet` contient des arrêts). `niveauseverite` : plus la valeur est basse, plus c’est grave (20 = perturbation). Le frontend affiche ⚠️ sur les créneaux concernés par une perturbation, ℹ️ (neutre) quand il n’y a que des informations (`typeseverite` `OTHER_EFFECT` ou `UNKNOWN_EFFECT`, `isDisruption` dans `lib/alerts.ts` ; ex. « Tarification spéciale Rhônexpress », valable de 2025 à 2100).

**Affichage dans le frontend** (`frontend/src/lib/alerts.ts`) : pastille « Perturbation » (`SIGNIFICANT_DELAYS`, en rouge) ou « Information » (`OTHER_EFFECT`, en neutre) ; titre sans le tiret final que TCL ajoute (« Déviée deux sens - » → « Déviée deux sens », « Travaux de voirie -  jusqu'au 04/01/27 » → « Travaux de voirie · jusqu'au 04/01/27 ») ; cause avec une majuscule et période lisible (« Du 16/11/2026 04:30 au 01/03/2027 01:30 », « Le 02/12/2026 de 10:31 à 15:30 ») ; puis le message, coupé à trois lignes dans le popover du badge ⚠️ (texte complet au survol) et complet dans les panneaux.

## Coupures de collecte

Une coupure est un intervalle de plus de 5 min (`--snapshot-gap-threshold-minutes`) pendant lequel les données manquent : soit aucune capture entre deux captures consécutives (d’après les horodatages des noms de fichiers), soit des captures **vides alors que le GTFS prévoit des courses en circulation**. Elle est enregistrée dans `collection_gaps` avec une **cause** :

| Cause | Signification | Comment on la reconnaît |
|---|---|---|
| `collecte` | Serveur ou collecteur arrêté | Aucune tentative pendant l’intervalle |
| `api` | API Grand Lyon indisponible | Le collecteur a laissé des marqueurs `.error` |
| `flux_vide` | Flux temps réel vide alors que des courses sont prévues | Captures sans aucun passage pendant qu’au moins une course du GTFS en vigueur circule (entre son départ et son arrivée prévus, `scripts/planned_service.py`) |

- **Un incident par panne** : les intervalles qui se chevauchent ou se touchent sont fusionnés, avec la cause la plus grave (`collecte`, puis `api`, puis `flux_vide`). Nuit du 03/12/2026 : flux vide dès 00:54 alors que 32 courses étaient prévues à 01:00, appels en échec entre 01:02 et 01:36, dernière course prévue vers 01:42 : un seul incident `api` de 00:52 à 01:42 (auparavant trois coupures, séparées par des captures réussies mais vides).
- Un flux vide va de la dernière capture normale à la première capture normale suivante (non vide, ou vide sans course prévue). Un flux vide sans course prévue (de 01:45 à 03:10 environ en semaine) n’est pas une coupure. Le flux s’éteint vers 00:46–00:54 en semaine alors que des courses circulent jusque vers 01:45 : un incident `flux_vide` est donc attendu presque chaque nuit.
- La pause planifiée 01:00–04:30 (Paris) est ignorée jusqu’à la date `COLLECTION_PAUSE_UNTIL` (bascule en 24 h/24), puis tout trou de nuit est une coupure. Sans cette variable, la pause est supposée chaque nuit.
- La lecture d’une période part de la dernière capture antérieure (archives traitées comprises) : une panne commencée avant la période est bien enregistrée. Une coupure nouvellement détectée remplace en base celles qui la chevauchent. Le pipeline journalier enregistre les coupures **au fil des dates importées** (les dernières en fin de lecture) : un traitement interrompu garde les coupures déjà vues.
- **Une ligne sans passage alors que les captures existent n’est pas une coupure** : ses créneaux apparaissent en gris « prévu », sans badge.
- Audit des sources (y compris `processed_archives/`, dates en heure de Paris) : `make detect-gaps DETECT_GAPS_ARGS="--date-from 2026-11-28 --date-to 2026-11-28"`, avec `--register-in-database` pour synchroniser PostgreSQL. Pour repérer les flux vides, l’audit lit le début de chaque capture (`nb_results`) et la version du GTFS en vigueur à chaque date (`--gtfs-dir`, jamais le GTFS courant par défaut : une date sans version n’a pas de détection de flux vide) ; `--no-empty-feed` ne cherche que les trous, sans lire les captures (plus rapide, mais n’utilisez pas `--register-in-database` avec : les incidents fusionnés seraient remplacés par les seuls trous).

Dans la grille, les heures touchées affichent un badge ⏸️ avec la cause (la note « statistiques incomplètes » n’apparaît qu’une fois sous la liste) et sont exclues du résumé journalier, sans changer leur couleur. La cause `flux_vide` date du 04/12/2026 : les journées antérieures n’en ont qu’après un recalcul (`make pipeline`). Les coupures enregistrées avant le 01/12/2026 sont toutes classées `collecte` (pas de marqueurs à l’époque).

## Base de données

PostgreSQL 16 (`make up`, port `5432`, volume nommé). `postgres/init.sql` crée le schéma à la première initialisation ; l’importeur applique aussi les migrations (colonnes ajoutées depuis). Il lit d’abord l’état du schéma dans le catalogue et n’exécute que les migrations manquantes, dans une transaction courte validée avant l’import (`ensure_schema()` dans `scripts/import_to_db.py`) : un `ALTER TABLE` garde un verrou exclusif jusqu’au commit, et bloquerait sinon les lectures du frontend pendant tout l’import d’une journée.

| Table | Clé | Contenu |
|---|---|---|
| `hourly_line_stats` | `service_date, line_id, direction_id, hour_slot` | Statistiques horaires |
| `trip_journeys` | `… hour_slot, trip_id` | Une fiche par départ GTFS prévu, enrichie si la course est vue dans le flux. Le pipeline journalier écrit **toutes** les courses prévues de la date, y compris celles des lignes dont aucune course n’a été vue ce jour-là (nuits Pleine Lune pendant l’ancienne pause de collecte, lignes sans temps réel) ; le mode export ne le fait que pour les lignes observées, une date en bordure de période n’ayant que quelques observations. V2 : `start_delay_source`, `end_delay_source` (`mesure` par la position des véhicules ou `estimation` du flux ; pour l’arrivée seulement, `repli_gps` depuis le 15/12/2026, arrivée estimée d’après la dernière position GPS, contrainte `trip_journeys_end_delay_source_check` remplacée par la migration de l’importeur ; NULL sans valeur ou pour les fiches calculées avant la V2) et `start_delay_estimate_sec`, `end_delay_estimate_sec` (estimation `E`, gardée même quand la mesure la remplace) ; `route_modified`, `served_start_offset_sec` (trajet modifié : la fiche décrit la partie desservie, voir Calculs) |
| `trip_stop_delays` | même clé que `trip_journeys` | V3 (16/12/2026) : retards à chaque arrêt d’une course (voir Calculs, « Retards à chaque arrêt »), une ligne par fiche qui en a ; `source` (`mesure` ou `estimation`), tableaux alignés sur les arrêts prévus `stop_ids`, `scheduled_sec`, `delay_sec` (élément NULL : retard inconnu ; contraintes de cardinalité). Remplacée avec `trip_journeys` (mêmes suppressions par date ou par date et ligne, même transaction). Environ 22 000 lignes et 10 Mo par jour de semaine, toutes conservées (environ 3,5 Go par an, pour des statistiques par tronçon sur plusieurs semaines) |
| `stops` | `stop_id` | V3 (16/12/2026) : référentiel des arrêts du GTFS en vigueur (`stop_name`, `stop_lat`, `stop_lon` NULL si absentes, `parent_station`), environ 14 000 arrêts, mis à jour à chaque import (`INSERT … ON CONFLICT DO UPDATE`) ; un arrêt retiré du GTFS reste |
| `service_alerts` | `alert_id` (`alert_key`, empreinte du contenu de l’alerte) | Alertes avec période, lignes, sévérité |
| `collection_gaps` | `gap_start_at, gap_end_at` | Coupures (UTC), durée et `cause` |
| `service_date_imports` | `service_date` | Dernier calcul de chaque journée par le pipeline journalier (`imported_at`) et version du GTFS utilisée (`gtfs_first_seen`, `gtfs_sha256` ; NULL sans historique des versions) ; remplie depuis le 11/12/2026, un échec d’écriture n’arrête pas le pipeline (avertissement) |
| `planned_offer` | `service_date, line_id` | Courses prévues par la version du GTFS du calcul et par celle d’une semaine avant (`reference_trip_count`, NULL sans version assez ancienne), dates de publication des deux versions ; une ligne retirée a 0 course prévue (voir « GTFS et versions », offre réduite) |
| `task_runs` | `task` (`collect`, `collect-vehicles`, `aggregate`) | Dernière réussite (`last_success_at`), dernière tentative (`last_attempt_at`) et son résultat (`last_attempt_ok`, NULL tant qu’elle est en cours) de chaque tâche, lus par le bloc « Statut » ; écrite par les collecteurs et par le calcul planifié (voir « Collecte » et « Déploiement »), jamais par le pipeline lancé à la main ; créée par `init.sql` et la migration de l’importeur |

- L’importeur lancé sur l’hôte se connecte à `localhost:5432` avec `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` (environnement ou `.env`). Il ignore `DB_HOST` du `.env` (valeur `db` réservée à Compose) ; un `DB_HOST` exporté dans le shell est respecté.
- PostgreSQL et le frontend ont `restart: unless-stopped` : ils repartent seuls après un redémarrage du serveur ou de Docker (sinon l’agrégation de 05h30 échoue avec « Connection refused »), sauf s’ils ont été arrêtés volontairement. Docker doit lui-même démarrer au boot (`sudo systemctl enable docker`) ; sous Podman, il faut `sudo systemctl enable podman-restart`.
- `make down` arrête les conteneurs sans supprimer le volume ; n’utilisez `down -v` que pour effacer les données.
- **Resynchronisation des alertes** : `make db-sync-alerts` (`aggregate_tcl_passages.py --sync-alerts`) relit tous les relevés d’alertes (fichiers et archives, sans décoder les captures ; ~4 min pour une semaine d’archives, à lancer dans `tmux` sur le serveur), y ajoute le flux actuel si des identifiants sont disponibles, et compare `service_alerts` au résultat : alertes absentes de la base, et alertes `alert_key` en base qu’aucun relevé ne justifie plus (règle de filtrage changée, comme les alertes `network` du 05/12/2026), avec leurs titres. Simple aperçu par défaut ; `make db-sync-alerts CONFIRM=oui` (`--apply`) met à jour ou ajoute les premières et supprime les secondes. Ne sont jamais supprimées : les anciennes alertes à identifiant numérique (hormis leurs doublons, comme à l’import) et celles terminées avant le premier relevé, que les relevés ne couvrent pas. Sans relevé trouvé, la commande s’arrête sans rien modifier. Les annotations des créneaux (`has_alert`, `alert_label`) ne changent qu’au recalcul des journées concernées.
- **Migrations seules** : `make db-migrate` applique les migrations manquantes sans rien importer (lancé par `make update` quand le schéma change). Si `FRONTEND_DB_USER` et `FRONTEND_DB_PASSWORD` sont définis, il crée aussi ce rôle (ou met à jour son mot de passe) avec `SELECT` seul sur les tables, y compris celles créées par les migrations suivantes (`ALTER DEFAULT PRIVILEGES`). Le frontend l’utilise à la recréation du conteneur (`docker compose up -d frontend`).
- **Sauvegarde** : `make db-backup` (`deployment/db_backup.sh`) écrit un `pg_dump -Fc` vérifié (`pg_restore --list`) dans `TCL_DATA_DIR/backups/postgres/` (`BACKUP_DIR` pour un autre dossier) et garde les 14 plus récents (`BACKUP_KEEP`). Sur le serveur, le timer `tcl-db-backup.timer` la lance chaque jour à 06h00, après l’agrégation. Restauration, agrégation et recalcul arrêtés : `make db-restore BACKUP_FILE=…/tclfiability-AAAAMMJJ-HHMMSS.dump CONFIRM=oui` (remplace toute la base ; droits non restaurés : relancez `make db-migrate` pour ceux du rôle du frontend). La base se recalcule depuis les archives : ces sauvegardes évitent des heures de recalcul, mais seule une copie du dossier des données (archives, GTFS) protège ce qui est irremplaçable.

## Frontend

Application Next.js (App Router, TypeScript) dans Compose. `frontend/start.sh` choisit le mode selon `FRONTEND_MODE` : développement (`npm run dev`, rechargement à chaud, par défaut) ou production (`npm run build` puis `npm run start`, à utiliser sur le serveur public ; le build se refait à chaque démarrage du conteneur, site indisponible environ une minute). Elle se connecte à PostgreSQL via `DB_HOST=db`. `next.config.mjs` envoie des en-têtes de sécurité sur toutes les réponses (`nosniff`, refus de l’affichage en cadre, `Referrer-Policy`, `Permissions-Policy`, sans `X-Powered-By`) et, en production seulement, une politique CSP limitée au site lui-même (le mode développement a besoin d’`eval` et du WebSocket de rechargement). Toutes les commandes npm passent par le conteneur : `make frontend-dev` lance le service, tandis que `make frontend-check` effectue lint, vérification TypeScript et build dans des conteneurs ponctuels. Utilisez `make frontend-install` après une modification des dépendances npm. L’image repose sur Node 26 (`node:26-alpine`). eslint reste en version 9, malgré l’avertissement « deprecated » de npm : les plugins inclus dans `eslint-config-next` 16.4 (`eslint-plugin-import`, `eslint-plugin-react`, `eslint-plugin-jsx-a11y`) ne prennent pas en charge eslint 10. TypeScript reste en 5.x, `typescript-eslint` exigeant une version inférieure à 6.1.

- **Grille « pyramide horaire »** : une colonne par jour, dans l’ordre chronologique (la plus récente à droite ; sur mobile, cartes empilées, la plus récente en haut et dépliée d’emblée, chevron ▸/▾ sur chaque carte), 24 créneaux de 00:00 à 23:00 ; **8 jours au maximum** pour que la grille tienne en largeur (`MAX_PERIOD_DAYS`, `frontend/src/lib/period.ts`) : sans période, les 8 dernières dates ; une date seule donne 8 jours à partir d’elle (ou jusqu’à elle) ; le calendrier de fin n’offre que les 8 jours à partir du début, et une période plus longue (lien ancien, URL modifiée) est raccourcie par la fin, aussi par `/api/stats` ; largeur des barres strictement proportionnelle au volume du créneau (départs prévus, ou courses vues dans le flux si elles sont plus nombreuses), 4 px au minimum pour que la couleur reste visible ; le nombre est écrit dans la barre s’il y tient, sinon juste à sa droite (mesuré à l’affichage, recalculé quand la colonne change de largeur) ; toute la ligne du créneau est cliquable, même quand la barre est fine ; en gris « prévu » si aucune course n’a été vue ; couleur = écart estimé à l’arrivée.
- **En-tête** : bandeau d’accueil (« Votre ligne est-elle à l’heure ? », phrase d’accroche, trois étapes : choisir une ligne, visualiser sa fiabilité horaire, cliquer sur le jour ou la barre horaire pour plus de détail), puis « Comment lire ces chiffres », replié par défaut : écarts mesurés par GPS (◉) ou estimés (par TCL, ou pour l’arrivée d’après la dernière position GPS), prudence sur un départ estimé, courses suivies, couleurs et hachures des créneaux et des journées (seuils lus dans `lib/delays.ts`), coupures, alertes, annonces incohérentes.
- **Terminus** : le frontend nomme « terminus » ce que les données appellent `direction_id` (nom du terminus de la course, ex. « Hôp. Feyzin Vénissieux ») : filtre « Terminus » (« Tous les terminus »), regroupement des courses et récapitulatifs par terminus. Les identifiants de code (`direction_id`, `DirectionSummary`) restent inchangés.
- **Filtres** : ligne, terminus, période de service (du → au) et comparaison, alignés sur une ligne avec la même hauteur et la même typographie ; leurs aides, courtes, sont regroupées sous la barre ; un filtre par ligne sur mobile, sans la comparaison (masquée sous 640 px, la grille mobile ne l’affichant pas). Sur écran tactile (`pointer: coarse`), la date de fin utilise le sélecteur natif du téléphone (valeur ramenée dans la période autorisée, iOS n’appliquant pas toujours `min`/`max`) ; à la souris, le calendrier maison (`EndDatePicker`), qui s’ouvre dès qu’une date de début est choisie.
- **Légende** : sous les filtres ; repliée derrière un bouton « Légende » sous 640 px. Sur écran tactile, les bandeaux repliables (légende, aide, alertes, coupures) font au moins 44 px de haut.
- **Comparaison de périodes** (« Comparer avec », paramètre d’URL `compare=-7`) : chaque date affichée est comparée à la date décalée de N jours : semaine précédente (−7 j), 2 ou 4 semaines avant, ou « Autre date… » (date de début libre ; un décalage qui n’est pas un multiple de 7 est signalé, les jours de la semaine ne correspondant plus). Chaque heure montre **deux barres** à la même échelle de largeur : la date affichée, puis, plus fine et plus pâle, la date comparée (clic : panneau des courses de cette date) ; l’en-tête de chaque jour a une **seconde ligne** avec la date comparée et sa pastille (clic : détail de la journée), ou « sans données ». La période comparée est chargée par un second appel à `/api/stats`, limité comme la première à 8 jours. Sur mobile, seule la période affichée apparaît.
- **Couleur d’un créneau** : pire terminus, chaque terminus coloré par le retard médian de ses arrivées estimées (les courses sans arrivée estimée sont ignorées ; un terminus sans aucune ne colore pas le créneau). Si moins de la moitié des courses prévues ont une arrivée estimée (`PARTIAL_ARRIVAL_COVERAGE`), la barre est **hachurée** et le panneau des courses l’indique : la couleur repose sur peu de données.
- **En-tête de jour** : pastille colorée selon la part des courses arrivées à l’heure (±5 min) **parmi les arrivées estimées** (les courses non collectées, sans temps réel, sans arrivée estimée ou à l’annonce incohérente ne comptent ni à l’heure ni en retard), hors heures de coupure ; **hachurée** si moins de la moitié des courses prévues ont une arrivée estimée (`isPartial`, même seuil que les barres) : ≥ 90 % vert, 75–90 % orange, < 75 % rouge (`DAY_ON_TIME_GREEN_MIN`, `DAY_ON_TIME_ORANGE_MIN` dans `lib/delays.ts`) ; pastille sur la ligne de la date ; le pourcentage, le nombre d’arrivées estimées et les seuils s’affichent dans le même popover que les badges, au survol, au clic, au toucher ou au clavier ; bouton ⏸️ des coupures du jour (même bouton que dans la grille, détail et cause au survol) ; badge ⚠️ de toutes les alertes du jour (le badge compte les perturbations ; ℹ️ neutre et nombre d’informations s’il n’y a que des informations ; détail « 1 perturbation · 1 information », perturbations d’abord). Une alerte présente à **toutes** les heures de la journée qui ont des données n’est signalée que là : le badge ⚠️ d’un créneau ne compte que les alertes propres à certaines heures (`buildDayAlertKeys` dans `HourlyGrid.tsx`), pour ne pas répéter la même alerte à chaque ligne. Sur mobile, les badges d’un créneau sont à droite de sa barre, sur la même ligne. Le calcul se fait course par course : un terminus sans arrivée estimée (115 vers Bellecour, sans temps réel sur les derniers arrêts) n’entre pas dans le pourcentage.
- **Barre d’un créneau** : pas de popover ; le survol (ou le focus clavier) la met en évidence, un clic ouvre le panneau des courses (voir plus bas).
- **Tableau compact des courses** (panneau d’un créneau et détail d’une journée) : groupé par terminus, chaque groupe ayant pour en-tête le récapitulatif de son terminus (`DirectionSummary`, sur deux lignes : le terminus, puis chaque valeur précédée de son intitulé : « Arrivée (médiane) » écart médian à l’arrivée, « Suivies N sur M » courses dont départ et arrivée sont mesurés ou estimés, sur prévues, « ↺ N trajets modifiés » (`modified_trip_count`, compté par `/api/stats` sur `trip_journeys.route_modified`), « ⚠ N annonces écartées » annonces incohérentes ; détail au survol ; récapitulatif seul pendant le chargement des courses). Une ligne par course (`TripTable`), colonnes « Départ », « Arrivée » et « Trajet » sous-titrées « prévu · écart » : heure de départ, heure d’arrivée et durée du trajet prévues, chacune suivie de son écart en minutes (coloré, barré pour une annonce incohérente ; **◉** quand il est mesuré par la position GPS du véhicule (« Donnée issue des relevés GPS du véhicule » au survol du symbole, `MeasuredMark`), V2, la durée l’étant si départ et arrivée le sont ; sens et nature en toutes lettres au survol, ex. « Arrivée mesurée par GPS 3 min après l’heure prévue », « Départ estimé à l’heure prévue », « Arrivée estimée d’après la dernière position GPS, 3 min après l’heure prévue » pour le repli GPS, sans ◉), état des données, suivi de **↺** pour un trajet modifié (détail au survol : « parti en cours de route, 9 min après le premier arrêt prévu », « terminé 8 min avant le terminus prévu » ; dans le détail de la course, même phrase, heures et durée de la partie desservie) (pastille pleine : départ et arrivée connus, mesurés ou estimés ; demi-pastilles : départ ou arrivée seulement ; cercle vide : sans temps réel, course vue dans le flux avec l’horaire théorique seulement ; point : non collectée ; ⚠ : annonce incohérente, hors statistiques). Un clic sur une course ouvre sa vue arrêt par arrêt dans le même panneau (voir « Vue d’une course » ci-dessous).
- **Vue d’une course** (V3, `TripView`, [`doc/plan-v3.md`](doc/plan-v3.md), étape 6) : un clic sur une course (panneau d’un créneau ou heure dépliée du détail d’une journée) **remplace le contenu du panneau** par la vue de la course ; la liste reste montée, cachée, et on y revient **à la même position de défilement**, focus rendu à la ligne de la course, par le bouton « ← Courses de 08 h » (« ← Journée du 4 décembre » depuis une journée), par Échap (un premier appui revient à la liste, un second ferme le panneau) ou par le retour du navigateur (l’ouverture ajoute une entrée d’historique, `pushState` ; le retour la retire, `popstate`). La course entre dans l’URL (`…&date=2026-12-04&hour=8&trip=<trip_id>`) : un tel lien ouvre directement le panneau du créneau sur la course (statistiques du créneau chargées par `/api/stats?date=…`, même hors de la période affichée ; course introuvable : liste du créneau, paramètres retirés). Mise en page : le panneau ne défile plus ; **partie fixe** en haut (retour, « Course de 08:04 → terminus », état des données et identifiant GTFS au survol du titre, récapitulatif, courbe) et **seule la liste des arrêts défile** dessous, sous un en-tête de colonnes (Arrêt, Prévu, Écart), « Lire cette vue » en fin de liste ; écran de moins de 620 px de haut : tout défile. **Récapitulatif** de la fiche (`trip_journeys`) en **billet**, sans cadre : **Départ** à gauche, **Arrivée** à droite et, au centre, la durée du **Trajet** posée sur le trait qui les relie (« Partie desservie » et trait pointillé pour un trajet modifié) ; valeur réelle en grand (◉ si mesurée par GPS), puis l’écart en minutes coloré (barré pour une annonce incohérente, « écart inconnu » sans valeur) puis la valeur prévue ; durées arrondies à la minute (« 44 min », « 1 h 05 », `formatTripDuration`) ; notes « annonce incohérente », « absente du flux », trajet modifié au-dessus, lieu de mesure en une ligne dessous **seulement s’il sort de l’ordinaire** (départ estimé à un arrêt proche du départ, arrivée estimée avant le terminus ou d’après la dernière position GPS, course sans aucune estimation), ◉ disant déjà qu’une valeur est mesurée au premier arrêt ou au terminus ; au-dessus de la courbe, une mention seulement si les retards de la liste sont **estimés par TCL** (« en avance en début de ligne »), la précision des mesures GPS (±30 s) étant dans « Lire cette vue » ; **courbe du retard** le long de la ligne, titrée « Retard au fil des arrêts » (`DelayCurve`, SVG d’environ 90 px sans bibliothèque, arrêts en abscisse, échelle d’au moins −3 à +3 min pour qu’une course calme paraisse plate, graduée en minutes en marge (haut, 0, bas), ligne de référence à 0, tronçons colorés par leur dérive, arrêts non desservis grisés ; survol ou toucher d’un arrêt : la liste défile jusqu’à lui ; sur écran tactile, glisser le doigt le long de la courbe parcourt les arrêts et la liste suit, et le survol, le toucher ou le clic d’un arrêt de la liste y place le curseur ; un clic à la souris (courbe ou liste) **fige l’arrêt** (curseur épais) : le survol ne le déplace plus, un clic sur un autre arrêt le déplace, un second clic sur lui le libère ; au toucher, rien n’est figé (pas de survol à bloquer) ; `aria-hidden`, la liste en est l’alternative textuelle) ; sous la courbe, une **ligne de détail** de l’arrêt sélectionné (nom, écart, dérive du tronçon en toutes lettres), de hauteur réservée ; **liste des arrêts** (« thermomètre », valeurs de `trip_stop_delays` par `/api/trips/stops`) : pastille colorée par le retard (seuils de la grille), nom, heure prévue, retard en minutes (en couleur seulement hors de la plage « à l’heure », texte neutre sinon) ; arrêt non daté : cercle vide et « — », la dérive suivante partant du dernier arrêt daté ; entre deux arrêts, trait coloré par la **dérive** du tronçon (`< −60 s` bleu rattrapée, `≤ 60 s` vert dans le bruit de mesure, `≤ 180 s` orange, au-delà rouge, gris inconnue ; `DRIFT_*` dans `lib/delays.ts`, `driftClass` dans `lib/tripStops.ts`), seule la couleur du trait la montre dans la liste ; son texte au-delà d’une minute (« ▲ +3 min sur ce tronçon », « ▼ −2 min rattrapées », « … depuis <arrêt> » à travers des arrêts non datés) est dans la ligne de détail sous la courbe, au survol de l’arrêt et pour les lecteurs d’écran. **Premier tronçon d’une course mesurée** (depuis le premier arrêt desservi) : gris, sans texte, raison au survol : le départ mesuré est daté à la sortie du rayon de 250 m (environ 30 s ou plus après le départ réel), les arrêts suivants à leur passage ; sa dérive paraîtrait rattrapée à tort. **Trajet modifié** : arrêts avant le premier et après le dernier arrêt desservi (`start_delay_stop_id`, `end_delay_stop_id`, `servedRange`) en pastille grisée et nom barré, heure prévue sans retard ni dérive, bandeau à la coupure (« Demi-tour à Cuire : 6 arrêts non desservis », « Départ en cours de route à … »). **En-tête et liste peuvent différer** : une arrivée (ou un départ) estimée d’une course mesurée par GPS (`E`, repli `E`, repli GPS) reste dans l’en-tête et pas dans la liste, et une course estimée peut avoir son arrivée datée avant le terminus (repli `E`) ; le terminus de la liste reste alors « — » avec une courte mention. Course à l’annonce incohérente : note en tête, arrêts affichés quand même. Course sans retards par arrêt : en-tête seul et « Aucune donnée temps réel arrêt par arrêt pour cette course » (les arrêts prévus d’une course sans données ne sont pas en base).
- **Détail d’une journée** (`DayPanel`) : un clic sur la date d’une colonne (ou « Détail de la journée » sur mobile) ouvre un panneau (aide repliée « Aide » en tête) avec une ligne par heure : couleur du créneau, courses prévues, courses suivies (départ et arrivée connus, mesurés ou estimés), part à l’heure, ⏸️ coupure, ↺ trajets modifiés (nombre, et total de la journée dans l’en-tête du panneau), ⚠ annonces incohérentes. Une heure se déplie sur ses courses, groupées par terminus sous leur récapitulatif, chargées à ce moment-là (plusieurs centaines par jour sur les lignes chargées).
- **Panneau des courses** (`TripsPanel`) : un **clic sur la barre** (ou un toucher, ou Entrée) ouvre ce tableau dans un panneau latéral, avec la note « couleur peu fiable » si la barre est hachurée (`partialColorNote` dans `lib/journeys.ts`), qui ne se ferme pas quand le pointeur s’éloigne (fermeture : bouton, Échap, clic sur le fond).
- **Encart « Les données du projet »** (`ProjectInfo`, sous la grille, replié ; chargé à l’ouverture par `/api/about` ; un panneau teinté à trois lignes, Données, Version et Changements, titre à gauche ou au-dessus sur mobile ; chiffres clés en tête, coupures, journées manquantes et journées à offre réduite en étiquettes, une carte par journée du CHANGELOG) : dernier calcul (heure de Paris, journée calculée) et date de publication de l’horaire théorique de la dernière journée (`service_date_imports`) ; journées manquantes entre la première et la dernière (aucune statistique, 10 au plus) ; journées calculées (nombre, première et dernière ; avant le 01/12/2026, `FULL_CALCULATION_SINCE`, mention de l’ancienne méthode, le GTFS de novembre étant introuvable), courses suivies et nombre de lignes, rythme de la collecte (passages toutes les 2 min, positions GPS toutes les 30 s depuis la première journée mesurée), part des départs et arrivées connus mesurés par GPS sur les 7 dernières journées, disponibilité de la collecte sur les 30 dernières journées calculées (coupures rognées à la fenêtre, durée par cause) ; les 10 dernières journées à offre réduite sur le réseau (courses prévues face à l’horaire d’une semaine avant, lignes retirées) ; version déployée (tag, lien vers le commit du dépôt public) ; les trois dernières journées du `CHANGELOG.md`, avec un lien vers le journal complet. Le conteneur ne voyant que `frontend/`, `deployment/site_info.sh` (lancé par `make update` et `make site-info`, aussi par `make up` et `make frontend-dev`) écrit la version (`git describe`) et une copie du CHANGELOG dans `frontend/generated/` (ignoré par git) ; la route les lit à chaque appel, sans rebuild (repli sur `../CHANGELOG.md` hors conteneur, « version de développement » sans fichier) et garde la réponse 5 min. Rien de propre à l’installation n’y figure. La fraîcheur de la collecte et la prochaine exécution du calcul s’affichent dans le bloc « Statut » ci-dessous.
- **Offre réduite** (`OfferBadge`, `lib/offer.ts`) : dans l’en-tête d’une journée, étiquette indigo **« Offre −30 % »**, seule sur sa ligne sous la date et les badges (à droite de la date sur mobile), quand la ligne a moins de 90 % des courses prévues une semaine avant pour cette date (plan de transport publié au dernier moment, grève) ; dans les panneaux d’une journée et d’un créneau, bandeau toujours déplié en tête des avis (`PanelNotices`) ; popover présenté comme celui de la pastille du jour (date, baisse en grand, barre des courses maintenues, courses prévues ce jour-là et une semaine avant avec la date de chaque horaire, réseau) ; au survol : courses prévues et dates des deux horaires, même comparaison pour tout le réseau, et rappel que la ponctualité porte sur les courses maintenues. `/api/stats` joint `planned_offer` à chaque créneau (`offer_*`, `network_*`). Une ligne entièrement retirée n’a aucune statistique ce jour-là : `/api/offer` donne ces journées (0 course prévue, au moins une dans l’horaire d’une semaine avant), chargées après les statistiques sur la période demandée (sinon à partir de la première date affichée), et la grille les ajoute en colonne vide avec l’étiquette **« Ligne retirée »**, sans pastille ni détail de la journée (`removedDays` de `HourlyGrid`).
- **Alertes et coupures dans les panneaux** (`PanelNotices`) : le panneau d’un créneau et celui d’une journée signalent les coupures de collecte ⏸️ (nombre et durée totale) et les alertes qui les concernent (« ⚠️ 1 perturbation · 1 information », « ℹ️ 1 information » s’il n’y a que des informations) par un bandeau replié ; un clic le déplie sur le même contenu que les popovers des badges (`CollectionGapList`, `AlertList`) ; rien si aucune. La légende des états des courses est elle aussi repliée (« Légende des états »).

| Route | Rôle |
|---|---|
| `GET /api/lines` | Lignes disponibles |
| `GET /api/lines/summary?line=C13` | Résumé de la ligne sur ses 7 dernières journées (`{ lineId, sentences }`, mêmes phrases que la page rendue côté serveur, `sentences` vide sans données) ; 400 si `line` est invalide, erreur 500 générique |
| `GET /api/stats?line=T4[&date=…\|&from=…&to=…]` | Statistiques horaires (dont arrivées estimées et arrivées à l’heure par créneau et sens), alertes et coupures (cause comprise) qui chevauchent les créneaux, offre prévue de la ligne et du réseau ; sans date : 8 dernières dates ; période limitée à 8 jours (une borne seule : 8 jours à partir d’elle ou jusqu’à elle ; au-delà, raccourcie par la fin) |
| `GET /api/trips?line=T4&date=YYYY-MM-DD&hour=8[&direction=…]` | Courses d’un créneau, chargées au survol |
| `GET /api/trips/stops?line=T1&date=YYYY-MM-DD&trip=<trip_id>` | V3 : arrêts d’une course dans l’ordre (`trip_stop_delays` dépliée par `unnest … WITH ORDINALITY`, noms et coordonnées de `stops`, l’identifiant à défaut de nom) : rang à partir de 0, horaire prévu, retard (null si inconnu) et dérive du tronçon qui y mène (retard − retard du dernier arrêt précédent connu, calculée par `withDrifts`, `frontend/src/lib/tripStops.ts`), avec la `source` de la course ; `{ "source": null, "stops": [] }` sans retards par arrêt ; erreur 500 générique, sans détail |
| `GET /api/offer?line=JD1&from=YYYY-MM-DD[&to=…]` | Journées où la ligne a été retirée par un plan de transport adapté (aucune course prévue, au moins une dans l’horaire d’une semaine avant), avec l’offre du réseau |
| `GET /api/status` | Bloc « Statut » : dernière réussite et dernière tentative des trois tâches (`task_runs`), `tasks` à `null` si la table est absente ou la base indisponible (réponse gardée 30 s) |
| `GET /api/about` | Encart « Les données du projet » : état des données, version déployée, trois dernières journées du CHANGELOG (réponse gardée 5 min) |

Les requêtes PostgreSQL du frontend expirent après 15 s et la connexion après 5 s (`frontend/src/lib/db.ts`) : une requête bloquée, par exemple par un verrou pendant un import, renvoie une erreur 500 au lieu d’attendre sans fin. Les routes écrivent ces erreurs avec `console.error`, lisibles avec `make logs-frontend`.

Les badges de coupure (⏸️) et d’alerte (⚠️) utilisent le sélecteur de variante emoji (`U+FE0F`) pour s’afficher de la même façon quelle que soit la police.

Sans paramètre `line` valide dans l’URL, aucune ligne n’est choisie : la grille est remplacée par une invitation à choisir une ligne et le bouton du filtre « Ligne » est mis en évidence (le bouton de réinitialisation revient à cette vue). Le sélecteur range les lignes par famille, d’abord celles qui publient des estimations temps réel : tramway, Rhônexpress, lignes C, trolleybus TB, bus, navettes, bus relais, cars (codes d’exploitation à 4 chiffres, temps réel sur une partie seulement), autres ; puis, marquées « sans temps réel », celles dont le flux ne publie aucune estimation (relevé des 27 et 28/11/2026) : métro, funiculaire et Pleine Lune (horaire théorique `T` seulement), navette fluviale (NAVI1) et lignes scolaires (JD, près de 600), absentes du flux. Tri numérique dans chaque famille (`getLineGroupId`, `LineSelector.tsx`). Un champ de recherche filtre les lignes ; une croix l’efface et rend le focus au champ.

- **Bloc « Statut : collecte et calcul »** (`StatusInfo`, juste au-dessus de l’encart précédent, replié ; chargé à l’ouverture par `/api/status`, rechargé chaque minute tant qu’il est ouvert) : une ligne par tâche (« Horaires temps réel aux arrêts », « Positions GPS », « Calcul de la veille ») avec une pastille d’état (à jour en vert, en retard en orange, interrompue et en échec en rouge, en cours et inconnu en gris), la dernière réussite (« il y a 3 min (15/12 à 16h02) », heure de Paris, âge calculé par le navigateur) et la prochaine exécution. Règles dans `frontend/src/lib/taskStatus.ts` (testées par `make frontend-test`) : annonces en retard au-delà de 10 min et positions au-delà de 5 min, interrompues au-delà de 30 min ; calcul en cours pendant 6 h après une tentative sans résultat, puis en échec, en retard au-delà de 30 h ; aucune erreur, chemin ni nom d’unité n’est affiché. Les horaires (120 s, 30 s, 05h30 et 12h00) sont recopiés de `deployment/run.sh` et `deployment/tcl-aggregate.timer` ; `tests/test_deployment.py` vérifie qu’ils concordent. Conception : [`doc/plan-statut.md`](doc/plan-statut.md).

**Référencement** (`frontend/src/lib/seo.ts`, testé par `make frontend-test`) : chaque ligne a son titre (« Ligne C13 : ponctualité heure par heure · Fiabilité des lignes TCL »), sa description et ses balises Open Graph, posés côté serveur par `generateMetadata` (`app/page.tsx`) d’après le paramètre `line` ; une ligne inconnue (absente de `hourly_line_stats`) ou une base injoignable retombent sur ceux de l’accueil. L’URL canonique d’une ligne est `/?line=C13`, sans les autres paramètres (date, terminus, comparaison). `/robots.txt` (`app/robots.ts`) ouvre le site sauf `/api/` ; `/sitemap.xml` (`app/sitemap.ts`) liste l’accueil et une entrée par ligne **avec temps réel** : au moins une arrivée mesurée ou estimée sur les 30 dernières journées calculées (`listRealtimeLineIds`, `lib/lines.ts`) ; les lignes sans temps réel (métro, scolaires JD…) restent accessibles mais hors sitemap. Tout est lu à chaque requête. **Résumé de la ligne** rendu côté serveur en tête de la grille (`loadLineSummary`, `lib/lines.ts` ; phrases dans `lib/lineSummary.ts`, testées), pour que chaque page ait un contenu propre : sur les 7 dernières journées calculées de la ligne, courses prévues, arrivées mesurées ou estimées, part à ±5 min (donnée à partir de 20 arrivées), retard médian à l’arrivée, part mesurée par GPS, terminus ; annonces incohérentes exclues, toutes heures comprises (contrairement à la pastille d’une journée, qui écarte les heures de coupure). La part à l’heure s’ajoute à la meta description. Quand on change de ligne sans recharger la page, `Dashboard` remplace le titre de l’onglet (`lineTitle`, ou le nom du site sans ligne) et recharge le résumé de la nouvelle ligne par `/api/lines/summary` (le résumé de l’ancienne disparaît aussitôt ; rien sans données ou en cas d’erreur). L’adresse publique vient de `SITE_URL` (voir « Configuration »), jamais du dépôt : sans elle, ni canonique, ni lien vers le sitemap, et `/sitemap.xml` est vide.

Composants principaux : `Dashboard`, `ProjectInfo`, `StatusInfo`, `OfferBadge`, `LineSelector`, `EndDatePicker`, `HourlyGrid`, `HourlyBar`, `SlotSummary`, `TripTable`, `TripView` (vue d’une course et sa navigation, `useTripView`), `DelayCurve`, `HourTrips`, `SidePanel` (coque des panneaux), `TripsPanel`, `DayPanel`, `AlertBadge`, `CollectionGapBadge` (`frontend/src/components/`). Formatage et état des courses : `frontend/src/lib/journeys.ts` ; arrêts d’une course (dérives, partie desservie, testés par `make frontend-test`) : `frontend/src/lib/tripStops.ts`. `HoverPopover` est le popover commun des badges ⏸️ et ⚠️ et de la pastille du jour : ouverture au survol, au clic, au toucher ou au focus, fermeture au clic extérieur ou avec Échap, rendu dans `document.body` au-dessus ou en dessous du déclencheur. Seuils et couleurs des retards, seuils de dérive : `frontend/src/lib/delays.ts` (seule définition côté frontend, aussi utilisée par `/api/stats`) ; libellés des causes de coupure : `frontend/src/lib/collectionGaps.ts`.

## Déploiement sur le serveur

Les services tournent sous l’**utilisateur système `tcl`** (jamais en root), dans des unités systemd **stables** : elles ne portent que l’utilisateur, les protections, les dossiers et les horaires, et lancent `deployment/run.sh <service>`, qui porte les réglages (intervalles, options). Changer un intervalle de collecte ne touche donc aucune unité. Choix et essai sur le serveur (protections ignorées dans les unités *utilisateur*) : [`doc/plan-deploiement.md`](doc/plan-deploiement.md).

| Unité | Rôle |
|---|---|
| `tcl-collect.service` | Collecte 24 h/24 ; relance après 10 s en cas d’échec, sauf identifiants refusés pendant 30 min (code 78) |
| `tcl-collect-vehicles.service` | Collecte d’essai des positions des véhicules toutes les 30 s, dans `TCL_VEHICLES_DIR` (voir « Positions des véhicules ») ; mêmes règles de relance |
| `tcl-aggregate.service` | `aggregate_tcl_passages.py --daily-import --catch-up --vehicles-dir …` (oneshot, `Nice=10`, E/S en priorité basse) |
| `tcl-aggregate.timer` | Chaque jour à **05h30**, relance à **12h00** (heure du serveur, à régler sur Europe/Paris), `Persistent=true` |
| `tcl-pipeline.service` | Recalcul demandé par `make pipeline-background` (voir « Agrégation et import ») |
| `tcl-shapes-archive.service` / `.timer` | `make shapes-archive` chaque jour à **07h30** (± 15 min, `Persistent=true`), vers `TCL_DATA_DIR/shapes/` |
| `tcl-db-backup.service` / `.timer` | `make db-backup` chaque jour à **06h00** (`Persistent=true`), vers `TCL_DATA_DIR/backups/postgres/` |
| `tcl-update.service` | `make update` (voir « Mise à jour ») |
| `tcl-auto-update.service` / `.timer` | Toutes les 15 min : déploie le dernier tag `vAAAA.MM.JJ` si la CI est passée (voir « Déploiement automatique par tag ») |
| `tcl-notify-failure@.service` | Alerte par courriel : déclenchée par `OnFailure=` de chaque service quand il échoue (voir « Alertes d’échec ») |

À 05h30, la veille est close (dernière arrivée GTFS + 2 h 10, soit vers 03h00-04h00). Le passage de 12h00 rattrape un échec passager (flux indisponible, base arrêtée) ; si la veille est déjà importée, il ne refait rien. Si le serveur était éteint, le timer se déclenche au démarrage et le rattrapage traite toutes les dates manquées.

Le calcul planifié (`run.sh aggregate`) est la seule exécution qui passe `--record-task aggregate` : il inscrit dans `task_runs` le début de la tentative puis son résultat (codes de sortie 0 et 3, « importé avec avertissements », en réussite ; « Rien à rattraper » n’écrit rien). Un pipeline lancé à la main n’écrit jamais dans le statut.

**Montages** : chaque service déclare `RequiresMountsFor=` sur le dépôt, les données et les positions. Si ces dossiers sont sur un montage (pool de disques, NAS), le service attend qu’il soit monté au démarrage, au lieu d’écrire dans le point de montage vide (fichiers ensuite masqués par le montage, absents du pipeline sans erreur).

**Protections** de chaque unité : `User=tcl`, `NoNewPrivileges`, `PrivateTmp`, `PrivateDevices`, `ProtectSystem=strict` (écriture seulement dans les dossiers des données et des positions ; fichiers temporaires de l’agrégation et du recalcul dans `/var/cache/tcl-aggregate` et `/var/cache/tcl-pipeline`, créés par systemd ; le dépôt et `/var/lib/tcl` pour la mise à jour seulement : `/var/lib/tcl` est le dossier personnel des deux services qui ont Docker, aucun service exposé à Internet ne peut y déposer un fichier), `ProtectHome` (`read-only` si le dépôt ou les données sont sous `/home`), noyau et cgroups protégés. **Docker équivaut à root** : seules la sauvegarde et la mise à jour reçoivent le groupe `docker` (`SupplementaryGroups=docker`) ; les collecteurs, qui lisent des données venues d’Internet, et l’agrégation n’y ont pas accès.

**Alertes d’échec** : chaque service déclare `OnFailure=tcl-notify-failure@%n.service`. Quand il échoue (agrégation en erreur, collecte arrêtée après ses relances), systemd démarre cette unité, qui envoie à `root` un courriel avec le statut de l’unité et les 40 dernières lignes de son journal (`run.sh notify-failure`, par `/usr/sbin/sendmail -t`). Les échecs des timers n’envoient rien sans elle, contrairement à cron. Elle tourne sous `tcl`, avec les mêmes protections, sans écriture dans les données ni identifiants Grand Lyon, et reçoit pour elle seule les groupes `msmtp` (lecture du mot de passe du relais) et `systemd-journal`. Prérequis sur le serveur : un relais vers une vraie boîte, par exemple `msmtp-mta` :

```bash
sudo apt install msmtp-mta bsd-mailx
sudo nano /etc/msmtprc         # serveur SMTP, compte, mot de passe d'application ; « syslog LOG_MAIL » pour le journal
sudo nano /etc/aliases         # root: adresse réelle (et le compte d'exploitation)
sudo groupadd -f msmtp && sudo chown root:msmtp /etc/msmtprc && sudo chmod 640 /etc/msmtprc
sudo dpkg-statoverride --update --add root msmtp 2755 /usr/bin/msmtp   # envoi depuis les autres comptes (cron)
echo test | mail -s "Test alerte" root
```

Sans relais ni groupe `msmtp`, `install.sh` prévient et seule l’alerte échoue. Essai après `sudo make install-units` : `sudo systemctl start tcl-notify-failure@tcl-aggregate.service.service` envoie le statut actuel de l’agrégation.

**Sans `sudo` au quotidien** : la règle polkit `deployment/tcl.rules` (installée dans `/etc/polkit-1/rules.d/50-tcl.rules`) permet aux membres du groupe `tcl` (l’utilisateur des services et le compte d’exploitation) de **démarrer, arrêter et relancer les seules unités `tcl-*`** ; ni `enable`, ni modification d’unités. Les unités lancent du code du dépôt, modifiable par `tcl`, mais sous `tcl`, jamais en root.

**Première installation, ou migration depuis les anciennes unités en root** : commandes manuelles, une seule fois, dans [`doc/plan-deploiement.md`](doc/plan-deploiement.md), étape 2, « Migration sur le serveur ». En résumé : vérifications (dépôt en HTTPS, polkit, groupes `docker` et `systemd-journal`, droits des dossiers parents avec `namei -m`), sauvegarde, arrêt de la collecte **et des timers**, déplacement éventuel du dépôt (**même nom de dossier**, sinon Docker Compose crée une base vide), création de l’utilisateur système `tcl` (sans shell, dossier `/var/lib/tcl`), `chown -R tcl:tcl` du dépôt, des données et des positions, identifiants en `root:tcl` 640, compte d’exploitation dans les groupes `tcl` et `systemd-journal`, puis `sudo make install-units`. Retour arrière décrit au même endroit.

`install.sh` (root : `sudo make install-units`) :

- remplace les marqueurs `@PROJECT_DIR@`, `@DATA_DIR@`, `@VEHICLES_DIR@`, `@STATE_DIR@`, `@PROTECT_HOME@` des unités (`deployment/paths.sh` : dossiers de `TCL_DATA_DIR`/`TCL_VEHICLES_DIR`, sinon ceux du service déjà installé, sinon `data/tcl-passages` et `<TCL_DATA_DIR>-vehicles`) et n’écrit que les unités modifiées ;
- installe la règle polkit, retire les anciens timers `tcl-collect-start`/`tcl-collect-stop` (collecte 04h30–01h00) ;
- crée `/etc/tcl-collect/credentials` (`root:tcl`, `640` : lu par systemd pour les services et par le groupe `tcl` pour les commandes `make`) pour `GRANDLYON_API_USERNAME`/`GRANDLYON_API_PASSWORD` ;
- ajoute `COLLECTION_PAUSE_UNTIL=<date du jour>` et `TCL_DATA_DIR=<dossier des instantanés>` au `.env` du projet s’ils sont absents (avertit si `TCL_DATA_DIR` diffère), copie une fois `data/gtfs/` et `data/daily_pipeline_state.json` du projet dans ce dossier ;
- crée les dossiers des données et des positions s’ils manquent (une unité dont un dossier en écriture manque ne démarre pas) ;
- active les collecteurs et les timers ; **relance la collecte seulement si son unité a changé** (une capture peut manquer), sinon la démarre si elle était arrêtée.

Sur le serveur, le **dépôt** est modifiable par le groupe `tcl` (écriture de groupe, dossiers en setgid, `core.sharedRepository=group`, `UMask=0002` pour `tcl-update`) : le compte d’exploitation, membre du groupe, peut éditer des fichiers ou lancer `git` (après `git config --global --add safe.directory <depot>`), et `make update` (sous `tcl`) peut modifier ses fichiers. Les commandes qui écrivent dans les **données** se lancent sous `tcl` : `sudo -u tcl make …` (par exemple `make install`, `make gtfs-refresh`). Les commandes de lecture (`make detect-gaps`, `gtfs-list`, `compare-positions`, `diagnose`) fonctionnent depuis le compte d’exploitation, membre du groupe `tcl` ; les journaux, grâce au groupe `systemd-journal`.

### Mise à jour

```bash
make update
```

Sur le serveur, `make update` démarre **`tcl-update.service`** (sans `sudo`, règle polkit), qui lance `deployment/update.sh` **sous `tcl`**, avec accès à Docker, puis affiche son journal. Ailleurs (poste de développement, anciennes unités), `make update-here` le lance directement. Le dépôt du serveur doit suivre `origin` en HTTPS (dépôt public : `tcl` n’a pas de clé SSH). `update.sh` fait `git pull --ff-only` (refusé s’il y a des modifications locales ou un historique divergent), puis **seulement ce que les fichiers modifiés exigent** :

| Fichiers modifiés | Action |
|---|---|
| (toujours, même sans nouveau commit) | `deployment/site_info.sh` : version et CHANGELOG pour le site, dans `frontend/generated/` |
| `requirements.txt` (ou `.venv` absent) | `make install` |
| `frontend/package.json`, `package-lock.json`, `Dockerfile` | frontend arrêté, `make frontend-install`, `up --build -d` |
| `scripts/import_to_db.py`, `postgres/` | `make db-migrate` (migrations du schéma) **avant** le frontend, qui lit les nouvelles colonnes dès le rechargement |
| `docker-compose.yml`, `frontend/next.config.mjs` | `up -d` puis redémarrage du frontend |
| autres fichiers du frontend (`.tsx`, `.css`…) | `FRONTEND_MODE=development` : rien, Next.js (dossier monté) les recharge à chaud ; `production` : redémarrage du frontend, qui refait le build (site indisponible environ une minute) |
| `scripts/`, `deployment/run.sh`, `requirements.txt` | **collecte redémarrée** sans `sudo` (une capture peut manquer) |
| unités (`deployment/*.service`, `*.timer`), `tcl.rules`, `install.sh`, `paths.sh` | **non appliqué** : message « relisez le changement, puis `sudo make install-units` » (seule étape qui demande root ; elle exécute du code du dépôt en root, d’où la relecture) |

`FORCE=1 make update` refait tout (refusé si une mise à jour, manuelle ou automatique, tourne déjà : verrou commun dans `/var/lib/tcl/update.lock`). Sans nouveau commit, seul `up -d` est lancé (redémarre les conteneurs arrêtés, recrée ceux dont la configuration ou le `.env` a changé). L’agrégation quotidienne prend le nouveau code à son prochain passage et les migrations s’appliquent au premier import ; un recalcul en cours (`tcl-pipeline`) garde l’ancien code jusqu’à sa fin. Avec les anciennes unités en root (avant la migration), `update.sh` relance la collecte avec `sudo` et rappelle la migration.

#### Déploiement automatique par tag

Pour mettre en production, il suffit de pousser un tag daté sur un commit de `main` :

```bash
git tag v2026.12.11 && git push origin v2026.12.11    # deuxième déploiement du jour : v2026.12.11.2
```

`tcl-auto-update.timer` lance toutes les 15 min `scripts/auto_update.py` (sous `tcl`, groupes `docker` et `msmtp`). Il prend le tag le plus récent de la forme `vAAAA.MM.JJ[.n]` et, s’il n’est pas déjà déployé :

| Situation | Résultat |
|---|---|
| Dépôt du serveur sur `main`, tag sur `origin/main`, avance rapide possible, CI GitHub réussie pour son commit (API publique, sans jeton ; dernière exécution de chaque contrôle) | **déployé** : `UPDATE_REF=<tag> deployment/update.sh` avance `main` jusqu’au tag (pas au-delà), puis mêmes actions que `make update` |
| Unité, règle polkit, `install.sh` ou `paths.sh` modifiés | **refusé** : « mise à jour manuelle requise » (relire, `make update`, puis `sudo make install-units`) ; `run.sh` et le reste sont appliqués normalement |
| Tag hors de `main`, CI en échec, historique local divergent | **refusé** |
| CI en cours ou pas encore lancée, agrégation ou recalcul en cours, créneaux 05:15–06:30 et 11:45–12:15 | **en attente**, nouvel essai au cycle suivant |

Un courriel à `root` (voir « Alertes d’échec ») annonce chaque déploiement réussi ou en échec, avec la sortie de `update.sh`, chaque refus, et une attente de plus de 2 h ; une seule fois par tag et par résultat. Un tag refusé ou en échec n’est pas retenté : corriger, puis pousser un nouveau tag (ou `make update`). Résultat du dernier passage dans `/var/lib/tcl/auto-update.json` ; journal : `journalctl -u tcl-auto-update`. Vérification immédiate, sans attendre le timer : `systemctl start tcl-auto-update.service`. Les tags `v*` ne peuvent être ni déplacés ni supprimés (règles du dépôt GitHub, plan de déploiement, principe 6).

```bash
journalctl -u tcl-collect.service -f           # logs de la collecte
journalctl -u tcl-collect-vehicles.service -f  # logs des positions des véhicules
journalctl -u tcl-aggregate.service            # logs de l'agrégation quotidienne
systemctl start tcl-aggregate.service          # lancer l'agrégation maintenant (sans sudo)
systemctl list-timers 'tcl-*'                  # prochaines exécutions
sudo make install-units                        # après une modification des unités
sudo bash deployment/uninstall.sh              # désinstaller (données, identifiants et utilisateur tcl conservés)
```

## Configuration

Fichier `.env` à la racine (modèle : `.env.example`, ignoré par Git — ne jamais commiter d’identifiants).

Les scripts (`make pipeline`, `make collect`, `make gtfs-refresh`…) lisent dans l’ordre : l’environnement du processus, le `.env` du projet, puis `/etc/tcl-collect/credentials` (fichier des services, `root:tcl` en `640` : lisible par le groupe `tcl`) ; une valeur déjà trouvée n’est jamais écrasée. Sur le serveur, le compte d’exploitation, membre du groupe `tcl`, utilise ainsi les identifiants des services sans les recopier dans le `.env` :

| Variable | Usage |
|---|---|
| `GRANDLYON_API_USERNAME`, `GRANDLYON_API_PASSWORD` | API Grand Lyon (passages, alertes, GTFS). En production : `/etc/tcl-collect/credentials` |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | PostgreSQL (Compose et importeur) ; valeurs de développement, pas des secrets de production |
| `DB_PORT` | Port PostgreSQL vu depuis l’hôte (défaut 5432) |
| `DB_HOST` | Utilisé par le frontend dans Compose (`db`) ; ignoré par l’importeur sur l’hôte |
| `FRONTEND_MODE` | `development` (défaut : `next dev`, rechargement à chaud) ou `production` (`next build` puis `next start`, `frontend/start.sh`). **`production` sur un serveur public** : le mode développement sert un JavaScript non optimisé, compile les pages à la demande, affiche les erreurs détaillées et l’indicateur « N » de Next.js. Pris en compte à la recréation du conteneur (`make update`, `make up`) |
| `FRONTEND_BIND` | Adresse où le frontend publie le port 3000 : `127.0.0.1` (défaut, la machine seule, derrière le proxy HTTPS) ou `0.0.0.0` pour l’ouvrir au réseau local en développement. Docker contourne le pare-feu de l’hôte (ufw) : jamais `0.0.0.0` sur un serveur exposé. Prise en compte à la recréation du conteneur |
| `FRONTEND_DB_USER`, `FRONTEND_DB_PASSWORD` | Rôle PostgreSQL en lecture seule du frontend, créé par `make db-migrate` (doit différer de `POSTGRES_USER`, nom en `[a-z0-9_]`). Vides : le frontend utilise le compte propriétaire. **À remplir sur un serveur public** |
| `NEXT_ALLOWED_DEV_ORIGINS` | Adresses autres que `localhost` par lesquelles on ouvre le frontend (ex. `192.168.1.10`), séparées par des virgules. Sans elle, Next 16 en mode développement refuse le rechargement à chaud (« Firefox ne peut établir de connexion avec le serveur à l’adresse ws://…/_next/hmr ») ; le site reste utilisable. Prise en compte au redémarrage du frontend |
| `TCL_DATA_DIR` | Dossier unique des données collectées : captures, marqueurs, alertes, archives, `gtfs/`, état du rattrapage. Écrit par `install.sh` ; vide : dossiers `data/` du projet |
| `TCL_VEHICLES_DIR` | Positions des véhicules (collecte d’essai), hors de `TCL_DATA_DIR` ; vide : dossier voisin `<TCL_DATA_DIR>-vehicles` |
| `SITE_URL` | Adresse publique du site, avec `https://` (ex. `https://tcl.example.org`) : URL canonique des pages, lien du sitemap dans `robots.txt`, entrées de `sitemap.xml` (une par ligne). Vide : ni canonique ni sitemap. Lue par le frontend à chaque requête ; prise en compte à la recréation du conteneur (`docker compose up -d frontend`) |
| `COLLECTION_PAUSE_UNTIL` | Dernière date (AAAA-MM-JJ) de l’ancienne pause 01:00–04:30 ; lue par tous les lancements |

## Tests et vérifications

```bash
make test                   # python3 -m unittest discover -v
make frontend-test          # tests du frontend (node --test, règles du bloc « Statut »)
make frontend-check         # lint, typecheck, tests et build du frontend
make diagnose DIAGNOSE_ARGS="--date-from 2026-12-02 --lines T1,C3,TB11 --csv data/diagnostic.csv"
```

**Intégration continue** (`.github/workflows/ci.yml`, depuis le 09/12/2026) : à chaque push (toutes les branches), à chaque tag `v*` et sur les pull requests, GitHub lance les tests Python (Python 3.10, version minimale, et 3.14, la plus récente testée, comme `make test`) et la vérification du frontend (`npm run lint`, `typecheck` et `build` avec Node 26, comme `make frontend-check` mais sans Docker Compose). Machines hébergées par GitHub, aucun secret, aucun accès au serveur ; la mise à jour automatique du serveur ne déploiera qu’un tag dont ce workflow a réussi (`doc/plan-deploiement.md`, étape 3). Résultat dans l’onglet *Actions* du dépôt ou à côté de chaque commit.

`make diagnose` (`scripts/diagnose_journeys.py`) contrôle le flux et la mesure des retards sur des captures réelles :

1. **Types** : part des annonces `T` et `E` égales à l’horaire GTFS aux terminus (`T` doit rester à 100 %).
2. **Délai de retrait du flux** au terminus (disparition − dernière annonce), qui explique pourquoi la disparition n’est pas utilisée.
3. **Retards calculés comme dans l’agrégation** : part des courses avec un départ, une arrivée (dont au terminus même) et une durée, et répartition des retards. Référence au 01/12/2026 : départ 69 %, arrivée 67 % (médiane +1,9 min ; 64 % avant le repli à 20 min), durée 65 %.

Les dates sont celles des captures (UTC) ; sans `--date-from`, la veille (dernière journée de captures complète), donc `make diagnose` seul suffit pour le suivi courant. `--csv` écrit le détail par course.

`make shapes-archive` (`scripts/shapes_archive.py`, timer `tcl-shapes-archive.timer` chaque jour à 07h30) archive les **tracés des lignes du WFS Grand Lyon** pour la carte de la V4, la source n’ayant pas d’historique : cinq couches (bus, tram, métro-funiculaire, navette fluviale, Rhônexpress), en GeoJSON compressé en xz (`<couche>-<jour>-<empreinte>.geojson.xz`, environ 2,3 Mo par version). Une archive n’est écrite que si les tracés ont changé : l’empreinte ignore les champs mis à jour chaque nuit (`last_update`, `last_update_fme`). Une réponse vide ou tronquée (`numberMatched` différent du nombre de tracés reçus) est refusée ; une couche en échec n’empêche pas les autres (code de sortie 1). Premier passage le 08/12/2026 ; les versions antérieures sont perdues. Les données de bus-tracker.fr ne sont pas utilisées (décision du 08/12/2026). Tracés pour l’affichage seulement.

`make diagnose-shapes` (`scripts/diagnose_shapes.py`, `DIAGNOSE_SHAPES_ARGS="--lines T1 --details"`) mesure le **rapprochement des courses et des tracés WFS** (`scripts/shape_matching.py`, `doc/plan-v4.md`, étape 3), qui n’ont aucun lien dans les données : pour chaque suite d’arrêts distincte d’une ligne du GTFS, les tracés de la même ligne sont assemblés (parties reliées bout à bout), les arrêts projetés en avançant le long du tracé (boucles et sens départagés), le meilleur tracé retenu (distance médiane, pénalités pour la distance maximale, la longueur hors des terminus et les arrêts hors du tracé ; travaux `TVX` seulement à défaut). Seuils : distance médiane ≤ 40 m, maximale ≤ 150 m, au plus 10 % d’arrêts hors du tracé (à plus de 150 m, reliés par un segment droit). **Mesuré le 08/12/2026** (GTFS du 01/12, WFS du 08/12, 12 s pour tout le réseau) : **97 % des 170 312 courses** rapprochées (lignes régulières 97 %, scolaires JD 89 %), arrêts à 5 m du tracé retenu en médiane (P95 21 m) ; métros, trams, Rhônexpress, 115, 86, C13 à 100 %, funiculaires à 33–37 m (stations au centre d’un bâtiment, tracés de 4 sommets) ; 4 % de choix ambigus entre deux parcours de longueurs différentes ; 6 % sur un tracé de travaux. Restent sans tracé : TS et JD858 (absentes du WFS), la 106, deux variantes de la C1 par la Cité Internationale ; sur T4, les trois derniers arrêts vers IUT Feyssine sont hors du tracé WFS (prolongement absent du WFS, tracés de tram en « Semaine 09 - 2026 »).

`make compare-positions` (`scripts/compare_positions.py`, étape 4 de la V2) compare, course par course, la dernière estimation `E` aux passages déduits des positions des véhicules (`TCL_VEHICLES_DIR`), aux mêmes arrêts : **départ** (sortie d’un rayon de 250 m autour du premier arrêt, où les véhicules attendent souvent à l’écart du poteau ; la traversée ajoute environ 30 s), **arrêts 2 à N** (relevé le plus proche, à moins de 80 m ; `--max-rank`, 6 par défaut) et **terminus** (entrée dans un rayon de 150 m). Un passage GPS est daté au milieu de deux relevés (±30 s à 60 s d’intervalle, au plus 3 min). Pour chaque ligne et chaque étape : estimé − prévu, GPS − prévu, estimé − GPS (médiane, P10, P90). Jours du calendrier GTFS (`DataFrameRef` du flux des véhicules), la veille par défaut ; `--lines T1,115`, `--csv` pour le détail. Les identifiants de course des deux flux encodent `@` en `_x0040_` (décodé par `normalize_gtfs_trip_id`). Le GTFS garde pour cela les coordonnées des arrêts (`stop_lat`, `stop_lon`). La datation GPS est dans `scripts/aggregation/positions.py`, partagée avec la V2 : `measured_endpoints` y donne le départ et l’arrivée mesurés d’une course, écartés hors des garde-fous (départ entre −5 et +90 min, arrivée entre −20 et +120 min, départ avant l’arrivée).

```bash
make compare-positions COMPARE_ARGS="--date-from 2026-12-04 --lines T1,115"
```

Les tests couvrent la collecte (écriture atomique, marqueurs, archivage), la lecture et le dédoublonnage, le rapprochement GTFS, les retards au départ et à l’arrivée et les durées, les courses prévues, les versions du GTFS et leur période, les coupures et leur cause, le rattrapage, les alertes, l’import et les migrations. Leurs jeux de données reprennent le format réel des API.

Prérequis : Python 3.10+ (bibliothèque standard, plus `psycopg` pour l’import), et Podman Compose ou Docker Compose pour les commandes frontend et PostgreSQL. Node.js/npm ne sont requis ni sur l’hôte ni pour les tests frontend.

## Licence

Code sous licence MIT (voir [`LICENSE`](LICENSE)). Les données restent soumises aux conditions de data.grandlyon.com (voir [Sources de données](#sources-de-données)).
