# AGENT.md — Contexte pour agents IA travaillant sur ce projet

## Vue d'ensemble

**tcl-fiability-time** collecte en continu les données temps réel des prochains passages TCL et Rhônexpress (transports publics lyonnais) via l'API ouverte de data.grandlyon.com. Le projet transforme ces données brutes en statistiques horaires pour analyser la **fiabilité** et les **retards** du réseau, puis les affiche dans un tableau de bord interactif (frontend Next.js).

**État actuel** : collecte et agrégation fonctionnelles. Le pipeline transforme les instantanés bruts en statistiques horaires prêtes pour PostgreSQL. Le plan frontend V1 (Docker + Next.js) est documenté dans `.junie/plans/frontend-v1-with-docker.md`.

## Architecture

```
tcl-fiability-time/
├── README.md                          # Documentation utilisateur
├── AGENT.md                          # Ce fichier — contexte pour agents IA
├── ROADMAP.md                        # Roadmap détaillée V1/V2
├── .env.example                      # Modèle de variables d'environnement
├── .gitignore                        # Exclut data/, .env, archives/, .pytest_cache/
├── data/                             # Instantanés JSON bruts (ignorés par Git)
│   ├── 20261121T*.json               # Instantanés de collecte
│   ├── aggregated_demo.json          # JSON agrégé prêt pour PostgreSQL
│   └── alerts_archive/               # Archives historiques des alertes
├── scripts/
│   ├── collect_tcl_passages.py       # Collecte brute toutes les 2 min
│   ├── demo_aggregation.py           # Agrégation locale (dédoublonnage, GTFS, alertes)
│   ├── gtfs_loader.py                # Chargement du GTFS statique TCL
│   ├── alerts_loader.py              # Chargement des alertes trafic
│   └── import_to_db.py               # Import JSON → PostgreSQL (à créer)
├── db/
│   └── init.sql                      # Schéma SQL initial (à créer)
├── docker-compose.yml                # PostgreSQL local (à créer)
├── frontend/                         # Application Next.js (à créer)
│   ├── src/app/
│   │   ├── page.tsx                  # Page principale avec sélecteur + grille
│   │   └── api/
│   │       ├── lines/route.ts        # Liste des lignes TCL
│   │       └── stats/route.ts        # Stats horaires par ligne/date
│   └── src/components/
│       ├── LineSelector.tsx          # Sélecteur de ligne
│       ├── HourlyGrid.tsx            # Grille pyramide horaire
│       ├── HourlyBar.tsx             # Barre colorée avec tooltip
│       └── AlertBadge.tsx            # Badge ⚠️ pour alertes
├── tests/
│   └── test_collect_tcl_passages.py  # Tests unitaires de l'archivage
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

Les tests unitaires couvrent la fonction `archive_completed_days` :

- **Archivage normal** : une journée d'hier est archivée, celle d'aujourd'hui est conservée.
- **Nettoyage après archive existante** : si l'archive est déjà valide, les JSON sont supprimés sans recréer l'archive.

```bash
python3 -m unittest tests/test_collect_tcl_passages.py
```

## Données collectées

Chaque instantané JSON contient ~7000-8000 passages (toutes lignes confondues) avec ces champs clés :

| Champ | Exemple | Description |
|-------|---------|-------------|
| `ligne` | `T4` | Identifiant de la ligne |
| `direction` | `Hôp. Feyzin Vénissieux` | Sens de la ligne |
| `delaipassage` | `22 min` | Délai affiché (deux formats : `"22 min"` = retard, `"23h34"` = heure de passage) |
| `type` | `E` | Type de transport (E=bus, T=tram/métro) |
| `coursetheorique` | `550_T4A-1326T_01301060` | Identifiant de la course (`trip_id`) |
| `idtarretdestination` | `39413` | ID numérique de l'arrêt (pas le nom) |
| `heurepassage` | `2026-11-21 22:55:07` | Heure **prévue** du passage |

**Important** : ce sont des **prochains passages** (prévisions), pas des passages passés. Le `delaipassage` est le retard estimé par le système TCL en temps réel.

Les données couvrent **89 lignes TCL** : métros (A, B, D), tramways (T1–T7), chronobus (C1–C27), bus classiques et nocturnes.

## Prochaines étapes — Tableau de bord

La roadmap détaillée pour le tableau de bord interactif se trouve dans [ROADMAP.md](ROADMAP.md).

En résumé, le projet évoluera en deux phases :

1. **V1** : Heatmap horaire par ligne — profil de régularité sur 7 à 15 jours, avec une silhouette qui s'élargit aux heures de pointe et s'affine en heures creuses, colorée selon le retard.
2. **V2** : Vue granulaire par véhicule et inter-arrêt — au clic sur une heure, voir le trajet d'un véhicule avec la dérive de retard entre chaque arrêt.

**Prérequis pour le batch nocturne** : le GTFS statique de TCL (disponible sur data.grandlyon.com) sera nécessaire pour mapper les `trip_id` vers les heures de départ théorique et les noms d'arrêts. Le fichier `stops.txt` sera importé dans une table `stops` de la base cloud (quelques milliers d'arrêts, < 1 Mo). Consultez [ROADMAP.md](ROADMAP.md) pour l'architecture de données (tables `hourly_line_stats`, `trip_stop_segments`, `stops`), les calculs du batch nocturne, la stack technique et le plan de démarrage.

## Pipeline d'agrégation

Le script `scripts/demo_aggregation.py` transforme les instantanés bruts en statistiques horaires prêtes pour PostgreSQL.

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

### GTFS statique — `scripts/gtfs_loader.py`

Le module télécharge le GTFS statique TCL depuis data.grandlyon.com (avec authentification HTTP Basic), parse `trips.txt`, `stop_times.txt` et `routes.txt`, et mappe chaque `coursetheorique` vers son heure de départ au premier arrêt.

- Fonction principale : `load_gtfs()` télécharge et parse le GTFS.
- Fonction de match : `get_trip_departure_hour()` mappe un `coursetheorique` vers l'heure de départ théorique.
- Fallback par suffixe : `get_trip_departure_hour_by_suffix()` permet de matcher les courses des dates passées non couvertes par le GTFS actuel, en utilisant le suffixe stable du `coursetheorique`.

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

Le résultat est exporté dans `data/aggregated_demo.json` avec la structure :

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

## Variables d'environnement

Le fichier `.env` à la racine du projet contient les identifiants API et la configuration de la base de données :

```ini
# API OpenData Grand Lyon (GTFS + Alertes)
GRANDLYON_API_USERNAME=votre_identifiant
GRANDLYON_API_PASSWORD=votre_mot_de_passe

# Base de données PostgreSQL locale
DB_HOST=localhost
DB_PORT=5432
DB_NAME=tcl
DB_USER=tcl
DB_PASSWORD=tcl
```

Le fichier `.env` est ignoré par Git — ne commitez jamais vos identifiants. Un modèle `.env.example` est fourni.

## Plan frontend V1

Le plan d'implémentation du frontend V1 se trouve dans `.junie/plans/frontend-v1-with-docker.md`. Il couvre 4 étapes de livraison :

1. **Docker PostgreSQL et schéma SQL** — `docker-compose.yml` + `db/init.sql` avec les tables `hourly_line_stats` et `service_alerts`.
2. **Script d'import JSON → PostgreSQL** — `scripts/import_to_db.py` avec UPSERT.
3. **Next.js app avec API routes** — `/api/lines` et `/api/stats` qui interrogent PostgreSQL.
4. **Grille pyramide horaire V1** — Composants `LineSelector`, `HourlyGrid`, `HourlyBar`, `AlertBadge`.

Le frontend reproduit le même schéma que le déploiement futur sur Vercel + Neon/Supabase.

## Notes techniques

- **Python 3.9+** requis (types union `date | None`, f-strings).
- **Pas de dépendances externes** : uniquement la bibliothèque standard Python.
- **Les chemins dans les fichiers systemd** contiennent `/chemin/vers/tcl-fiability-time` comme placeholder — `install.sh` les remplace par le chemin réel du serveur via `sed`.
- **Le timer de démarrage** ne doit pas contenir `Requires=tcl-collect.service` — cela causait la désactivation du timer quand le service était arrêté par le timer d'arrêt.
