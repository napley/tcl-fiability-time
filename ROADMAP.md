# ROADMAP.md — Tableau de bord de fiabilité TCL

## Contexte

Le projet collecte actuellement des données brutes TCL/Rhônexpress toutes les 2 minutes. L'objectif est de construire un **tableau de bord interactif** d'analyse de fiabilité, en deux phases (V1 et V2).

---

## Données collectées

### Structure des fichiers JSON

Chaque instantané JSON contient :

| Champ | Exemple | Description |
|-------|---------|-------------|
| `ligne` | `T4` | Identifiant de la ligne |
| `direction` | `Hôp. Feyzin Vénissieux` | Sens de la ligne |
| `heurepassage` | `2026-11-21 22:55:07` | Heure **prévue** du passage |
| `delaipassage` | `22 min` | Délai affiché (retard ou avance) |
| `type` | `E` | Type de transport (E=bus, T=tram/métro) |
| `coursetheorique` | `550_T4A-1326T_01301060` | Identifiant de la course |
| `idtarretdestination` | `39413` | ID numérique de l'arrêt (pas le nom) |
| `last_update_fme` | `2026-11-21 22:33:00` | Dernière mise à jour des données |

**Important** : ce sont des **prochains passages** (prévisions), pas des passages passés. Le `delaipassage` est le retard estimé par le système TCL en temps réel.

### Deux formats de `delaipassage`

Le champ `delaipassage` a **deux formats** :
- `"22 min"` → retard de 22 minutes (vrai retard)
- `"23h34"` → heure de passage, **pas un retard** (à ignorer ou traiter comme "à l'heure")

**Impact** : le batch nocturne doit gérer ces deux formats pour ne pas corrompre les statistiques.

### Lignes disponibles (89 lignes)

Les données couvrent l'ensemble du réseau TCL :
- **Métros** : A, B, D
- **Tramways** : T1 à T7
- **Chronobus** : C1 à C27, C200, C201
- **Bus classiques** : 31, 33, 35, 36, 37, 38, 40, 41, 45, 46, 49, 52, 54, 59, 60, 62, 63, 67, 68, 69, 72, 78, 88, 89, 90, 93, 102, 103, 107, 108, 109, 112, 114, 115, 116, 117, 118, 119, 120, 121, 141, 5138
- **Nocturnes et autres** : A, B, D, F1, F2, RX, TB11, TB12, BR60

### IDs d'arrêts sans noms

Les données contiennent `idtarretdestination` (ex: 39413) mais pas le nom de l'arrêt. Pour la V1, ce n'est pas critique (on agrège par heure). Pour la V2, il faudra mapper les IDs vers les noms d'arrêts via les données GTFS.

---

## V1 — Profil de régularité heure par heure

> « C'est un profil de régularité heure par heure, construit sur le principe d'une pyramide démographique : chaque journée dessine une silhouette qui s'élargit aux heures de pointe (quand la fréquence est forte) et s'affine en heures creuses. La couleur de chaque tranche montre immédiatement si le service a tenu ses horaires ou décroché. D'un seul coup d'œil sur 15 jours, on distingue un incident isolé en heure creuse d'un engorgement récurrent à l'heure de pointe. »

### Structure de la grille

- Chaque **jour est une colonne verticale**.
- En haut de chaque colonne : **date** + **couleur globale du jour** + **pourcentage d'heures à l'heure**.
- En dessous : **24 tranches horaires** (0h à 23h), chacune colorée selon la médiane des retards.
- **Hauteur de chaque tranche** : proportionnelle au nombre de passages (`trip_count`) dans cette heure. Une heure de pointe avec 20 bus est ~10× plus haute qu'une heure creuse avec 2 bus — créant cette silhouette de pyramide démographique.

### Couleurs par heure (basées sur `median_delay_sec`)

- 🟢 **Vert** : médiane < 2 min (120 sec) — service à l'heure
- 🟠 **Orange** : médiane 2–5 min (120–300 sec) — retard modéré
- 🔴 **Rouge** : médiane > 5 min (300 sec) — retard important

### Couleur globale du jour

Basée sur la médiane de toutes les heures de la journée.

### Pourcentage

Ratio d'heures "à l'heure" (médiane < 2 min) sur 24 heures.

### Parcours utilisateur

1. L'utilisateur choisit une ligne TCL dans un sélecteur.
2. La grille s'affiche avec les jours en colonnes et les tranches horaires en lignes, avec des hauteurs variables qui dessinent la silhouette de chaque jour.
3. Chargement quasi instantané via cache.

### Rendu — composant CSS/SVG maison (recommandé)

Il n'existe pas de bibliothèque graphique prête à l'emploi pour cette visualisation hybride (entre heatmap calendaire et barres centrées symétriques). La géométrie est trop régulière pour justifier une dépendance lourde comme D3.js ou Chart.js.

**Approche recommandée** : un composant HTML/CSS + SVG sur mesure (~50-100 lignes de code), sans dépendance JavaScript graphique.

**Avantages** :
- **Zéro dépendance** : pas de bundle JS lourd à charger sur Vercel.
- **Géométrie triviale** : chaque cellule est un conteneur flex/grid centré contenant une barre de largeur proportionnelle à `trip_count`.
- **Interaction V2 naturelle** : chaque cellule est un `<button>` ou `<div>` accessible au clavier et au clic, avec hover et tooltip natif.
- **Rendu net** : flex `justify-center items-center` centre automatiquement chaque barre symétriquement, sur mobile comme desktop.

**Implémentation minimale** :
- **CSS Grid** pour la structure globale (jours en colonnes, heures en lignes).
- **Flexbox** pour centrer chaque barre symétriquement dans sa cellule.
- **Divs simples ou SVG inline** pour les barres colorées.
- **Tooltips natifs** (`title`) ou maison pour les détails au survol.
- **Zéro dépendance JS** pour le rendu : juste du JSON fetché et rendu en HTML.

**Quand utiliser une bibliothèque** : D3.js serait justifié uniquement si des transitions animées complexes, du zoom/pan sur la grille, ou un tracé cartographique avancé étaient nécessaires — ce qui relève de la V2 (où Leaflet/MapLibre suffit pour la carte).

---

### Décision technique : classement par heure de départ théorique

Chaque course est classée dans le créneau horaire de son **heure de départ théorique au terminus** (issue du GTFS statique), pas de son heure d'arrivée.

**Pourquoi ce choix :**

1. **Éviter l'effet "boule de neige" trompeur** : un bus parti à 8h avec 30 min de retard arrive à 9h05. S'il est classé à 9h, le créneau 9h rougit artificiellement tandis que le créneau 8h paraît plus fluide qu'il ne l'était. Avec l'heure de départ, chaque course reste ancrée dans son créneau d'offre initial.

2. **Cohérence V1 ↔ V2** : un usager cliquant sur le créneau 8h–9h s'attend à voir les départs de 08h04, 08h12, 08h20... (même si le bus de 08h52 termine à 09h35). Sur des lignes longues (C3, T3 — 40 à 50 min), rattacher à l'arrivée décalerait presque toute la ligne d'une heure.

3. **Stabilité de la pyramide** : l'heure de départ théorique (GTFS statique) garantit qu'une course annulée ou très en retard ne change pas de case d'un jour à l'autre. La largeur de la pyramide reste stable pour comparer deux mardis entre eux.

**Nuance importante pour le calcul du retard :**

Même si la course est classée dans le créneau de son heure de départ (ex. 8h–9h), le retard mesuré doit couvrir l'ensemble du trajet — par exemple via le retard moyen/max sur tous ses arrêts ou le retard à l'arrivée finale. Ainsi :
- Le bus est classé dans le créneau de 8h (son heure de départ théorique).
- Sa couleur reflète la galère qu'il a vécue sur tout son trajet (y compris s'il a pris du retard à 9h05 en fin de ligne).

---

## V2 — Vue granulaire par véhicule et inter-arrêt

**Objectif** : Au clic sur une tranche horaire (Jour, Heure), afficher la liste des passages, puis au clic sur un véhicule, visualiser son trajet avec une couleur entre les arrêts selon s'il a pris du retard ou non.

### Parcours utilisateur

1. Clic ou survol d'une tranche → requête légère pour les `trip_id` de ce créneau.
2. Affichage de la liste des passages (ex. 08:12 (+1 min), 08:24 (+7 min)).
3. Clic sur une course → affichage d'un schéma "thermomètre" (liste verticale des arrêts reliés par des segments colorés selon `segment_drift`) ou une carte Leaflet/MapLibre avec le tracé GTFS découpé par tronçon.

---

## Données GTFS statiques

Le GTFS statique de TCL est le fichier horaire théorique complet du réseau. Il est **indispensable** pour le batch nocturne et la V2.

### Fichiers du GTFS

C'est une archive `.zip` avec plusieurs fichiers `.txt` (format CSV) :

| Fichier | Contenu |
|---------|---------|
| `routes.txt` | Toutes les lignes (Métro A, Tram T1, Bus C3...), noms, couleurs, types |
| `stops.txt` | Tous les arrêts physiques avec nom, code et coordonnées GPS |
| `trips.txt` | Chaque course individuelle prévue (liée à une ligne et un calendrier) |
| `stop_times.txt` | **Le cœur** — pour chaque `trip_id`, la liste ordonnée des arrêts et l'heure théorique de passage à chaque arrêt |
| `calendar.txt` | Les jours où chaque course circule (semaine, samedi, dimanche, vacances) |
| `shapes.txt` | Les tracés géographiques détaillés des lignes (utile pour la V2) |

### Pourquoi indispensable

Le flux temps réel donne des estimations, mais c'est en **croisant** les données collectées avec le GTFS statique (via `trip_id` et `stop_id`) que le script de fin de journée peut :

1. **Connaître l'heure théorique exacte** de passage à chaque arrêt → calculer le retard réel (réel - théorique).
2. **Détecter les courses annulées** : si une course figure dans `trips.txt` mais n'a jamais émis en temps réel, elle a probablement été coupée.
3. **Mapper les IDs d'arrêts vers les noms** pour la V2.
4. **Alimenter la V2** avec l'ordre des arrêts et les tracés géographiques.

### Mise à jour automatique

Le GTFS est mis à jour périodiquement par SYTRAL (changement d'horaires d'été, rentrée, travaux). Il faudra le **re-télécharger automatiquement une fois par semaine ou par mois** dans le script local.

---

### Base de données des arrêts (stops)

Le fichier `stops.txt` du GTFS fournit déjà la base de données des arrêts — pas besoin de la créer soi-même. Chaque ligne donne :

- `stop_id` : l'identifiant technique exact utilisé dans le flux temps réel pour faire la jointure.
- `stop_name` : le libellé officiel de l'arrêt (ex. Bellecour Le Viste, Gare Part-Dieu Vivier Merle).
- `stop_lat` et `stop_lon` : les coordonnées GPS précises.
- `parent_station` : utile pour regrouper les deux sens d'un même arrêt sous un seul nom.

**Où stocker selon la version :**

| Version | Besoin réel | Où le mettre |
|---|---|---|
| V1 (pyramide horaire) | Aucun — agrégats par ligne et heure suffisent | Seulement sur le serveur local pour les calculs |
| V2 (schéma thermomètre) | `stop_id` → `stop_name` | Table `stops` dans la BDD cloud ou fichier JSON `stops.json` (< 300 Ko) |
| V2 (carte interactive) | `stop_id` → `stop_name` + lat/lon + `shapes.txt` | Table `stops` dans la BDD cloud ou JSON statique |

**Astuce** : les arrêts bougent très rarement. Importer `stops.txt` dans une table `stops` de la BDD cloud lors de la mise à jour hebdomadaire/mensuelle du GTFS — ça pèse moins d'un mégaoctet.

---

## Gestion des déviations (manifestations, travaux...)

Le système restera souple à condition de **ne pas faire une jointure rigide** avec le GTFS. Trois cas réels :

### 1. Course coupée en deux (même `trip_id`)

Le bus démarre normalement mais saute des arrêts au centre-ville bloqué.
- **Solution** : ne pas rejeter une course parce qu'il lui manque des arrêts. Calculer le retard sur les arrêts réellement observés, marquer les arrêts sautés comme `skipped`.

### 2. Navette de remplacement (`trip_id` inconnu du GTFS)

En cas de manif, le PC bus injecte des courses hors grille théorique.
- **Solution** : rattacher la course à sa `line_id` + heure de départ réelle. Elle apparaîtra dans le bon créneau horaire.

### 3. Arrêts neutralisés (temps réel absent)

Toute une portion de ligne est suspendue, pas de données temps réel.
- **Solution** : distinguer "service interrompu" avec une teinte ou badge dédié sur le créneau.

### Impact sur V1 et V2

- **V1** : Grâce au rattachement par `line_id` + créneau de départ, la barre s'affiche normalement même si le parcours a changé. On peut aussi archiver le flux d'alertes GTFS-RT pour marquer automatiquement les journées avec perturbations.
- **V2** : Au lieu de forcer la liste des arrêts du GTFS, construire la séquence à partir des arrêts réellement desservis — les arrêts sautés apparaissent en pointillés gris ("déviation").

---

## Architecture de données

**Choix** : Base PostgreSQL cloud (Neon ou Supabase) plutôt que fichiers JSON statiques. Permet des requêtes interactives et reste dans les limites gratuites (< 500 Mo).

### Table 1 — `hourly_line_stats` (alimente la V1, ultra légère)

Une ligne par `(date_exploitation, line_id, direction_id, departure_hour_slot)`.

| Colonne | Type | Description |
|---|---|---|
| `date_exploitation` | DATE | Jour de collecte |
| `line_id` | TEXT | Identifiant de la ligne TCL |
| `direction_id` | TEXT | Sens de la ligne |
| `departure_hour_slot` | SMALLINT | Créneau horaire de **départ théorique** (0–23) |
| `median_delay_sec` | INTEGER | Médiane des retards en secondes |
| `p90_delay_sec` | INTEGER | 90e percentile des retards |
| `on_time_ratio` | NUMERIC(4,2) | Ratio de passages à l'heure (0–1) |
| `trip_count` | INTEGER | Nombre de courses dans le créneau |
| `status_color` | TEXT | Couleur calculée (vert/orange/rouge) |

**Note** : `departure_hour_slot` distingue le créneau de classement (heure de départ théorique au terminus) du créneau d'observation. La requête V1 filtre par `departure_hour_slot`.

**Volume** : 24 créneaux × 2 sens × 15 jours = 720 lignes par ligne TCL. Même sur 30 lignes, < 2 Mo.

### Table 2 — `trip_stop_segments` (alimente la V2 à la demande)

Au lieu de stocker chaque ping GPS brut, le batch de fin de journée reconstitue chaque course et ne stocke que le passage effectif à chaque arrêt (ou chaque tronçon inter-arrêt).

| Colonne | Type | Description |
|---|---|---|
| `date_exploitation` | DATE | Jour de collecte |
| `line_id` | TEXT | Identifiant de la ligne |
| `direction_id` | TEXT | Sens de la ligne |
| `hour_slot` | SMALLINT | Créneau horaire |
| `trip_id` | TEXT | Identifiant de la course |
| `vehicle_label` | TEXT | Identifiant du véhicule |
| `stop_sequence` | SMALLINT | Ordre de l'arrêt dans le trajet |
| `from_stop_id` | TEXT | Arrêt de départ du tronçon |
| `to_stop_id` | TEXT | Arrêt d'arrivée du tronçon |
| `scheduled_duration_sec` | INTEGER | Durée prévue entre les arrêts |
| `actual_duration_sec` | INTEGER | Durée réelle entre les arrêts |
| `delay_delta_sec` | INTEGER | Retard pris spécifiquement sur ce tronçon |

**Gestion du volume** : Ne garder en base cloud qu'une fenêtre glissante de 15–30 jours sur cette table détaillée (purge automatique dans le script nocturne). L'historique illimité reste sur le serveur local.

### Table 3 — `stops` (référence statique, alimente la V2)

Importée depuis `stops.txt` du GTFS statique. Met à jour hebdomadaire ou mensuelle.

| Colonne | Type | Description |
|---|---|---|
| `stop_id` | TEXT (PK) | Identifiant de l'arrêt |
| `stop_name` | TEXT | Libellé officiel |
| `stop_lat` | NUMERIC(10, 7) | Latitude |
| `stop_lon` | NUMERIC(10, 7) | Longitude |
| `parent_station` | TEXT | Station parente (pour regrouper les sens) |

**Volume** : quelques milliers d'arrêts pour tout le réseau TCL, < 1 Mo.

---

## Calculs du batch de fin de journée

### Étapes du batch nocturne

Le script Python s'exécute vers 2h–3h du matin (planifié via cron ou systemd timer) :

1. **Extraire les archives `.tar.gz`** de la journée écoulée depuis `data/tcl-passages/`.
2. **Parser `delaipassage`** : gérer les deux formats (`"22 min"` = vrai retard, `"23h34"` = heure de passage à ignorer).
3. **Charger le GTFS statique** (`trips.txt`) pour mapper chaque `trip_id` (champ `coursetheorique`) vers son heure de départ théorique au terminus.
4. **Classer chaque passage** dans le créneau horaire de son heure de départ théorique (`departure_hour_slot`).
5. **Grouper par `(ligne, direction, departure_hour_slot)`** : calculer médiane des délais, p90, `on_time_ratio`, `trip_count`.
6. **Détecter les courses annulées** : si une course figure dans le GTFS mais n'a jamais émis en temps réel.
7. **UPSERT vers PostgreSQL** : insérer ou mettre à jour `hourly_line_stats` (et `trip_stop_segments` pour la V2).
8. **Purger les données anciennes** : ne garder en base cloud qu'une fenêtre glissante de 15–30 jours sur `trip_stop_segments`.

### Deux mesures distinctes pour la V2

1. **Retard cumulé à l'arrêt** (`arrival_delay = heure réelle − heure théorique GTFS`) : colore la V1.
2. **Dérive inter-arrêt** (`segment_drift = retard à l'arrêt B − retard à l'arrêt A`) : colore la V2.
   - Si un bus part de Bellecour avec +6 min et arrive à Cordeliers avec +6 min → tronçon vert (0 min pris sur ce segment, retard accumulé plus tôt).
   - S'il passe de +2 min à +6 min → tronçon rouge (+4 min perdues ici — point noir de circulation).

---

## Stack technique proposée

| Couche | Technologie | Rôle |
|---|---|---|
| Collecte | Python (existant) | Collecte brute toutes les 2 min |
| Batch nocturne | Python (à créer) | Agrégation locale vers 2h–3h du matin |
| Base cloud | PostgreSQL (Neon/Supabase) | Stockage agrégé, requêtes interactives |
| Frontend | Next.js ou SvelteKit (Vercel) | Tableau de bord interactif |
| Cartographie | Leaflet / MapLibre | Visualisation V2 avec tracé GTFS |

---

## Évolutions du script de collecte

Pour préparer la V2, le script de collecte pourrait évoluer :

1. **Format d'archive** : Passer de `.tar.gz` à `.jsonl` (une ligne JSON par tick, append en mode `'a'`) puis compression en fin de journée. Plus sûr en cas d'arrêt brutal.
2. **Champs supplémentaires** : Ajouter progressivement les champs nécessaires à la vue inter-arrêt (horodatage de passage par arrêt, ordre des arrêts, `trip_id`, `vehicle_id`).
3. **Filtrage** : Gérer les courses partielles, les bus non géolocalisés, et les données manquantes.

---

## Environnement de développement local

Avant le déploiement cloud, le projet inclut un environnement local complet pour tester le pipeline de bout en bout :

### Composants locaux

| Composant | Technologie | Rôle |
|---|---|---|
| Base de données | PostgreSQL via Docker Compose | Stockage local de `hourly_line_stats` et `service_alerts` |
| Script d'import | Python (`import_to_db.py`) | UPSERT du JSON agrégé vers PostgreSQL |
| Frontend | Next.js avec TypeScript | Grille "pyramide horaire" V1 |
| API | Routes Next.js (`/api/lines`, `/api/stats`) | Interrogation de PostgreSQL |

### Pipeline local

```
aggregated_demo.json → import_to_db.py → PostgreSQL (Docker) → Next.js API → Grille V1
```

Ce schéma reproduit fidèlement le fonctionnement futur en production (Vercel + Neon/Supabase), permettant de valider le frontend et les requêtes SQL avant déploiement.

### Schéma SQL local

Le fichier `db/init.sql` crée automatiquement les tables au démarrage de Docker Compose :

- **`hourly_line_stats`** : clé primaire composite `(service_date, line_id, direction_id, hour_slot)` pour UPSERT sans doublons.
- **`service_alerts`** : alertes avec `alert_id` en clé primaire, `affected_lines` en tableau de texte.

## Plan de démarrage concret

1. **Semaine 1–2** : Laisser la collecte tourner sur 2–3 lignes contrastées (ex. C3 ou C13 chronobus + un tramway) pendant quelques jours. Vérifier la qualité des identifiants `trip_id` / `vehicle_id` dans les flux DataGrandLyon.
2. **Semaine 3** : Créer un projet Neon ou Supabase gratuit avec `hourly_line_stats` et `stops`. Télécharger le GTFS statique TCL et importer `stops.txt` dans la table `stops`. Écrire le batch nocturne Python (agrégation locale + UPSERT cloud).
3. **Semaine 4** : Brancher un frontend Vercel (Next.js/SvelteKit) sur la base cloud pour sortir une V1 fonctionnelle.
4. **Semaine 5+** : Ajouter `trip_stop_segments` et la vue thermomètre/carte pour la V2 une fois la gestion des véhicules comprise.
