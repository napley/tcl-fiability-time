# tcl-fiability-time

Tableau de bord de fiabilité des transports TCL (Transports en Commun Lyonnais).

Le projet collecte les données temps réel TCL toutes les 2 minutes et les transforme localement en statistiques horaires. Les données peuvent être exportées en JSON ou agrégées puis importées dans PostgreSQL date de service par date de service.

## État du projet

La V1 locale est implémentée : collecte et agrégation Python sur l’hôte, import PostgreSQL, base et frontend Next.js dans deux services Compose, routes API et grille horaire avec détails par course. L’arrivée au terminus final est inférée à partir de la disparition d’un passage entre captures, pas depuis la prévision de retard TCL; une longue coupure rend cette arrivée indisponible. `make pipeline` agrège et importe les journées de service directement; `make aggregate` et `make import` restent disponibles pour les exports JSON séparés.

Les tests unitaires couvrent la collecte, l’agrégation, le GTFS et l’import. La validation récente de l’agrégation a porté sur la ligne 115 et ne constitue pas encore une nouvelle exécution complète, toutes lignes confondues, suivie d’un import après les dernières corrections de remplacement de périmètre.

**À faire ensuite** : valider le traitement complet des instantanés disponibles et son import dans la base, automatiser éventuellement l’agrégation/import après la collecte, puis traiter séparément la mise en production et la V2 (détail par arrêt et cartographie). L’heure de disparition est une inférence à partir des captures, pas un événement de franchissement explicite ni une mesure GPS.

## Flux de données

```
API OpenData Grand Lyon → collecte → dédoublonnage → agrégation → export JSON → PostgreSQL → Frontend
         ↑                    ↑              ↑              ↑
      (GTFS statique)    (par course/arrêt) (par créneau)  (UPSERT)
```

Le format réel des trois sources (passages, alertes, GTFS) est décrit dans [`doc/api-donnees-grand-lyon.md`](doc/api-donnees-grand-lyon.md).

## Configuration

Créez un fichier `.env` à la racine du projet avec vos identifiants OpenData Grand Lyon :

```bash
cp .env.example .env
```

```ini
GRANDLYON_API_USERNAME=votre_identifiant
GRANDLYON_API_PASSWORD=votre_mot_de_passe
```

Le fichier `.env` est ignoré par Git — ne commitez jamais vos identifiants.

## Collecte des prochains passages

Le script `scripts/collect_tcl_passages.py` télécharge les données temps réel
TCL et Rhônexpress toutes les 2 minutes et enregistre chaque réponse JSON
horodatée en UTC dans `data/tcl-passages/`. Les instantanés sont ignorés par
Git. L’API exige une authentification HTTP Basic : configurez les variables
d’environnement `GRANDLYON_API_USERNAME` et `GRANDLYON_API_PASSWORD` avec les
identifiants fournis par data.grandlyon.com avant de lancer le script. Ne
stockez pas ces identifiants dans le dépôt.

Au premier cycle après le changement de jour UTC, le script regroupe les
instantanés JSON des journées terminées dans une archive `YYYY-MM-DD.tar.gz`.
Il vérifie l’archive avant de supprimer les fichiers JSON correspondants.
L’archivage se fait en arrière-plan pour ne pas retarder la collecte. En cas
d’échec, les fichiers source sont conservés et l’erreur est affichée.

```bash
python3 scripts/collect_tcl_passages.py
```

Arrêtez la collecte avec `Ctrl+C`. Le répertoire de sortie et l’intervalle
peuvent être personnalisés :

```bash
python3 scripts/collect_tcl_passages.py --output-dir ./archives --interval 120
```

## Déploiement sur Ubuntu Server

Le script d’installation met en place deux traitements systemd :

- `tcl-collect.service` — collecte **24 h/24** toutes les 2 minutes, redémarrée au boot et en cas d’échec (après 10 s). Le réseau ne s’arrête pas la nuit : il n’y a plus de pause 01:00–04:30.
- `tcl-aggregate.service` + `tcl-aggregate.timer` — chaque jour à **09h00** (heure du serveur, à régler sur Europe/Paris), agrège et importe dans PostgreSQL toutes les dates de service closes qui ne l’ont pas encore été (`--daily-import --catch-up`). Une date de service D (03:01 → 03:00 le lendemain) n’est close qu’après sa dernière arrivée GTFS plus 2 h 10 de marge, soit tôt le matin de D+1. Si le serveur était éteint, `Persistent=true` relance l’agrégation au démarrage et le rattrapage traite toutes les dates manquées depuis la dernière réussite (`data/daily_pipeline_state.json`).

```bash
make install                      # .venv avec psycopg, utilisé par les services s’il existe
sudo bash deployment/install.sh   # TCL_DATA_DIR=/chemin pour choisir le dossier des instantanés
```

Le script :

- reprend le dossier des instantanés du service déjà installé (sinon `data/tcl-passages`, ou `TCL_DATA_DIR`) ;
- retire les anciens timers `tcl-collect-start`/`tcl-collect-stop` ;
- crée `/etc/tcl-collect/credentials` (permissions `600`) à remplir avec `GRANDLYON_API_USERNAME` et `GRANDLYON_API_PASSWORD` ;
- ajoute `COLLECTION_PAUSE_UNTIL=<date du jour>` au `.env` du projet (s’il n’y est pas) : avant cette date, les trous de 01:00 à 04:30 correspondent à l’ancienne pause et ne sont pas des coupures; après, tout trou de nuit est signalé. Tous les lancements (systemd, `make pipeline`, `make detect-gaps`) lisent cette valeur.

La base PostgreSQL est lue avec les réglages du `.env` du projet (`DB_PORT`, `POSTGRES_*`), sur `localhost`.

La collecte et l’agrégation partagent un verrou (`.snapshots.lock` dans le dossier des instantanés) : l’archivage quotidien des JSON attend la fin d’une lecture en cours, et chaque instantané est écrit de façon atomique.

### Commandes utiles

```bash
journalctl -u tcl-collect.service -f         # Logs de la collecte
journalctl -u tcl-aggregate.service          # Logs de l’agrégation quotidienne
sudo systemctl start tcl-aggregate.service   # Lancer l’agrégation maintenant
systemctl list-timers tcl-aggregate.timer    # Prochaine agrégation
sudo systemctl status tcl-collect.service    # État de la collecte
```

### Désinstallation

```bash
sudo bash deployment/uninstall.sh
```

Les données collectées et `/etc/tcl-collect/credentials` sont conservés.

## Transformation des données

Le script `scripts/aggregate_tcl_passages.py` transforme les instantanés bruts en statistiques horaires et fiches détaillées par course, prêtes pour PostgreSQL.

### Étapes du traitement

1. **Chargement** — Recherche récursive des fichiers JSON d’instantanés horodatés et lecture directe des membres `.tar.gz`, sans extraction intermédiaire. Les exports agrégés ne sont pas lus comme des sources.
2. **Dédoublonnage** — Le mode export utilise une base SQLite temporaire; `make pipeline` ouvre chaque source une seule fois et crée un SQLite temporaire par date de service, qu'il supprime après l'import de cette journée.
3. **Parsing** — `delaipassage` est un temps d’attente (`N min`, `Proche`, ou heure `23h34` au-delà d’une heure), pas un retard : il sert seulement à reconnaître un passage exploitable. Le retard au départ est `heurepassage` estimée au premier arrêt moins l’horaire GTFS; les passages de `type` `T` (horaire théorique, hypothèse) sont écartés. Voir [`doc/api-donnees-grand-lyon.md`](doc/api-donnees-grand-lyon.md).
4. **Rapprochement GTFS** — Les courses sont rattachées à leur départ planifié au terminus; les passages après minuit sont affectés au bon jour de service. Sans GTFS, une première observation par course sert de repli, sauf avec `--require-gtfs`.
5. **Statistiques de ligne complète** — Calcul de l’écart médian entre durée effective estimée et durée GTFS prévue par date, ligne, destination/sens et heure de départ; les indicateurs de retard aux arrêts ne sont pas présentés en V1.
6. **Départs planifiés** — Le calendrier `calendar.txt`/`calendar_dates.txt` du GTFS ajoute les départs prévus même sans observation temps réel. Un créneau uniquement planifié a `trip_count=0`, `observation_count=0`, un statut gris et est signalé « prévu » dans la grille; le détail du créneau conserve une fiche pour chaque départ planifié et l’enrichit quand une observation de la course existe.
7. **Fiches de courses** — La durée complète estimée combine le retard au départ (dernière `heurepassage` estimée au premier arrêt moins le départ GTFS) avec l’heure d’arrivée inférée au terminus final. Quand un passage précédemment présent disparaît après son horaire GTFS, l’absence doit être confirmée par la capture rapprochée suivante; l’heure retenue est le milieu entre la dernière capture où il était présent et la première où il est absent. Avec la collecte nominale toutes les deux minutes, cela borne l’incertitude d’échantillonnage à environ une minute de part et d’autre, si les captures sont régulières. Les prévisions de retard à l’arrivée ne servent pas à calculer l’arrivée. Le retard de départ doit avoir un horodatage de capture, un `last_update_fme` vieux de 10 minutes au maximum et ne pas venir d’un passage théorique (`type` `T`). Une coupure, une capture manquante ou une valeur invalide laisse l’arrivée ou la durée non estimée; la disparition reste une inférence depuis le flux, pas une preuve de franchissement.
8. **Alertes et export** — Les alertes sont facultatives et nécessitent les identifiants Grand Lyon. Le JSON est écrit atomiquement avec métadonnées sur les dates/lignes couvertes et la couverture des durées.

### Classement par heure de départ (GTFS)

Le script utilise le GTFS statique TCL pour classer chaque course à son **heure de départ théorique au terminus** plutôt qu'à l'heure d'un arrêt intermédiaire. Cela évite l'effet "boule de neige" où un bus parti à 7h50 avec 20 min de retard serait compté sur le créneau 8h–9h au lieu de 7h–8h.

Le flux TCL fournit des prochains passages, pas un événement explicite de franchissement. Quand un passage au terminus final disparaît après l’horaire GTFS, l’absence doit être confirmée par la capture rapprochée suivante. L’heure d’arrivée inférée est le milieu entre la dernière capture où le passage était présent et la première où il est absent; à la cadence nominale de deux minutes, cela réduit le décalage d’échantillonnage à environ une minute, à condition que les captures restent régulières. Le retard d’arrivée est calculé par rapport à l’heure GTFS; le retard prévisionnel indiqué par TCL à l’arrivée est ignoré. La durée complète estimée combine ce retard d’arrivée inféré avec le retard numérique frais observé au départ. La disparition du flux ne prouve pas à elle seule un franchissement réel; les coupures longues rendent l’arrivée et la durée indisponibles.

Sans GTFS, le script utilise l’heure de la première observation comme approximation unique par course; les heures et durées GTFS restent préférables. Utilisez `--require-gtfs` pour interrompre le traitement plutôt que produire un agrégat approximatif.

### Versions du GTFS

TCL publie de temps en temps un nouveau GTFS. Pour que les anciennes dates de service restent recalculables avec les horaires alors en vigueur, `scripts/gtfs_versions.py` conserve chaque version distincte (empreinte SHA-256) dans `data/gtfs/versions/`, avec un fichier `.json` indiquant sa date de première observation (`first_seen`) et la période couverte par son calendrier (`valid_from`/`valid_to`). `data/gtfs/GTFS_TCL.ZIP` reste une copie de la dernière version.

- Avec des identifiants Grand Lyon, chaque exécution de l’agrégation retélécharge le GTFS publié et l’archive s’il a changé; un échec de téléchargement conserve la version locale. `make gtfs-refresh` fait la même chose à la demande, `make gtfs-list` liste les versions.
- Un `GTFS_TCL.ZIP` antérieur au versionnement est archivé automatiquement à la première lecture, avec la date de modification du fichier comme `first_seen`.
- En mode journalier, chaque date de service est traitée avec la version **en vigueur ce jour-là** : parmi les versions dont le calendrier couvre la date, la plus récente déjà observée à cette date, ou à défaut la plus ancienne qui la couvre. Les dates consécutives servies par la même version sont traitées ensemble; avec une seule version, le pipeline s’exécute en une passe comme auparavant.
- Une date qu’aucune version ne couvre n’est pas traitée : un avertissement la signale et les archives restent en place.

Les statistiques déjà importées ne dépendent plus du GTFS : une nouvelle version ne modifie la base que si l’on relance le pipeline sur ces dates.

### Alertes trafic

Le script télécharge les alertes depuis l'API OpenData Grand Lyon et les utilise pour :

- **Annoter les créneaux** : chaque créneau horaire reçoit `has_alert` (bool) et `alert_label` (titre court) s'il chevauche une perturbation active.
- **Extraire les service_alerts** : liste légère des alertes pour la table `service_alerts` de la base de données.
- **Archiver les alertes** : conservation historique dans `data/alerts_archive/`.

Le frontend affiche un repère visuel ⚠️ sur les créneaux affectés, avec le motif de perturbation dans le tooltip.

### Commandes

```bash
# Toutes les lignes
python3 scripts/aggregate_tcl_passages.py

# Une ligne spécifique
python3 scripts/aggregate_tcl_passages.py --line T4

# Une journée (bornes inclusives, dates UTC des instantanés)
python3 scripts/aggregate_tcl_passages.py \
  --date-from 2026-11-20 --date-to 2026-11-20

# Un intervalle de plusieurs jours
python3 scripts/aggregate_tcl_passages.py \
  --date-from 2026-11-01 --date-to 2026-11-30

# Dossiers d'entrée et de sortie personnalisés
python3 scripts/aggregate_tcl_passages.py \
  --input-dir data/tcl-passages \
  --output-dir data/aggregates

# Archives `.tar.gz` traitées directement, avec GTFS obligatoire et nom d'export personnalisé
python3 scripts/aggregate_tcl_passages.py \
  --input-dir data/tcl-passages \
  --output-dir data/aggregates \
  --gtfs-dir data/gtfs --require-gtfs \
  --output data/aggregates/aggregated_tcl_passages_complete.json

# Pipeline recommandé pour les gros volumes : agrégation et import PostgreSQL jour par jour
make pipeline AGGREGATE_ARGS="--input-dir data/tcl-passages --output-dir data/aggregates"

# Retraiter uniquement la date de service du 28/11/2026
make pipeline AGGREGATE_ARGS="--input-dir data/tcl-passages --service-date 2026-11-28"

# Retraiter une plage inclusive de dates de service
make pipeline AGGREGATE_ARGS="--input-dir data/tcl-passages --service-date-from 2026-11-20 --service-date-to 2026-11-29"
```

`--input-dir` choisit le répertoire source (l’ancien `--data-dir` reste accepté). `--output-dir` choisit où écrire `aggregated_tcl_passages.json`; `--output` permet de préciser un chemin complet et un nom de fichier. Par défaut, les deux dossiers sont `data/`. `--date-from` et `--date-to` sélectionnent les dates UTC inclusives des noms d’instantanés; l’une des bornes peut être omise. Le filtre s’applique aussi aux membres des archives `.tar.gz`. Après un export complet réussi, les archives traitées sont déplacées dans `<input-dir>/processed_archives/`; elles ne sont donc pas retraitées au prochain lancement. Si l’agrégation échoue ou si un filtre de dates/ligne est utilisé, les archives restent en place afin de ne pas perdre de données non sélectionnées. Les fichiers JSON bruts ne sont pas déplacés. Un export avec intervalle de dates est marqué incomplet dans les métadonnées; l’importeur ne remplacera donc pas automatiquement les périmètres date/ligne existants.

Pour les gros volumes, `make pipeline` utilise le mode journalier : une date de service couvre **03:01 à 03:00 le lendemain, heure `Europe/Paris`**. Ainsi, les départs nocturnes de 00:00 à 03:00 (dont ceux de la TB11 à 01:00) sont rattachés à la veille; à 03:01 commence la nouvelle date de service. Le calendrier actif reste vérifié sur la date civile GTFS réelle du départ, y compris pour ces courses de nuit. Les instantanés JSON et les archives sont parcourus chronologiquement une seule fois, puis les données sont dédoublonnées dans un SQLite temporaire par date. Une journée est fermée après le dernier horaire d’arrivée GTFS, augmenté par défaut de 2 h de marge et des 10 min de fraîcheur des observations; `--service-date-close-buffer-hours` permet d’augmenter cette marge si les sources contiennent des prévisions plus tardives. Chaque jour est importé dans sa propre transaction, puis son SQLite est supprimé. Si un instantané tardif réintroduit une date déjà importée, le traitement s’arrête sans déplacer les archives; augmentez la marge et relancez. Les dates déjà importées sont sûres à retraiter. Pour limiter le pipeline à une date, passez `--service-date YYYY-MM-DD`; pour une plage inclusive, utilisez `--service-date-from YYYY-MM-DD` et `--service-date-to YYYY-MM-DD` (une borne peut être omise). Quand une date est explicitement sélectionnée sans filtre `--line`, toute la journée en base est remplacée dans sa transaction, y compris les anciennes lignes absentes des nouvelles sources; avec `--line`, seule la ligne choisie est remplacée. Les archives restent en place. Le flux source est néanmoins lu chronologiquement afin de conserver les courses de nuit et détecter les observations tardives. Le mode journalier refuse `--date-from`/`--date-to`, qui filtrent les dates de capture et pourraient tronquer une journée de service. Il ne génère pas d’export JSON global; utilisez `make aggregate` puis `make import` pour ce flux séparé. `AGGREGATE_ARGS` configure `make pipeline`; `IMPORT_ARGS` ne concerne que la cible `make import`.

Le pipeline affiche une progression toutes les 100 captures (la première est affichée), puis un résumé par date de service et ligne : nombre de courses estimées/observées et médiane de l’écart calculée sur les courses estimées. Il détaille par défaut les créneaux incomplets, les départs GTFS sans observation et les écarts extrêmes (bleu/rouge), au plus 10 créneaux par ligne; utilisez `make pipeline AGGREGATE_ARGS="--verbose"` pour afficher chaque capture et tous les créneaux horaires.

Les coupures de collecte sont détectées entre captures consécutives lorsque l’intervalle dépasse 5 minutes (seuil réglable avec `--snapshot-gap-threshold-minutes`). La pause quotidienne planifiée de **01:00 à 04:30, heure `Europe/Paris`**, est exclue jusqu’à la date `COLLECTION_PAUSE_UNTIL` (passage à la collecte 24 h/24), puis tout trou de nuit est signalé; une interruption qui commence avant ou finit après cette plage est découpée pour ne signaler que ses portions inattendues. `make pipeline` enregistre les résultats après la réussite des imports et retire aussi de `collection_gaps` les anciennes alertes qui ne sont plus valides après cette correction; l’API et la grille continuent de signaler les vraies interruptions. Pour auditer les sources existantes — y compris `processed_archives/` — utilisez `make detect-gaps DETECT_GAPS_ARGS="--date-from 2026-11-28 --date-to 2026-11-28"`; les dates de cette commande sont en heure `Europe/Paris`. Pour mettre à jour PostgreSQL, ajoutez `--register-in-database`, même si le scan ne trouve aucune coupure : cela nettoie également les anciennes alertes nocturnes. Ce scan lit les horodatages des noms de fichiers et des membres d’archives sans extraire leurs JSON. Le 28/11/2026, l’audit retrouve notamment la coupure inattendue de l’après-midi, d’environ 4 h 10 entre 15:12 et 19:21, heure française.

Chaque coupure porte une cause (colonne `cause`) : `collecte` quand aucune tentative n’a eu lieu (serveur ou collecteur arrêté), `api` quand le collecteur tournait mais que ses appels échouaient. La distinction repose sur les marqueurs `<horodatage>.error` que le collecteur écrit à chaque appel raté (erreur HTTP, réseau, délai, JSON invalide) et archive avec les JSON de la journée. La lecture d’une période est amorcée par la dernière capture antérieure, archives traitées comprises : une panne commencée avant la période lue est donc bien enregistrée; une coupure nouvellement détectée remplace en base les enregistrements qui la chevauchent. Une ligne sans passage alors que les captures existent n’est pas une coupure : ses créneaux apparaissent en gris « prévu », sans badge.

### Format JSON exporté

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

### Couleur du champ d’export `status_color`

Dans le JSON d’agrégation, `status_color` reste calculé sur la médiane de `duration_delta_sec` (`durée totale estimée − durée prévue`). Le frontend calcule séparément la couleur principale depuis le retard d’arrivée inféré à partir de la disparition au terminus final (`end_delay_sec`), et non depuis une prévision TCL.

La durée estimée utilise le retard de départ et l’heure de disparition du passage au terminus final; ce n’est pas une durée mesurée par GPS. Les champs de ponctualité des passages restent dans le JSON et la base pour compatibilité, mais ne sont pas exposés comme statistiques V1. Les statistiques détaillées par arrêt sont reportées à la V2.

| Couleur | Condition | Description |
|---|---|---|
| 🔵 Bleu | écart < −300 s | Trajet estimé plus court de plus de 5 min |
| 🟢 Vert | −300 s ≤ écart ≤ 300 s | Durée proche de l’horaire (±5 min) |
| 🟠 Orange | 300 s < écart ≤ 900 s | Trajet estimé allongé de plus de 5 à 15 min |
| 🔴 Rouge | écart > 900 s | Trajet estimé allongé de plus de 15 min |
| ⚪ Gris | aucune durée estimée | GTFS ou observation d’un terminus manquant |

### trip_count vs observation_count

- `trip_count` : nombre de courses observées; utilisé pour les statistiques de fiabilité.
- `scheduled_trip_count` : nombre de départs prévus selon le calendrier GTFS actif ce jour-là.
- `observation_count` : nombre de mesures de passage conservé comme donnée de diagnostic/compatibilité; ce n’est ni le nombre de courses ni une statistique de fiabilité affichée en V1.

La grille dimensionne les barres observées avec `trip_count`. Si aucune observation n’existe, elle affiche à la place le volume GTFS prévu, en gris et avec le libellé « prévu »; elle ne lui attribue pas une couleur de fiabilité.

## Base de données locale (Compose)

Pour tester le pipeline complet localement avant déploiement, le projet inclut PostgreSQL et Next.js dans un environnement Compose. Le `Makefile` utilise `podman compose` par défaut; pour Docker, préfixez une commande Make par `COMPOSE='docker compose'`.

### Prérequis

- Podman avec un fournisseur Compose, ou Docker Compose.

### Démarrage

```bash
cp .env.example .env
make up
```

Cela lance PostgreSQL 16 sur le port `5432` et Next.js sur `http://localhost:3000`. PostgreSQL conserve ses données dans un volume nommé. Le schéma SQL (`postgres/init.sql`) est appliqué automatiquement à la première initialisation, créant les tables :

- **`hourly_line_stats`** : statistiques horaires par ligne (clé primaire composite `service_date`, `line_id`, `direction_id`, `hour_slot`).
- **`service_alerts`** : alertes trafic actives avec période, cause, lignes affectées et sévérité.
- **`trip_journeys`** : une fiche par départ GTFS planifié dans les périmètres agrégés; `is_observed` distingue les courses avec données collectées de celles restées sans observation. L’arrivée inférée par disparition au terminus final et le retard observé au départ permettent, si disponibles, d’estimer la durée complète.
- **`collection_gaps`** : intervalles UTC entre captures consécutives quand la collecte est interrompue au-delà du seuil.

### Arrêt et nettoyage

```bash
make down                    # Arrêter les conteneurs (données conservées)
```

Cette commande conserve le volume PostgreSQL. N’utilisez pas `down -v` sauf si vous souhaitez explicitement supprimer les données persistées.

### Configuration

Les variables `POSTGRES_USER`, `POSTGRES_PASSWORD` et `POSTGRES_DB` du fichier `.env` configurent PostgreSQL et sont transmises au frontend. Dans Compose, Next.js utilise `DB_HOST=db`; les scripts exécutés sur l’hôte doivent utiliser `DB_HOST=localhost` et `DB_PORT=5432`.

```ini
POSTGRES_USER=tcluser
POSTGRES_PASSWORD=tclpass
POSTGRES_DB=tclfiability
```

Ces valeurs sont des paramètres locaux de développement, pas des secrets de production.

## Import dans la base de données

Installez les dépendances dans `.venv` et sous `frontend/`, puis générez le JSON agrégé si nécessaire et importez-le depuis l’hôte :

```bash
make install
make aggregate
make import
```

Par défaut, l’importeur lit `data/aggregated_tcl_passages.json`. Pour importer un ancien agrégat ou un autre fichier, utilisez `python3 scripts/import_to_db.py --file chemin/vers/fichier.json`. Il valide le contrat JSON avant la transaction, puis met à jour les statistiques, alertes et courses. Pour un export marqué `is_complete_aggregation`, il remplace aussi les statistiques et courses de chaque couple date/ligne couvert afin de supprimer les anciennes fiches obsolètes; les autres périmètres et les alertes non présentes restent intacts. `--keep-existing-scope` désactive ce remplacement; `--replace-scope` le force pour un ancien agrégat.

`is_complete_aggregation` signifie que tous les instantanés trouvés sous le `--data-dir` fourni ont été traités sans filtre d’intervalle; le script ne peut pas savoir si des fichiers source manquent. Vérifiez le répertoire et les périmètres affichés avant l’import; utilisez `--replace-scope` si vous souhaitez remplacer explicitement les périmètres d’un agrégat filtré.

Pour calculer les durées des courses, l’agrégation doit avoir accès au GTFS TCL (`data/gtfs/GTFS_TCL.ZIP` ou identifiants Grand Lyon dans `.env`). Les fiches sans retard exploitable au départ ou sans disparition de passage au terminus final entre des captures suffisamment rapprochées restent explicitement sans durée estimée; la couverture est rapportée dans `source_window`. Les anciens JSON sans `trip_journeys` restent acceptés, mais n’alimentent pas les détails de course.

L’importeur lancé sur l’hôte se connecte par défaut à `localhost:5432`. Il lit les identifiants `POSTGRES_USER`, `POSTGRES_PASSWORD` et `POSTGRES_DB` depuis l’environnement ou le `.env`; il ignore `DB_HOST` du fichier `.env` pour éviter d’utiliser le nom Compose `db` depuis l’hôte. Un `DB_HOST` exporté explicitement dans le shell peut remplacer `localhost`.

## Frontend Next.js (V1)

Le frontend est une application Next.js avec TypeScript et App Router. Elle affiche la grille "pyramide horaire" V1 : chaque jour est une colonne avec 24 tranches horaires dont la couleur principale représente l’écart estimé à l’arrivée au terminus final; la largeur de chaque barre est proportionnelle au nombre de courses observées. Le popover liste chaque départ GTFS prévu, indique s’il a été observé et présente ses horaires; les observations disponibles complètent la fiche avec les durées estimées. Les indicateurs de retard aux arrêts ne sont pas affichés; leur analyse est reportée à la V2. Un créneau sans observation reste gris.

### Démarrage

```bash
make up
```

L’application est accessible sur `http://localhost:3000`. Le conteneur frontend attend que PostgreSQL soit sain avant de démarrer. Les sources de `frontend/` sont montées pour permettre le rechargement à chaud.

### Architecture

- **`/api/lines`** : route API qui retourne la liste des lignes TCL disponibles.
- **`/api/stats?line=T4&date=YYYY-MM-DD`** : route API qui retourne les statistiques horaires d’une ligne et d’une date, dont la médiane de l’écart d’arrivée au terminus final (`median_end_delay_sec`) et `arrival_status_color`, ainsi que l’écart de durée totale médian; elle inclut les coupures qui chevauchent les créneaux. Sans `date`, elle renvoie les 15 dates récentes.
- **`/api/trips?line=T4&date=YYYY-MM-DD&hour=8`** : détails des courses du créneau, chargés à la demande au survol.
- **`LineSelector`** : composant de sélection de ligne.
- **`HourlyGrid`** : grille CSS avec jours en colonnes et heures en lignes.
- **`HourlyBar`** : barre colorée proportionnelle à `trip_count`, ou au nombre de départs GTFS si aucune observation n’existe; son tooltip distingue explicitement le prévu du réel observé.
- Les heures touchées par une coupure sont exclues du résumé journalier et affichent un avertissement; leur couleur d’arrivée au terminus reste inchangée.
- **`AlertBadge`** : badge ⚠️ sur les créneaux avec perturbation active, affichant le motif dans le tooltip.

La durée estimée de la ligne complète est calculée comme `durée GTFS prévue + retard d’arrivée inféré − retard observé au départ`. L’arrivée est estimée au milieu entre la dernière capture où le passage au terminus final était présent et la première où il est absent, puis validée par une capture rapprochée supplémentaire sans ce passage. Avec la cadence nominale de deux minutes, l’incertitude d’échantillonnage est d’environ ±1 minute si les captures sont régulières. Le nom affiché est l’identifiant `coursetheorique` : la source ne fournit pas de numéro de véhicule. Ce calcul reste une inférence, pas une mesure GPS ni un événement explicite de franchissement.

### Couleurs de la grille

La couleur principale de chaque barre et du résumé journalier repose sur la médiane de l’écart inféré à l’arrivée au terminus final (`end_delay_sec`), déduite de la disparition du passage entre captures après l’horaire GTFS. Les courses individuelles peuvent aussi avoir leur couleur de durée totale estimée selon `duration_delta_sec` (`durée totale estimée − durée prévue`) dans le popover :

| Couleur | Hex | Condition |
|---|---|---|
| 🔵 Bleu | `#3b82f6` | arrivée estimée avec plus de 5 min d’avance (écart < −300 s) |
| 🟢 Vert | `#22c55e` | arrivée estimée dans ±5 min (−300 s à +300 s) |
| 🟠 Orange | `#f97316` | arrivée estimée avec plus de 5 à 15 min de retard (écart > 300 s et ≤ 900 s) |
| 🔴 Rouge | `#ef4444` | arrivée estimée avec plus de 15 min de retard (écart > 900 s) |
| ⚪ Gris | `#94a3b8` | écart d’arrivée au terminus non estimable |

Dans le popover, l’écart de durée totale suit les mêmes seuils, en colorant la durée estimée et son écart. Ces valeurs sont des estimations fondées sur la disparition confirmée du passage au terminus et sur le retard observé au départ, pas des mesures GPS; les métriques détaillées par arrêt sont reportées à la V2.

## Pipeline local

Le démarrage local de PostgreSQL et du frontend, ainsi que l’agrégation/import journalier des données, sont disponibles.

```bash
make up        # Démarrer PostgreSQL et Next.js
make pipeline  # Agréger et importer par date de service, sans export global
make down      # Arrêter les conteneurs sans supprimer les données
```

Le frontend est accessible sur `http://localhost:3000`. `make help` liste toutes les cibles disponibles : collecte, agrégation/import, tests Python, vérifications Next.js, configuration Compose, état et journaux. Les arguments sont transmissibles, par exemple `make pipeline AGGREGATE_ARGS="--input-dir data/tcl-passages --service-date-close-buffer-hours 3"`, `make aggregate AGGREGATE_ARGS="--line 115"` ou `make import IMPORT_ARGS="--file data/mon_agregat.json"`. Le pipeline journalier requiert le GTFS et PostgreSQL en fonctionnement; il laisse les archives en place si un import ou une validation échoue. Pour Docker au lieu du Podman par défaut, utilisez `make COMPOSE='docker compose' up`.
