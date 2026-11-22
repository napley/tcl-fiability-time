# tcl-fiability-time

Tableau de bord de fiabilité des transports TCL (Transports en Commun Lyonnais).

Le projet collecte les données temps réel TCL toutes les 2 minutes, les transforme localement en statistiques horaires, puis exporte un JSON prêt pour la base de données PostgreSQL du frontend.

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

Le script `scripts/demo_aggregation.py` transforme les instantanés bruts en statistiques horaires prêtes pour la base de données.

### Pipeline en 4 étapes

1. **Chargement** — Lecture de tous les fichiers JSON bruts dans `data/`.
2. **Dédoublonnage** — Regroupement par `(date, ligne, direction, course, arrêt, heure)` en gardant le dernier relevé. Un bus bloqué 10 minutes ne pèse pas 5× plus lourd dans les statistiques.
3. **Parsing des retards** — Extraction du champ `delaipassage` qui peut avoir trois formats :
   - `"22 min"` → retard de 22 min (1320 secondes)
   - `"Proche"` → véhicule au départ (0 seconde)
   - `"23h34"` → heure de passage, ignoré
4. **Agrégation** — Regroupement par `(date, ligne, direction, heure)` avec calcul de la médiane, du P90, du ratio à l'heure et du nombre de courses.

### Classement par heure de départ (GTFS)

Le script utilise le GTFS statique TCL pour classer chaque course à son **heure de départ théorique au terminus** plutôt qu'à l'heure d'un arrêt intermédiaire. Cela évite l'effet "boule de neige" où un bus parti à 7h50 avec 20 min de retard serait compté sur le créneau 8h–9h au lieu de 7h–8h.

Si le GTFS n'est pas disponible, le script fallback sur `heurepassage` (heure prévue du passage).

### Alertes trafic

Le script télécharge les alertes depuis l'API OpenData Grand Lyon et les utilise pour :

- **Annoter les créneaux** : chaque créneau horaire reçoit `has_alert` (bool) et `alert_label` (titre court) s'il chevauche une perturbation active.
- **Extraire les service_alerts** : liste légère des alertes pour la table `service_alerts` de la base de données.
- **Archiver les alertes** : conservation historique dans `data/alerts_archive/`.

Le frontend affiche un repère visuel ⚠️ sur les créneaux affectés, avec le motif de perturbation dans le tooltip.

### Commandes

```bash
# Toutes les lignes
python3 scripts/demo_aggregation.py

# Une ligne spécifique
python3 scripts/demo_aggregation.py --line T4

# Autre répertoire de données
python3 scripts/demo_aggregation.py --data-dir data/tcl-passages
```

Le résultat est exporté dans `data/aggregated_demo.json`.

### Format JSON exporté

```json
{
  "generated_at": "2026-11-22T18:30:00+00:00",
  "source_window": {
    "service_date": "2026-11-21",
    "snapshots_count": 13,
    "raw_passages_count": 86381,
    "valid_delays_count": 17900,
    "ignored_passages_count": 143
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
      "direction_id": "0",
      "hour_slot": 8,
      "trip_count": 12,
      "observation_count": 184,
      "median_delay_sec": 145,
      "p90_delay_sec": 310,
      "on_time_ratio": 0.75,
      "status_color": "orange",
      "has_alert": false,
      "alert_label": ""
    }
  ]
}
```

La clé unique `(service_date, line_id, direction_id, hour_slot)` permet un `ON CONFLICT ... DO UPDATE` propre en PostgreSQL.

### Couleurs de statut

| Couleur | Condition | Description |
|---|---|---|
| 🟢 Vert | médiane ≤ 120 s | Service à l'heure |
| 🟠 Orange | 120 s < médiane ≤ 300 s | Retards modérés |
| 🔴 Rouge | médiane > 300 s | Retards importants |

### trip_count vs observation_count

- `trip_count` : nombre de courses distinctes — détermine la largeur de la barre dans la vue "pyramide horaire".
- `observation_count` : nombre de mesures réelles — indique la fiabilité des statistiques (un créneau avec peu d'observations est moins fiable).

## Base de données locale (Docker)

Pour tester le pipeline complet localement avant déploiement, le projet inclut un environnement PostgreSQL via Docker Compose.

### Prérequis

- Docker et Docker Compose installés sur la machine locale.

### Démarrage

```bash
docker compose up -d
```

Cela lance un conteneur PostgreSQL 16 sur le port `5432` avec un volume persistant `postgres_data`. Le schéma SQL (`db/init.sql`) est appliqué automatiquement au premier démarrage, créant les tables :

- **`hourly_line_stats`** : statistiques horaires par ligne (clé primaire composite `service_date`, `line_id`, `direction_id`, `hour_slot`).
- **`service_alerts`** : alertes trafic actives avec période, cause, lignes affectées et sévérité.

### Arrêt et nettoyage

```bash
docker compose down          # Arrêter les conteneurs (données conservées)
docker compose down -v       # Arrêter et supprimer les volumes (réinitialise la BDD)
```

### Configuration

La connexion PostgreSQL se configure via `.env` :

```ini
DB_HOST=localhost
DB_PORT=5432
DB_NAME=tcl
DB_USER=tcl
DB_PASSWORD=tcl
```

Les valeurs par défaut sont déjà configurées dans `docker-compose.yml`.

## Import dans la base de données

Le script `scripts/import_to_db.py` lit le fichier JSON agrégé et l'importe dans PostgreSQL via un UPSERT (`ON CONFLICT ... DO UPDATE`).

```bash
# Import du fichier par défaut
python3 scripts/import_to_db.py

# Import d'un fichier spécifique
python3 scripts/import_to_db.py --file data/aggregated_demo.json
```

Le script :
- Insère ou met à jour `hourly_line_stats` sans créer de doublons.
- Insère ou met à jour `service_alerts` avec dédoublonnage par `alert_id`.
- Affiche un résumé des lignes et alertes importées.

## Frontend Next.js (V1)

Le frontend est une application Next.js avec TypeScript et App Router. Elle affiche la grille "pyramide horaire" V1 : chaque jour est une colonne avec 24 tranches horaires colorées selon la médiane des retards, et la hauteur de chaque tranche est proportionnelle au nombre de courses.

### Démarrage

```bash
cd frontend
npm install
npm run dev
```

L'application est accessible sur `http://localhost:3000`.

### Architecture

- **`/api/lines`** : route API qui retourne la liste des lignes TCL disponibles.
- **`/api/stats`** : route API qui retourne les statistiques horaires pour une ligne et une date données.
- **`LineSelector`** : composant de sélection de ligne.
- **`HourlyGrid`** : grille CSS avec jours en colonnes et heures en lignes.
- **`HourlyBar`** : barre colorée avec hauteur proportionnelle à `trip_count` et tooltip (médiane, P90, ratio).
- **`AlertBadge`** : badge ⚠️ sur les créneaux avec perturbation active, affichant le motif dans le tooltip.

### Couleurs

Les couleurs françaises du JSON (`"vert"`, `"orange"`, `"rouge"`) sont mappées vers des codes hexadécimaux :

| Couleur | Hex | Condition |
|---|---|---|
| 🟢 Vert | `#22c55e` | médiane ≤ 120 s |
| 🟠 Orange | `#f97316` | 120 s < médiane ≤ 300 s |
| 🔴 Rouge | `#ef4444` | médiane > 300 s |

## Pipeline local complet

Pour reproduire le flux de production localement :

```bash
# 1. Lancer la base de données
docker compose up -d

# 2. Agréger les données brutes
python3 scripts/demo_aggregation.py

# 3. Importer dans PostgreSQL
python3 scripts/import_to_db.py

# 4. Lancer le frontend
cd frontend && npm run dev
```

Le frontend interroge PostgreSQL via les routes API Next.js, reproduisant le même schéma que le déploiement futur sur Vercel + Neon/Supabase.
