# tcl-fiability-time

Tableau de bord de fiabilité du réseau TCL (Transports en Commun Lyonnais) et de Rhônexpress.

Le projet collecte toutes les 2 minutes les prochains passages temps réel publiés par data.grandlyon.com et toutes les 30 s les positions des véhicules, les rapproche des horaires théoriques (GTFS), calcule chaque jour des statistiques horaires par ligne, des fiches par course et les retards à chaque arrêt, les importe dans PostgreSQL et les affiche sur un site Next.js : état du réseau, points noirs de chaque ligne et grille heure par heure.

## Documentation

Ce README donne la vue d’ensemble ; le détail est dans `doc/`. Ensemble, ils forment la référence du fonctionnement.

| Fichier | Contenu |
|---|---|
| [`doc/calculs.md`](doc/calculs.md) | Règles de calcul : journée de service, rapprochement GTFS, retards au départ, à l’arrivée et à chaque arrêt, mesures GPS, couleurs, versions du GTFS, alertes, coupures de collecte |
| [`doc/schemas.md`](doc/schemas.md) | Schémas : vue générale du traitement, puis comment le retard d’une course est calculé et affiché |
| [`doc/site.md`](doc/site.md) | Comportement du site : état du réseau, comparaison de semaines, présentation et points noirs d’une ligne, grille, panneaux, vue d’une course, routes d’API, référencement |
| [`doc/exploitation.md`](doc/exploitation.md) | Collecte, agrégation et import, base de données, installation sur le serveur, mises à jour, sauvegardes |
| [`doc/api-donnees-grand-lyon.md`](doc/api-donnees-grand-lyon.md) | Format réel des sources (passages, alertes, GTFS, tracés WFS, SIRI Lite, NeTEx, bus-tracker.fr), extraits, hypothèses ouvertes |
| [`CHANGELOG.md`](CHANGELOG.md) | Changements visibles des lecteurs du site, datés (calculs, site, collecte, données) |
| [`ROADMAP.md`](ROADMAP.md) | Ce qui reste à faire, et ce qui a été écarté |
| [`doc/archives/`](doc/archives/) | Plans terminés (V2 positions, V3 détail par arrêt, V4 carte, déviations, statut) et ancienne feuille de route : historique des mesures et des décisions |
| [`AGENTS.md`](AGENTS.md) | Consignes pour les agents qui modifient le code |

## Sommaire

1. [Architecture](#architecture)
2. [Arborescence](#arborescence)
3. [Démarrage rapide](#démarrage-rapide)
4. [Sources de données](#sources-de-données)
5. [Fonctionnement en bref](#fonctionnement-en-bref)
6. [Configuration](#configuration)
7. [Tests et vérifications](#tests-et-vérifications)
8. [Licence](#licence)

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
        COLV["tcl-collect-vehicles.service<br/>positions 30 s"]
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
    NAV -->|"proxy HTTPS → 127.0.0.1:3000"| FE
```

| Élément | Où | Rôle |
|---|---|---|
| `db` | conteneur `postgres:16`, volume `tcl-fiability-postgres-data` | Statistiques, courses, alertes, coupures. Publiée sur `127.0.0.1:5432` seulement (importeur, `make db-shell`) ; schéma initial `postgres/init.sql`, migrations par l’importeur |
| `frontend` | conteneur Next.js (`FRONTEND_MODE` : développement, ou `next build` puis `next start`), dossier `frontend/` monté | Grille, panneaux et routes `/api/*` ; lit la base par le réseau interne de Compose (`DB_HOST=db`), avec un rôle en lecture seule si `FRONTEND_DB_USER` est défini ; port 3000 publié sur `127.0.0.1` seulement (`FRONTEND_BIND`), le site public passant par un proxy HTTPS |
| Collecte | hôte, `tcl-collect.service` | Passages et alertes vers `TCL_DATA_DIR`, archive quotidienne |
| Positions | hôte, `tcl-collect-vehicles.service` | Positions vers `TCL_VEHICLES_DIR`, hors de `TCL_DATA_DIR` |
| Agrégation | hôte, `tcl-aggregate.timer` (05:30, relance à 12:00) | Lit les captures et le GTFS, calcule et importe dans `db` (rattrapage des dates manquées), calcule les tronçons des nouveaux motifs de course pour la carte (`pattern_shapes.py`), puis réduit les versions du GTFS remplacées depuis plus de 30 jours (`gtfs_prune.py`) |
| Tracés (V4) | hôte, `tcl-shapes-archive.timer` (07:30) | Archive les tracés des lignes du WFS Grand Lyon dans `TCL_DATA_DIR/shapes/` quand ils changent |
| Sauvegarde | hôte, `tcl-db-backup.timer` (06:00) | `pg_dump` de `db` vers `TCL_DATA_DIR/backups/postgres/` (14 dernières conservées) |

## Arborescence

```
tcl-fiability-time/
├── README.md, ROADMAP.md, CHANGELOG.md, AGENTS.md
├── doc/
│   ├── calculs.md                    # Règles de calcul, GTFS, alertes, coupures
│   ├── schemas.md                    # Schémas : traitement, calcul et affichage d'un retard
│   ├── site.md                       # Comportement du site
│   ├── exploitation.md               # Collecte, import, base, serveur, mises à jour
│   ├── api-donnees-grand-lyon.md     # Format réel des sources (API, WFS, SIRI Lite, NeTEx, GTFS)
│   └── archives/                     # Plans terminés (V2, V3, V4, déviations, statut, audience)
├── .env.example                      # Modèle de configuration (.env ignoré par Git)
├── Makefile                          # Toutes les commandes (make help)
├── requirements.txt                  # psycopg (import PostgreSQL)
├── docker-compose.yml                # PostgreSQL et Next.js (restart: unless-stopped)
├── postgres/init.sql                 # Schéma initial (migrations : scripts/import_to_db.py)
├── scripts/
│   ├── collect_tcl_passages.py       # Collecte toutes les 2 min, marqueurs .error, archivage quotidien
│   ├── collect_vehicle_positions.py  # Positions des véhicules toutes les 30 s (hors TCL_DATA_DIR)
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
│   ├── shape_matching.py             # Rapprochement d'une course et d'un tracé WFS, tronçons entre arrêts (V4)
│   ├── pattern_shapes.py             # Tronçons des motifs de course en base, pour la carte (V4)
│   ├── diagnose_shapes.py            # Qualité de ce rapprochement (make diagnose-shapes)
│   ├── diagnose_detours.py           # Tronçons déviés vus par GPS (make diagnose-detours)
│   ├── audience_report.py            # Mesure d'audience en texte (make audience)
│   ├── alerts_loader.py              # Alertes trafic
│   ├── collection_gaps.py            # Détection et cause des coupures (CLI d'audit)
│   ├── diagnose_journeys.py          # Diagnostic du flux et des retards (make diagnose)
│   ├── compare_positions.py          # Estimations E face aux positions des véhicules (make compare-positions)
│   ├── env_files.py                  # Lecture de .env et /etc/tcl-collect/credentials
│   ├── snapshot_lock.py              # Verrou collecte ↔ agrégation
│   ├── progress.py                   # Progression par archive des commandes longues
│   └── import_to_db.py               # Import → PostgreSQL, migrations (ensure_schema)
├── frontend/                         # Next.js App Router (TypeScript), Node 26
│   ├── Dockerfile, next.config.mjs   # Image ; allowedDevOrigins, en-têtes de sécurité (CSP en production)
│   └── src/
│       ├── app/page.tsx, layout.tsx, globals.css, robots.ts, sitemap.ts, audience/
│       ├── app/api/                  # Routes API (doc/site.md, « Routes d’API »)
│       ├── components/               # Accueil (NetworkOverview, WeekComparison), ligne (LinePresentation,
│       │                             # SlowSegments), grille (HourlyGrid), panneaux (TripsPanel,
│       │                             # DayPanel), course (TripView, TripMap)
│       ├── lib/                      # Règles d'affichage et requêtes, avec leurs tests (*.test.ts)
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
- **Aucun identifiant de véhicule** dans ces trois sources : `vehicle_label` contient l’identifiant de course. Seul le flux SIRI Lite *Vehicle Monitoring*, collecté à part depuis le 04/12/2026 ([exploitation](doc/exploitation.md)), en fournit un ; il sert à mesurer départs, arrivées et passages aux arrêts ([calculs](doc/calculs.md)).
- **`type` = `T` est l’horaire théorique** : son heure annoncée est toujours égale à l’horaire GTFS (vérifié sur 618 000 relevés). Au terminus, 87 % des courses n’ont que des passages `T`.
- Le flux ne donne pas d’événement de passage : ses retards sont des **estimations** de TCL ; les mesures viennent des positions GPS des véhicules (voir [calculs](doc/calculs.md)).

## Fonctionnement en bref

- **Collecte** (hôte, systemd, 24 h/24) : passages et alertes toutes les 2 min, positions des véhicules toutes les 30 s, archivés chaque jour ([exploitation](doc/exploitation.md#collecte)).
- **Journée de service** : date civile du départ prévu, heure de Paris ; chaque journée est calculée avec la version du GTFS en vigueur ce jour-là ([calculs](doc/calculs.md)).
- **Retards** : départ et arrivée **mesurés** par la position GPS du véhicule quand il est suivi, sinon dernière **estimation** temps réel de TCL près du terminus, comparée à l’horaire GTFS du même arrêt ; retards à chaque arrêt pour la vue d’une course ([calculs](doc/calculs.md)).
- **Agrégation et import** chaque matin (05:30, relance à 12:00), avec rattrapage des journées manquées ; import PostgreSQL transactionnel par date de service ([exploitation](doc/exploitation.md#agrégation-et-import)).
- **Site** : à l’accueil, ponctualité du réseau sur 7 jours, par famille de lignes, classements et comparaison de deux semaines ; pour une ligne, présentation chiffrée, tronçons où elle perd du temps et arrêts où elle passe en avance, avec leurs cartes, puis grille « pyramide horaire » colorée par le retard médian à l’arrivée, panneaux d’un créneau et d’une journée, vue d’une course arrêt par arrêt et sur une carte ([site](doc/site.md)).
- **Coupures de collecte** détectées et classées par cause ; alertes trafic rattachées aux créneaux ([calculs](doc/calculs.md)).

**Limite connue** : aucune version du GTFS ne décrit novembre 2026 ; ces journées gardent l’ancien calcul et les calculs fiables commencent au 01/12/2026 ([calculs](doc/calculs.md#gtfs-et-versions)).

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
| `TCL_VEHICLES_DIR` | Positions des véhicules, hors de `TCL_DATA_DIR` ; vide : dossier voisin `<TCL_DATA_DIR>-vehicles` |
| `SITE_URL` | Adresse publique du site, avec `https://` (ex. `https://tcl.example.org`) : URL canonique des pages, lien du sitemap dans `robots.txt`, entrées de `sitemap.xml` (une par ligne). Vide : ni canonique ni sitemap. Lue par le frontend à chaque requête ; prise en compte à la recréation du conteneur (`docker compose up -d frontend`) |
| `AUDIENCE_PASSWORD` | Mot de passe de la page privée `/audience` (mesure d’audience, [doc/site.md](doc/site.md#mesure-daudience)) ; nom d’utilisateur libre. Long et aléatoire (ex. `openssl rand -base64 24`) : aucune limite d’essais. Vide : la page n’existe pas (404). Prise en compte à la recréation du conteneur (`docker compose up -d frontend`) |
| `COLLECTION_PAUSE_UNTIL` | Dernière date (AAAA-MM-JJ) de l’ancienne pause 01:00–04:30 ; lue par tous les lancements |

## Tests et vérifications

```bash
make test                   # tests Python (python3 -m unittest discover -v)
make frontend-test          # tests du frontend (node --test)
make frontend-check         # lint, typecheck, tests et build du frontend
make diagnose               # flux et retards de la veille (DIAGNOSE_ARGS="--date-from … --lines T1 --csv …")
```

Les tests couvrent la collecte (écriture atomique, marqueurs, archivage), la lecture et le dédoublonnage, le rapprochement GTFS, les retards et les durées, les mesures GPS, les courses prévues, les versions du GTFS, les coupures et leur cause, le rattrapage, les alertes, l’import et les migrations, ainsi que les unités de déploiement. Leurs jeux de données reprennent le format réel des API ; ils ne lisent ni `data/` ni le `.env` réel.

**Intégration continue** (`.github/workflows/ci.yml`) : à chaque push, à chaque tag `v*` et sur les pull requests, GitHub lance les tests Python (Python 3.10, version minimale, et 3.14, la plus récente testée) et la vérification du frontend (lint, types, tests et build avec Node 26). Machines hébergées par GitHub, aucun secret, aucun accès au serveur ; le serveur ne déploie qu’un tag dont ce workflow a réussi ([exploitation](doc/exploitation.md)).

**Outils de diagnostic** :

| Commande | Rôle |
|---|---|
| `make diagnose` (`scripts/diagnose_journeys.py`) | Sur les captures réelles (la veille par défaut, dates UTC) : part des annonces `T` et `E` égales à l’horaire GTFS aux terminus (`T` doit rester à 100 %), délai de retrait d’un passage du flux, couverture et répartition des retards calculés comme dans l’agrégation ; `--csv` pour le détail par course |
| `make compare-positions` (`scripts/compare_positions.py`) | Estimations `E` face aux passages déduits des positions GPS, aux mêmes arrêts (départ, arrêts 2 à N, terminus), par ligne : médiane, P10, P90 ; `COMPARE_ARGS="--date-from 2026-12-04 --lines T1,115"` |
| `make shapes-archive` (`scripts/shapes_archive.py`, timer quotidien 07:30) | Archive les tracés des lignes du WFS Grand Lyon (cinq couches, GeoJSON xz) quand ils changent, la source n’ayant pas d’historique ; réponse vide ou tronquée refusée ; pour la carte de la V4 |
| `make diagnose-shapes` (`scripts/diagnose_shapes.py`) | Qualité du rapprochement des courses et des tracés WFS (`scripts/shape_matching.py`) : distance médiane ≤ 40 m, maximale ≤ 150 m, au plus 10 % d’arrêts hors du tracé ; résultats dans [`doc/archives/plan-v4.md`](doc/archives/plan-v4.md) |
| `make shapes-backfill` (`scripts/pattern_shapes.py`) | Tronçons des motifs de course pour la carte (V4, [calculs](doc/calculs.md#tracé-dune-course-v4)) sur des journées passées : `SHAPES_BACKFILL_ARGS="--date-from 2026-12-01 --date-to 2026-12-20"` (sans argument : les 7 derniers jours) ; seuls les motifs absents sont calculés |

Prérequis : Python 3.10+ (bibliothèque standard, plus `psycopg` pour l’import), et Podman Compose ou Docker Compose pour les commandes frontend et PostgreSQL. Node.js/npm ne sont requis ni sur l’hôte ni pour les tests frontend.

## Licence

Code sous licence MIT (voir [`LICENSE`](LICENSE)). Les données restent soumises aux conditions de data.grandlyon.com (voir [Sources de données](#sources-de-données)).
