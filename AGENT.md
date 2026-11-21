# AGENT.md — Contexte pour agents IA travaillant sur ce projet

## Vue d'ensemble

**tcl-fiability-time** collecte en continu les données temps réel des prochains passages TCL et Rhônexpress (transports publics lyonnais) via l'API ouverte de data.grandlyon.com. Le nom du projet indique que les données collectées serviront ultérieurement à analyser la **fiabilité** et les **retards** du réseau.

**État actuel** : phase de collecte uniquement. L'analyse des données n'est pas encore implémentée.

## Architecture

```
tcl-fiability-time/
├── README.md                          # Documentation utilisateur
├── AGENT.md                          # Ce fichier — contexte pour agents IA
├── .gitignore                        # Exclut data/, archives/, .pytest_cache/
├── scripts/
│   └── collect_tcl_passages.py       # Script principal de collecte (~192 lignes)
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

## Notes techniques

- **Python 3.9+** requis (types union `date | None`, f-strings).
- **Pas de dépendances externes** : uniquement la bibliothèque standard Python.
- **Les chemins dans les fichiers systemd** contiennent `/chemin/vers/tcl-fiability-time` comme placeholder — `install.sh` les remplace par le chemin réel du serveur via `sed`.
- **Le timer de démarrage** ne doit pas contenir `Requires=tcl-collect.service` — cela causait la désactivation du timer quand le service était arrêté par le timer d'arrêt.
