# AGENT.md — Contexte pour agents IA travaillant sur ce projet

## Vue d'ensemble

**tcl-fiability-time** collecte en continu les données temps réel des prochains passages TCL et Rhônexpress (transports publics lyonnais) via l'API ouverte de data.grandlyon.com. Le projet transforme ces données brutes en statistiques horaires pour analyser la **fiabilité** et les **retards** du réseau, puis les affiche dans un tableau de bord interactif (frontend Next.js).

**État actuel** : la V1 locale est implémentée. PostgreSQL et Next.js sont orchestrés sous Docker Compose; collecte, agrégation et import Python restent sur l’hôte. L’agrégation produit les statistiques horaires et les fiches de durée par course. Consultez la section « État d’avancement » de `ROADMAP.md` pour les validations effectuées et les suites restantes.

## Architecture

```
tcl-fiability-time/
├── README.md                          # Documentation utilisateur
├── AGENT.md                          # Ce fichier — contexte pour agents IA
├── ROADMAP.md                        # Roadmap détaillée V1/V2
├── .env.example                      # Modèle de variables d'environnement
├── .gitignore                        # Exclut data/, .env, node_modules/ et .next/
├── data/                             # Instantanés JSON bruts (ignorés par Git)
│   ├── **/20261121T*.json            # Instantanés horodatés, y compris extraits
│   ├── processed_archives/           # Archives .tar.gz déjà agrégées
│   ├── aggregated_tcl_passages.json  # Export agrégé prêt pour PostgreSQL
│   └── alerts_archive/               # Archives historiques des alertes
├── scripts/
│   ├── collect_tcl_passages.py       # Collecte brute toutes les 2 min
│   ├── aggregate_tcl_passages.py     # Agrégation (SQLite, GTFS, courses, alertes)
│   ├── gtfs_loader.py                # Chargement du GTFS statique TCL
│   ├── alerts_loader.py              # Chargement des alertes trafic
│   └── import_to_db.py               # Import JSON → PostgreSQL (UPSERT)
├── postgres/
│   └── init.sql                      # Schéma SQL initial
├── docker-compose.yml                # PostgreSQL et Next.js
├── frontend/                         # Application Next.js App Router
│   ├── Dockerfile
│   ├── package.json
│   ├── package-lock.json
│   └── src/
│       ├── app/                      # Page et routes API
│       └── components/               # Sélecteur, grille, barres et alertes
├── tests/
│   ├── test_collect_tcl_passages.py  # Tests unitaires de la collecte
│   ├── test_aggregate_tcl_passages.py # Tests de l'agrégation et du GTFS
│   ├── test_gtfs_loader.py           # Tests de chargement/mapping GTFS
│   └── test_import_to_db.py          # Tests de validation et d'import
└── deployment/
    ├── install.sh                    # Installation automatique du service systemd
    ├── uninstall.sh                  # Désinstallation propre
    ├── tcl-collect.service           # Unité systemd du service Python
    ├── tcl-collect-start.timer       # Timer de démarrage à 04h30
    ├── tcl-collect-stop.service      # Arrêt du service à 01h00
    └── tcl-collect-stop.timer        # Timer d'arrêt à 01h00
```

## Script principal — `scripts/collect_tcl_passages.py`

### Fonctionnement

1. **Collecte périodique** : récupère les données JSON depuis l'API Grand Lyon toutes les **120 secondes** (configurable via `--interval`).
2. **Enregistrement** : chaque instantané est sauvegardé dans `data/tcl-passages/` avec un nom horodaté en UTC : `20261120T173300.123456Z.json`.
3. **Archivage asynchrone** : au premier cycle après minuit UTC, les JSON du jour précédent sont regroupés dans `YYYY-MM-DD.tar.gz` (compression gzip niveau 6), vérifiés byte par byte, puis les fichiers source sont supprimés. L'archivage se fait dans un thread dédié pour ne pas bloquer la collecte.

### API

- **URL** : `https://data.grandlyon.com/fr/datapusher/ws/rdata/tcl_sytral.tclpassagearret/all.json?maxfeatures=100000&start=1&filename=...`
- **Authentification** : HTTP Basic, via les variables d'environnement `GRANDLYON_API_USERNAME` et `GRANDLYON_API_PASSWORD`.
- **Taille maximale** : 100 Mo par réponse (garde de sécurité).
- **Timeout** : 20 secondes par requête.

### Arguments de ligne de commande

| Argument | Défaut | Description |
|---|---|---|
| `--output-dir` | `data/tcl-passages` | Répertoire de sortie des instantanés JSON |
| `--interval` | `120` | Intervalle entre deux collectes en secondes |

### Gestion des erreurs

- **HTTP 401** : arrêt immédiat du script (credentials invalides).
- **Timeout / erreur réseau** : log en stderr, le script continue.
- **JSON invalide** : log en stderr, le script continue.
- **Réponse > 100 Mo** : log en stderr, le script continue.

### Conventions de nommage des fichiers

- **Instantanés JSON** : `YYYYMMDDTHHMMSS.ffffffZ.json` (horodatage UTC, microsecondes).
- **Archives** : `YYYY-MM-DD.tar.gz` (format ISO, un par jour).

## Déploiement systemd

### Service — `tcl-collect.service`

- **WorkingDirectory** : le répertoire du projet (adapté par `install.sh`).
- **ExecStart** : `python3 -u` avec `PYTHONUNBUFFERED=1` pour les logs en temps réel dans journalctl.
- **Restart** : `on-failure` après 10 secondes.
- **Credentials** : chargés depuis `/etc/tcl-collect/credentials` (fichier root-only, permissions 600).

### Timers

| Timer | Heure | Action |
|---|---|---|
| `tcl-collect-start.timer` | 04h30 | Démarre le service |
| `tcl-collect-stop.timer` | 01h00 | Arrête le service |

La plage de collecte couvre **04h30 → 01h00**, correspondant aux horaires de fonctionnement des transports TCL/Rhônexpress.

### Installation

```bash
sudo bash deployment/install.sh
```

Le script adapte automatiquement les chemins du projet via `sed`, crée le fichier de credentials sécurisé, active les timers et démarre le service si on est dans la plage horaire.

### Variables d'environnement requises

| Variable | Source | Description |
|---|---|---|
| `GRANDLYON_API_USERNAME` | `/etc/tcl-collect/credentials` | Identifiant API data.grandlyon.com |
| `GRANDLYON_API_PASSWORD` | `/etc/tcl-collect/credentials` | Mot de passe API data.grandlyon.com |

## Tests

Les suites `unittest` couvrent la collecte et son archivage, le scan récursif et le dédoublonnage des instantanés, l’affectation GTFS et les durées de course, ainsi que la validation et le remplacement transactionnel des périmètres à l’import.

```bash
python3 -m unittest discover -v
```

## Données collectées

Chaque instantané JSON contient ~7000-8000 passages (toutes lignes confondues) avec ces champs clés :

| Champ | Exemple | Description |
|-------|---------|-------------|
| `ligne` | `T4` | Identifiant de la ligne |
| `direction` | `Hôp. Feyzin Vénissieux` | Sens de la ligne |
| `delaipassage` | `22 min` | Délai affiché : minutes, `Proche`, ou heure (`23h34`) à ignorer comme retard |
| `type` | `E` | Type de transport (E=bus, T=tram/métro) |
| `coursetheorique` | `550_T4A-1326T_01301060` | Identifiant de la course (`trip_id`) |
| `idtarretdestination` | `39413` | ID numérique de l'arrêt (pas le nom) |
| `heurepassage` | `2026-11-21 22:55:07` | Heure **prévue** du passage |

**Important** : ce sont des **prochains passages** (prévisions), pas des passages passés. Le `delaipassage` est le retard estimé par le système TCL en temps réel.

Les données couvrent **89 lignes TCL** : métros (A, B, D), tramways (T1–T7), chronobus (C1–C27), bus classiques et nocturnes.

## État du projet et prochaines étapes

La V1 locale est livrée : schéma PostgreSQL, import transactionnel, routes API, sélecteur de ligne, grille horaire et détails des courses. `make pipeline` agrège et importe les journées de service une par une; le traitement planifié automatique reste à décider. La couleur de la grille dépend de l’écart à l’horaire de l’arrivée inférée par disparition au terminus final, et non d’une prévision TCL de retard à l’arrivée. Le projet évoluera ensuite vers une meilleure validation des données complètes, l’automatisation du pipeline, puis la V2 (détail inter-arrêt et carte).

Le GTFS statique, le retard observé au départ et la disparition du passage au terminus final sont nécessaires pour calculer une durée complète. L’identifiant du véhicule n’est pas garanti par la source; le frontend affiche `coursetheorique` en repli. L’heure de disparition est inférée à partir des captures, pas fournie comme événement explicite de franchissement.

## Pipeline d'agrégation

Le script `scripts/aggregate_tcl_passages.py` transforme les instantanés bruts en statistiques horaires et fiches de courses prêtes pour PostgreSQL.

### Étapes du traitement

1. **Chargement** — Recherche récursive des instantanés JSON horodatés et lecture directe des membres `.tar.gz`, sans extraction intermédiaire.
2. **Dédoublonnage** — Le mode export utilise un SQLite temporaire global; le mode `make pipeline` conserve un SQLite temporaire par date de service, libéré après l'import de cette journée.
3. **Parsing** — Les délais en minutes sont numériques; `Proche` peut contribuer aux anciennes statistiques de ponctualité, mais ne sert jamais de retard nul pour estimer une durée complète. Les heures (`23h34`) et les valeurs invalides ne deviennent pas des retards.
4. **Rapprochement GTFS** — Affectation des observations au départ planifié, y compris autour de minuit; sans GTFS, une première observation par course sert de repli, sauf avec `--require-gtfs`.
5. **Statistiques et horaires prévus** — Agrégation horaire des observations, complétée par les départs GTFS dont le service est actif selon `calendar.txt` et `calendar_dates.txt`; une case prévue sans observation reste grise et n’est pas comptée comme observée.
6. **Alertes facultatives** — Chargement avec les identifiants Grand Lyon, annotation des créneaux, extraction et archivage.
7. **Export** — Écriture atomique du JSON avec la couverture des sources et les temps de calcul.

### Classement par heure de départ (GTFS)

Le script utilise le GTFS statique TCL pour classer chaque course à son **heure de départ théorique au terminus** plutôt qu'à l'heure d'un arrêt intermédiaire. Cela évite l'effet "boule de neige" où un bus parti à 7h50 avec 20 min de retard serait compté sur le créneau 8h–9h au lieu de 7h–8h.

Sans GTFS, le script utilise l’heure de la première observation comme approximation unique par course. Préférer `--require-gtfs` pour interrompre le traitement plutôt que d’écrire un agrégat approximatif.

Les options `--input-dir` et `--output-dir` définissent respectivement les dossiers des sources et de l’export. L’ancien nom `--data-dir` reste accepté en alias; `--output` permet toujours de choisir un chemin de fichier exact.

Exemple pour traiter les archives d’un répertoire et écrire l’agrégat dans un autre :

```bash
python3 scripts/aggregate_tcl_passages.py \
  --input-dir data/tcl-passages \
  --output-dir data/aggregates \
  --gtfs-dir data/gtfs --require-gtfs
```

Par défaut, les deux dossiers sont `data/`; l’agrégat prend le nom `aggregated_tcl_passages.json` dans le dossier de sortie. Après un export complet réussi, les archives `.tar.gz` traitées sont déplacées dans `<input-dir>/processed_archives/`. Elles restent en place si l’agrégation échoue ou si `--line` limite le traitement à une ligne; les fichiers JSON bruts ne sont pas déplacés.

### Pipeline journalier vers PostgreSQL

`make pipeline` lance `scripts/aggregate_tcl_passages.py --daily-import`. Il exige le GTFS et PostgreSQL en fonctionnement, fusionne chronologiquement les JSON et les archives `.tar.gz` en une seule lecture des instantanés, puis dédoublonne et importe les lignes, courses et alertes dans une transaction par date de service. Une date de service couvre 03:01 à 03:00 le lendemain, en heure `Europe/Paris` : les départs de nuit, notamment ceux de TB11 à 01:00, sont rattachés à la veille, tandis que le calendrier actif est vérifié sur la vraie date civile GTFS du départ. La fermeture est calculée depuis le dernier horaire d’arrivée GTFS, plus 2 h de marge par défaut et 10 min pour la fraîcheur des observations.

La marge est réglable avec `--service-date-close-buffer-hours`; augmentez-la si une observation apparaît après la fermeture. Le pipeline arrête alors le traitement sans déplacer les archives, et il est sûr de relancer les journées déjà importées. Pour sélectionner une date précise, utilisez `--service-date YYYY-MM-DD`; pour une plage inclusive, utilisez `--service-date-from YYYY-MM-DD` et `--service-date-to YYYY-MM-DD` (une borne peut être omise). Seules ces dates sont importées, après un parcours chronologique unique des sources, et les archives restent en place. Quand une date est explicitement sélectionnée sans filtre `--line`, tous les anciens enregistrements de cette date sont supprimés puis reconstruits dans la transaction du jour, y compris les lignes absentes des sources; avec `--line`, seule cette ligne est remplacée. Les filtres `--date-from`/`--date-to` ne sont pas acceptés dans ce mode car ils filtrent les captures, pas les journées de service. `--line` reste utilisable mais empêche l’archivage des archives traitées. Le pipeline n’écrit pas de JSON global; utilisez `make aggregate` puis `make import` pour ce besoin. La fin de la source entraîne l'import des lots encore ouverts : vérifiez que le répertoire contient bien la couverture complète souhaitée avant de remplacer les périmètres.

Les logs du pipeline restent compacts : progression toutes les 100 captures, résumé par date de service et ligne avec le ratio de courses estimées/observées et la médiane des écarts de durée par course. Les créneaux incomplets, les départs planifiés sans observation et les écarts extrêmes (bleu/rouge) sont détaillés, jusqu’à 10 par ligne; `make pipeline AGGREGATE_ARGS="--verbose"` affiche toutes les captures et tous les créneaux horaires.

Le pipeline détecte les intervalles de capture inattendus strictement supérieurs à 5 minutes (option `--snapshot-gap-threshold-minutes`), en excluant la pause quotidienne planifiée de 01:00 à 04:30 en heure `Europe/Paris`. Une interruption qui chevauche cette plage est découpée et seules ses portions hors pause sont conservées. Les résultats sont enregistrés dans `collection_gaps` après les imports journaliers; l’enregistrement réconcilie aussi les anciennes lignes et retire les alertes historiques qui ne sont plus valides. L’API signale les créneaux qui chevauchent les interruptions retenues; la grille les exclut des résumés journaliers de durée et avertit dans l’en-tête et le popover, sans altérer leur couleur. `make detect-gaps DETECT_GAPS_ARGS="--date-from 2026-11-28 --date-to 2026-11-28"` audite les JSON et archives `.tar.gz`, y compris `processed_archives/`; les dates sont en heure `Europe/Paris`. Pour synchroniser PostgreSQL, ajoutez `--register-in-database`, même si aucune interruption n’est détectée, afin de nettoyer les anciennes alertes de pause planifiée. Le 28/11/2026, l’audit retrouve notamment un trou inattendu de 15:12 à 19:21, heure française (environ 4 h 10).

### GTFS statique — `scripts/gtfs_loader.py`

Le module télécharge le GTFS statique TCL depuis data.grandlyon.com (avec authentification HTTP Basic), parse `trips.txt`, `stop_times.txt`, `routes.txt`, `stops.txt`, `calendar.txt` et `calendar_dates.txt`, et mappe les courses vers leurs horaires prévus et services actifs par date.

- Fonction principale : `load_gtfs()` télécharge et parse le GTFS.
- Le module expose les horaires complets et des index par suffixe; l’agrégateur valide aussi la ligne avant d’accepter une correspondance non exacte afin d’éviter d’associer une course à une autre ligne.

L’agrégateur exporte aussi `trip_journeys` : une fiche est créée pour chaque départ GTFS des périmètres date/ligne agrégés, puis enrichie si la course a des observations. `is_observed` distingue les courses avec observation de celles uniquement planifiées. L’arrivée au terminus final est estimée au milieu entre la dernière capture où le passage était présent et la première où il est absent; cette absence doit être confirmée par la capture rapprochée suivante, après l’heure d’arrivée GTFS et sans dépasser le seuil de coupure. À la cadence nominale de deux minutes, l’incertitude d’échantillonnage est d’environ ±1 minute si les captures sont régulières. Le retard prévisionnel à l’arrivée n’est pas utilisé. La durée estimée (`durée prévue + retard d’arrivée inféré − retard numérique au départ`) exige aussi une observation de départ fraîche : horodatage de capture et `last_update_fme` vieux de 10 minutes au plus. Une coupure, une disparition avant l’heure prévue, `Proche`, une valeur manquante ou invalide laisse l’arrivée ou la durée non estimée. La source ne fournit pas de temps explicite de franchissement : cette méthode est une inférence depuis la disparition du passage, pas une mesure GPS. Le tooltip affiche le numéro du véhicule si le flux le fournit, sinon `coursetheorique`.

### Alertes trafic — `scripts/alerts_loader.py`

Le module télécharge les alertes depuis l'API OpenData Grand Lyon et les utilise pour :

- **Annoter les créneaux** : chaque créneau horaire reçoit `has_alert` (bool) et `alert_label` (titre court) s'il chevauche une perturbation active.
- **Extraire les service_alerts** : liste légère des alertes pour la table `service_alerts` de la base de données.
- **Archiver les alertes** : conservation historique dans `data/alerts_archive/`.

Fonctions principales :
- `load_alerts_from_env()` : chargement automatique depuis `.env`.
- `check_alert_overlap()` : détecte si une alerte chevauche un créneau horaire.
- `extract_service_alerts()` : extrait les alertes au format léger pour la BDD.
- `archive_alerts()` : archive les alertes brutes pour conservation historique.

### Format JSON exporté

Le résultat est exporté atomiquement dans `aggregated_tcl_passages.json` sous le dossier `--output-dir` (par défaut `data/`), ou au chemin fourni par `--output`, avec la structure :

```json
{
  "generated_at": "2026-11-22T18:30:00+00:00",
  "source_window": {
    "service_date_start": "2026-11-21",
    "service_date_end": "2026-11-21",
    "service_dates": ["2026-11-21"],
    "line_ids": ["T4"],
    "is_complete_aggregation": true,
    "replacement_scopes": [{"service_date": "2026-11-21", "line_id": "T4"}],
    "aggregation_elapsed_sec": 12.4,
    "snapshots_count": 13,
    "raw_passages_count": 86381,
    "valid_delays_count": 17900,
    "ignored_passages_count": 143,
    "trip_journey_count": 1,
    "estimated_trip_journey_count": 1
  },
  "service_alerts": [
    {
      "alert_id": "8",
      "starts_at": "2026-10-25 20:30:00",
      "ends_at": "2026-11-25 01:30:00",
      "cause": "travaux",
      "title": "Travaux T10",
      "affected_lines": ["T4"],
      "severity": "SIGNIFICANT_DELAYS"
    }
  ],
  "hourly_line_stats": [
    {
      "service_date": "2026-11-21",
      "line_id": "T4",
      "direction_id": "Hôp. Feyzin Vénissieux",
      "hour_slot": 8,
      "trip_count": 1,
      "scheduled_trip_count": 1,
      "observation_count": 4,
      "median_delay_sec": 145,
      "p90_delay_sec": 310,
      "on_time_ratio": 0.75,
      "median_duration_delta_sec": 145,
      "estimated_trip_count": 1,
      "status_color": "vert",
      "has_alert": true,
      "alert_label": "Travaux T10"
    }
  ],
  "trip_journeys": [
    {
      "service_date": "2026-11-21",
      "line_id": "T4",
      "direction_id": "Hôp. Feyzin Vénissieux",
      "hour_slot": 8,
      "trip_id": "550_T4A-1326T_01301060",
      "vehicle_label": "550_T4A-1326T_01301060",
      "departure_time_sec": 28800,
      "start_stop_id": "39413",
      "end_stop_id": "48197",
      "scheduled_duration_sec": 2400,
      "effective_duration_sec": 2545,
      "duration_delta_sec": 145,
      "start_delay_sec": 60,
      "end_delay_sec": 205,
      "is_observed": true
    }
  ]
}
```

La clé unique `(service_date, line_id, direction_id, hour_slot)` permet un `ON CONFLICT ... DO UPDATE` propre en PostgreSQL.

Les champs de ponctualité des passages `median_delay_sec`, `p90_delay_sec` et `on_time_ratio` restent dans l’agrégat pour compatibilité, mais ne sont pas exposés par l’API frontend ni utilisés comme statistiques V1. La V1 se concentre sur la durée complète prévue/estimée par course; les statistiques détaillées par arrêt sont réservées à la V2.

L’importeur lit `data/aggregated_tcl_passages.json` par défaut et remplace les anciennes statistiques et fiches de courses dans chaque périmètre date/ligne d’un export complet, dans la même transaction. Les autres dates/lignes et les alertes ne sont pas supprimées; `--keep-existing-scope` conserve aussi les anciennes lignes du périmètre, et `--replace-scope` force le remplacement pour un ancien export.

`is_complete_aggregation` signifie que tous les instantanés trouvés sous le `--data-dir` fourni ont été traités sans filtre d’intervalle (`--date-from`/`--date-to`); l’outil ne peut pas détecter les sources absentes. Vérifier les dates/lignes avant l’import et utiliser `--replace-scope` pour remplacer explicitement les périmètres d’un lot filtré.

### Couleurs du JSON et de l’interface

Dans l’export JSON, `status_color` reste calculé sur la médiane de `duration_delta_sec` (`durée totale estimée − durée prévue`). Dans l’interface, `/api/stats` calcule `arrival_status_color` à partir de la médiane de `end_delay_sec`, le retard inféré par disparition du passage au terminus final. Le popover colore séparément la durée totale estimée et `duration_delta_sec` pour chaque course. Un créneau qui ne contient que des départs GTFS planifiés reste gris, porte l’indication « prévu » et n’est pas présenté comme observé.

| Couleur | Condition | Description |
|---|---|---|
| 🔵 Bleu | écart < −300 s | Trajet estimé plus court de plus de 5 min |
| 🟢 Vert | −300 s ≤ écart ≤ 300 s | Durée proche de l’horaire (±5 min) |
| 🟠 Orange | 300 s < écart ≤ 900 s | Trajet estimé allongé de plus de 5 à 15 min |
| 🔴 Rouge | écart > 900 s | Trajet estimé allongé de plus de 15 min |
| ⚪ Gris | aucune durée estimée | GTFS ou observation d’un terminus manquant |

La couleur principale du frontend utilise les mêmes seuils, appliqués au retard d’arrivée inféré depuis la disparition au terminus : bleu si l’arrivée a lieu plus de 5 min avant l’horaire, vert dans ±5 min, orange jusqu’à +15 min, rouge au-delà et gris si la disparition n’est pas exploitable.

La durée complète est estimée depuis le retard observé au départ et l’heure de disparition du passage au terminus final; ce n’est pas une mesure GPS ni un franchissement explicitement fourni par la source. Les statistiques de retard aux arrêts ne sont pas exposées dans le tooltip V1; leur analyse est réservée à la V2.

## Variables d'environnement

Le fichier `.env` à la racine du projet contient les identifiants API et la configuration de la base de données :

```ini
# API OpenData Grand Lyon (GTFS + Alertes)
GRANDLYON_API_USERNAME=votre_identifiant
GRANDLYON_API_PASSWORD=votre_mot_de_passe

# Base de données PostgreSQL locale (import exécuté sur l'hôte)
DB_HOST=localhost
DB_PORT=5432
POSTGRES_DB=tclfiability
POSTGRES_USER=tcluser
POSTGRES_PASSWORD=tclpass
```

Le fichier `.env` est ignoré par Git — ne commitez jamais vos identifiants. Un modèle `.env.example` est fourni.

## Référence de la V1 locale

L’état livré et la suite de la V1 locale sont décrits dans `ROADMAP.md`. L’architecture actuelle comporte deux services Docker Compose : PostgreSQL (`db`) et Next.js (`frontend`); la collecte, l'agrégation et l'import Python restent sur l'hôte.

Les routes `/api/lines` et `/api/stats` utilisent `hourly_line_stats` et `service_alerts`; `/api/trips` sert les détails de `trip_journeys` au survol d’un créneau. La couleur principale de la V1 représente le retard d’arrivée inféré à partir de la disparition du passage au terminus final (`end_delay_sec`); le popover présente aussi la durée complète prévue et estimée par course et colore son écart (`duration_delta_sec`) séparément. Ces valeurs sont des inférences, pas des mesures GPS ou des événements de franchissement fournis par la source; les statistiques détaillées par arrêt sont réservées à la V2. Le compteur `scheduled_trip_count` distingue les départs GTFS planifiés des courses observées. Le frontend contacte PostgreSQL sur le réseau Compose via `DB_HOST=db`.

## Notes techniques

- **Python 3.9+** requis (types union `date | None`, f-strings).
- **Dépendances Python** : collecte et agrégation utilisent la bibliothèque standard; l'import PostgreSQL nécessite `psycopg`, déclaré dans `requirements.txt`.
- **Les chemins dans les fichiers systemd** contiennent `/chemin/vers/tcl-fiability-time` comme placeholder — `install.sh` les remplace par le chemin réel du serveur via `sed`.
- **Le timer de démarrage** ne doit pas contenir `Requires=tcl-collect.service` — cela causait la désactivation du timer quand le service était arrêté par le timer d'arrêt.
