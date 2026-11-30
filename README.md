# tcl-fiability-time

Tableau de bord de fiabilité des transports TCL (Transports en Commun Lyonnais).

Le projet collecte les données temps réel TCL toutes les 2 minutes, les transforme localement en statistiques horaires, puis exporte un JSON prêt pour la base de données PostgreSQL du frontend.

## État du projet

La V1 locale est implémentée : collecte et agrégation Python sur l’hôte, import PostgreSQL, base et frontend Next.js dans deux services Compose, routes API et grille horaire avec détails par course. Les scripts d’agrégation et d’import restent exécutés séparément sur l’hôte.

Les tests unitaires couvrent la collecte, l’agrégation, le GTFS et l’import. La validation récente de l’agrégation a porté sur la ligne 115 et ne constitue pas encore une nouvelle exécution complète, toutes lignes confondues, suivie d’un import après les dernières corrections de remplacement de périmètre.

**À faire ensuite** : valider le traitement complet des instantanés disponibles et son import dans la base, automatiser éventuellement l’agrégation/import après la collecte, puis traiter séparément la mise en production et la V2 (détail par arrêt et cartographie). La durée « effective » affichée reste une estimation calculée depuis les retards aux terminus, pas une mesure GPS.

## Flux de données

```
API OpenData Grand Lyon → collecte → dédoublonnage → agrégation → export JSON → PostgreSQL → Frontend
         ↑                    ↑              ↑              ↑
      (GTFS statique)    (par course/arrêt) (par créneau)  (UPSERT)
```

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

Pour collecter en continu de **04h30 à 01h00** avec redémarrage automatique
au boot et en cas de crash, utilisez le script d’installation :

```bash
sudo bash deployment/install.sh
```

Le script installe quatre unités systemd :

- `tcl-collect.service` — lance le script Python et le redémarre en cas de
  crash (après 10 s).
- `tcl-collect-start.timer` — démarre le service chaque jour à 04h30.
- `tcl-collect-stop.service` + `tcl-collect-stop.timer` — arrête le service
  chaque jour à 01h00.

Les identifiants API sont stockés dans `/etc/tcl-collect/credentials`
(permissions `600`, lisible uniquement par root). Après l’installation,
remplissez ce fichier :

```bash
sudo nano /etc/tcl-collect/credentials
```

```ini
GRANDLYON_API_USERNAME=votre_identifiant
GRANDLYON_API_PASSWORD=votre_mot_de_passe
```

Puis redémarrez le service :

```bash
sudo systemctl restart tcl-collect.service
```

### Commandes utiles

```bash
sudo systemctl status tcl-collect.service    # État du service
journalctl -u tcl-collect.service -f         # Logs en temps réel
systemctl list-timers                        # Prochains déclenchements
sudo systemctl start tcl-collect.service     # Démarrer manuellement
sudo systemctl stop tcl-collect.service      # Arrêter manuellement
```

### Désinstallation

```bash
sudo bash deployment/uninstall.sh
```

Les données collectées dans `data/tcl-passages/` sont conservées.

## Transformation des données

Le script `scripts/aggregate_tcl_passages.py` transforme les instantanés bruts en statistiques horaires et fiches détaillées par course, prêtes pour PostgreSQL.

### Étapes du traitement

1. **Chargement** — Recherche récursive des fichiers JSON d’instantanés horodatés et lecture directe des membres `.tar.gz`, sans extraction intermédiaire. Les exports agrégés ne sont pas lus comme des sources.
2. **Dédoublonnage** — Une base SQLite temporaire conserve le relevé le plus récent par passage (date, ligne, direction, course, arrêt et heure), sans charger tous les relevés en mémoire.
3. **Parsing** — Les délais en minutes sont numériques; `Proche` peut contribuer aux anciennes statistiques de ponctualité, mais ne sert jamais de retard nul pour estimer une durée complète. Les valeurs représentant une heure (`23h34`) ou invalides ne sont pas des retards.
4. **Rapprochement GTFS** — Les courses sont rattachées à leur départ planifié au terminus; les passages après minuit sont affectés au bon jour de service. Sans GTFS, une première observation par course sert de repli, sauf avec `--require-gtfs`.
5. **Statistiques de ligne complète** — Calcul de l’écart médian entre durée effective estimée et durée GTFS prévue par date, ligne, destination/sens et heure de départ; les indicateurs de retard aux arrêts ne sont pas présentés en V1.
6. **Départs planifiés** — Le calendrier `calendar.txt`/`calendar_dates.txt` du GTFS ajoute les départs prévus même sans observation temps réel. Ils ont `trip_count=0`, `observation_count=0`, un statut gris et sont signalés « prévu » dans la grille.
7. **Fiches de courses** — Une durée est estimée uniquement si le GTFS et deux retards numériques explicites aux terminus sont disponibles pour le même `coursetheorique`. Chaque observation doit avoir un horodatage de capture et un `last_update_fme` vieux de 10 minutes au maximum au moment de la capture; les captures UTC sont comparées en heure `Europe/Paris`. Une valeur manquante, `Proche`, une heure telle que `23h34`, ou une observation périmée/incomplète rend l’estimation indisponible.
8. **Alertes et export** — Les alertes sont facultatives et nécessitent les identifiants Grand Lyon. Le JSON est écrit atomiquement avec métadonnées sur les dates/lignes couvertes et la couverture des durées.

### Classement par heure de départ (GTFS)

Le script utilise le GTFS statique TCL pour classer chaque course à son **heure de départ théorique au terminus** plutôt qu'à l'heure d'un arrêt intermédiaire. Cela évite l'effet "boule de neige" où un bus parti à 7h50 avec 20 min de retard serait compté sur le créneau 8h–9h au lieu de 7h–8h.

La source TCL collectée fournit des prochains passages et des retards prévisionnels, pas des horodatages de franchissement réel. La durée dite « effective » reste donc une estimation (`durée GTFS prévue + retard prévu à l’arrivée − retard prévu au départ`), jamais une mesure GPS. Les observations des terminus sont rapprochées par date de service, ligne, sens et identifiant de course GTFS; si les données nécessaires ou leur fraîcheur ne peuvent pas être établies, aucune durée n’est calculée.

Sans GTFS, le script utilise l’heure de la première observation comme approximation unique par course; les heures et durées GTFS restent préférables. Utilisez `--require-gtfs` pour interrompre le traitement plutôt que produire un agrégat approximatif.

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
```

`--input-dir` choisit le répertoire source (l’ancien `--data-dir` reste accepté). `--output-dir` choisit où écrire `aggregated_tcl_passages.json`; `--output` permet de préciser un chemin complet et un nom de fichier. Par défaut, les deux dossiers sont `data/`. `--date-from` et `--date-to` sélectionnent les dates UTC inclusives des noms d’instantanés; l’une des bornes peut être omise. Le filtre s’applique aussi aux membres des archives `.tar.gz`. Après un export complet réussi, les archives traitées sont déplacées dans `<input-dir>/processed_archives/`; elles ne sont donc pas retraitées au prochain lancement. Si l’agrégation échoue ou si un filtre de dates/ligne est utilisé, les archives restent en place afin de ne pas perdre de données non sélectionnées. Les fichiers JSON bruts ne sont pas déplacés. Un export avec intervalle de dates est marqué incomplet dans les métadonnées; l’importeur ne remplacera donc pas automatiquement les périmètres date/ligne existants.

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
      "end_delay_sec": 205
    }
  ]
}
```

La clé unique `(service_date, line_id, direction_id, hour_slot)` permet un `ON CONFLICT ... DO UPDATE` propre en PostgreSQL.

### Couleurs de statut

La couleur est calculée sur la médiane de `duration_delta_sec` des courses estimées, soit `durée effective estimée − durée prévue` :

| Couleur | Condition | Description |
|---|---|---|
| 🔵 Bleu | écart < −300 s | Trajet estimé plus court de plus de 5 min |
| 🟢 Vert | −300 s ≤ écart ≤ 300 s | Durée proche de l’horaire (±5 min) |
| 🟠 Orange | 300 s < écart ≤ 900 s | Trajet estimé allongé de plus de 5 à 15 min |
| 🔴 Rouge | écart > 900 s | Trajet estimé allongé de plus de 15 min |
| ⚪ Gris | aucune durée estimée | GTFS ou observation d’un terminus manquant |

L’estimation utilise les retards aux terminus; ce n’est pas une durée mesurée par GPS. Les champs de ponctualité des passages restent dans le JSON et la base pour compatibilité, mais ne sont pas exposés comme statistiques V1. Les statistiques détaillées par arrêt sont reportées à la V2.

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
- **`trip_journeys`** : comparaison par course de la durée GTFS prévue et de la durée estimée à partir des retards aux terminus.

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

Pour calculer les durées des courses, l’agrégation doit avoir accès au GTFS TCL (`data/gtfs/GTFS_TCL.ZIP` ou identifiants Grand Lyon dans `.env`). Les fiches sans observation aux deux terminus restent explicitement sans durée estimée; la couverture est rapportée dans `source_window`. Les anciens JSON sans `trip_journeys` restent acceptés, mais n’alimentent pas les détails de course.

L’importeur lancé sur l’hôte se connecte par défaut à `localhost:5432`. Il lit les identifiants `POSTGRES_USER`, `POSTGRES_PASSWORD` et `POSTGRES_DB` depuis l’environnement ou le `.env`; il ignore `DB_HOST` du fichier `.env` pour éviter d’utiliser le nom Compose `db` depuis l’hôte. Un `DB_HOST` exporté explicitement dans le shell peut remplacer `localhost`.

## Frontend Next.js (V1)

Le frontend est une application Next.js avec TypeScript et App Router. Elle affiche la grille "pyramide horaire" V1 centrée sur la durée complète de la ligne : chaque jour est une colonne avec 24 tranches horaires colorées selon la médiane de l’écart entre durée effective estimée et durée prévue, et la largeur de chaque barre est proportionnelle au nombre de courses observées. Le tooltip détaille les durées prévues/estimées par course et la couverture des estimations. Les indicateurs de retard aux arrêts ne sont pas affichés; leur analyse est reportée à la V2. Un départ GTFS sans observation apparaît séparément en gris avec l’indication « prévu ».

### Démarrage

```bash
make up
```

L’application est accessible sur `http://localhost:3000`. Le conteneur frontend attend que PostgreSQL soit sain avant de démarrer. Les sources de `frontend/` sont montées pour permettre le rechargement à chaud.

### Architecture

- **`/api/lines`** : route API qui retourne la liste des lignes TCL disponibles.
- **`/api/stats?line=T4&date=YYYY-MM-DD`** : route API qui retourne les statistiques horaires d’une ligne et d’une date; sans `date`, elle renvoie les 15 dates récentes.
- **`/api/trips?line=T4&date=YYYY-MM-DD&hour=8`** : détails des courses du créneau, chargés à la demande au survol.
- **`LineSelector`** : composant de sélection de ligne.
- **`HourlyGrid`** : grille CSS avec jours en colonnes et heures en lignes.
- **`HourlyBar`** : barre colorée proportionnelle à `trip_count`, ou au nombre de départs GTFS si aucune observation n’existe; son tooltip distingue explicitement le prévu du réel observé.
- **`AlertBadge`** : badge ⚠️ sur les créneaux avec perturbation active, affichant le motif dans le tooltip.

La durée estimée de la ligne complète est calculée comme `durée GTFS prévue + retard estimé à l’arrivée − retard estimé au départ`. Le nom affiché est le numéro de véhicule si la source le fournit, sinon l’identifiant `coursetheorique`. Cette estimation n’est disponible que si le GTFS et les observations des deux terminus sont présents; elle ne représente pas une mesure GPS réelle du véhicule.

### Couleurs

La couleur de chaque barre et du résumé journalier repose sur la médiane de `duration_delta_sec` des courses estimées, calculée comme durée effective estimée moins durée prévue :

| Couleur | Hex | Condition |
|---|---|---|
| 🔵 Bleu | `#3b82f6` | écart < −300 s (trajet gagné de plus de 5 min) |
| 🟢 Vert | `#22c55e` | écart entre −300 et +300 s (±5 min) |
| 🟠 Orange | `#f97316` | écart > 300 s et ≤ 900 s (trajet allongé de 5 à 15 min) |
| 🔴 Rouge | `#ef4444` | écart > 900 s (trajet allongé de plus de 15 min) |
| ⚪ Gris | `#94a3b8` | aucune durée effective estimée |

La durée effective complète est estimée depuis les retards aux terminus; elle n’est pas mesurée directement. Les métriques de retard aux arrêts ne sont pas affichées dans la V1; les statistiques par arrêt seront traitées en V2.

## Pipeline local

Le démarrage local de PostgreSQL et du frontend, ainsi que l’import des données agrégées, sont disponibles.

```bash
make up        # Démarrer PostgreSQL et Next.js
make pipeline  # Agréger les données, puis les importer dans PostgreSQL
make down      # Arrêter les conteneurs sans supprimer les données
```

Le frontend est accessible sur `http://localhost:3000`. `make help` liste toutes les cibles disponibles : collecte, agrégation/import, tests Python, vérifications Next.js, configuration Compose, état et journaux. Les arguments des scripts sont transmissibles, par exemple `make aggregate AGGREGATE_ARGS="--line 115"` ou `make import IMPORT_ARGS="--file data/mon_agregat.json"`. Pour Docker au lieu du Podman par défaut, utilisez `make COMPOSE='docker compose' up`.
