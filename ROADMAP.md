# ROADMAP.md — Tableau de bord de fiabilité TCL

## Contexte

Le projet collecte les données brutes TCL/Rhônexpress toutes les 2 minutes et dispose maintenant d’une V1 locale du **tableau de bord interactif**. Cette roadmap distingue l’état livré des validations et évolutions qui restent à faire.

## État d'avancement — 25 novembre 2026

**V1 locale implémentée** : PostgreSQL 16 et Next.js sont disponibles dans deux services Docker Compose; l’importeur et l’agrégateur Python s’exécutent sur l’hôte. L’interface, les routes `/api/lines`, `/api/stats`, `/api/trips`, les alertes et les détails de course sont présents. Les couleurs reposent sur l’écart entre durée estimée et durée GTFS prévue; cette durée estimée est calculée depuis les retards aux terminus, et non mesurée par GPS.

**Validations effectuées** : 35 tests unitaires Python, typecheck, lint et build Next.js réussis. L’agrégation ciblée sur la ligne 115 a traité 2 019 instantanés (20–24/11), produit 161 statistiques et 413 fiches de courses (407 avec durée estimée), puis été importée. Le départ GTFS de 00:00 du 24/11 apparaît dans `/api/stats` comme planifié, sans observation et en gris; l’agrégation complète toutes lignes confondues reste à valider.

**À faire ensuite** : exécuter et contrôler une agrégation complète sur les sources disponibles, importer cet export et vérifier les résultats dans l’API et l’interface; décider ensuite de l’automatisation quotidienne. La migration cloud, l’authentification applicative et les vues V2 restent hors de la V1 locale.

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
| `id` | `39413` | ID numérique de l'arrêt observé (pas le nom) |
| `idtarretdestination` | `48197` | ID numérique du terminus de destination |
| `last_update_fme` | `2026-11-21 22:33:00` | Dernière mise à jour des données |

**Important** : ce sont des **prochains passages** (prévisions), pas des passages passés. Le `delaipassage` est le retard estimé par le système TCL en temps réel.

### Formats de `delaipassage`

Le champ `delaipassage` peut contenir :
- `"22 min"` ou `"-1 min"` → retard ou avance en minutes;
- `"Proche"` → véhicule proche du départ; ne fournit pas de retard numérique pour l’estimation d’une durée complète;
- `"23h34"` → heure de passage, pas un retard, ignorée pour les statistiques de retard.

L’agrégateur actuel traite ces formats. L’automatisation du batch de traitement reste à décider.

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

## V1 — Profil des durées complètes de la ligne

> « C'est un profil heure par heure de la durée complète des courses, construit sur le principe d'une pyramide démographique : chaque journée dessine une silhouette qui s'élargit aux heures de pointe et s'affine en heures creuses. La couleur compare la durée estimée entre terminus à la durée prévue au GTFS. D'un seul coup d'œil sur 15 jours, on repère les créneaux où les trajets complets s'allongent ou sont plus rapides que prévu. »

### Structure de la grille

- Chaque **jour est une colonne verticale**.
- En haut de chaque colonne : **date** + **couleur globale du jour** + **pourcentage des heures dans la cible de durée (±5 min)**.
- En dessous : **24 tranches horaires** (0h à 23h), chacune colorée selon la médiane de l’écart entre durée effective estimée et durée prévue.
- **Largeur de chaque barre** : proportionnelle au nombre de courses observées (`trip_count`). Si aucune observation n’existe, la grille montre le nombre de départs prévus par le GTFS, en gris et explicitement marqué « prévu »; ce volume ne représente pas des courses observées.

### Couleurs par heure (basées sur `duration_delta_sec`)

- 🔵 **Bleu** : écart < −5 min — durée estimée plus courte que prévu de plus de 5 min
- 🟢 **Vert** : écart entre −5 et +5 min — durée estimée proche de l’horaire
- 🟠 **Orange** : écart > 5 min et ≤ 15 min — durée estimée allongée
- 🔴 **Rouge** : écart > 15 min — durée estimée fortement allongée
- ⚪ **Gris** : aucune durée estimée disponible

### Couleur globale du jour

Basée sur la médiane des écarts de durée estimés pendant la journée.

### Pourcentage

Ratio des créneaux estimés avec un écart de durée compris entre −5 et +5 min sur 24 heures.

### Parcours utilisateur

1. L'utilisateur choisit une ligne TCL dans le sélecteur.
2. La grille affiche les jours en colonnes et les heures en lignes; la largeur des barres centrées varie selon le nombre de courses.
3. Les données sont chargées via les routes API Next.js; le survol affiche un popover avec les détails des courses et alertes.

### Rendu — composants React et CSS (implémenté)

La grille est composée en React/HTML/CSS sans bibliothèque graphique dédiée. Les jours sont en colonnes, les heures en lignes, et les barres centrées reflètent les courses observées; un créneau uniquement planifié par le GTFS est gris et explicitement distingué. Un popover personnalisé présente les courses et les alertes. Une bibliothèque graphique n’est pas nécessaire pour la V1; une bibliothèque de carte pourra être évaluée pour la V2.

---

### Décision technique : classement par heure de départ théorique

Chaque course est classée dans le créneau horaire de son **heure de départ théorique au terminus** (issue du GTFS statique), pas de son heure d'arrivée.

**Pourquoi ce choix :**

1. **Éviter l'effet "boule de neige" trompeur** : un bus parti à 8h avec 30 min de retard arrive à 9h05. S'il est classé à 9h, le créneau 9h rougit artificiellement tandis que le créneau 8h paraît plus fluide qu'il ne l'était. Avec l'heure de départ, chaque course reste ancrée dans son créneau d'offre initial.

2. **Cohérence V1 ↔ V2** : un usager cliquant sur le créneau 8h–9h s'attend à voir les départs de 08h04, 08h12, 08h20... (même si le bus de 08h52 termine à 09h35). Sur des lignes longues (C3, T3 — 40 à 50 min), rattacher à l'arrivée décalerait presque toute la ligne d'une heure.

3. **Stabilité de la pyramide** : l'heure de départ théorique (GTFS statique) garantit qu'une course annulée ou très en retard ne change pas de case d'un jour à l'autre. La largeur de la pyramide reste stable pour comparer deux mardis entre eux.

**Nuance importante pour le calcul de la couleur :**

La course reste classée dans le créneau de son heure de départ théorique, mais sa couleur compare la durée effective estimée du trajet complet à sa durée GTFS prévue. L’écart par course est `durée effective estimée − durée prévue`; il est estimé depuis les retards prévisionnels numériques aux terminus. Les deux valeurs doivent provenir du même identifiant de course GTFS et d’observations dont `last_update_fme` a moins de 10 minutes au moment de la capture. Les captures UTC sont normalisées en heure `Europe/Paris`; `Proche`, les valeurs manquantes ou les prévisions périmées ne donnent aucune estimation. La source actuelle ne fournit pas les temps réels de franchissement : l’« effective » reste une estimation, et les retards isolés aux arrêts ne déterminent pas la couleur.

---

## V2 — Vue détaillée inter-arrêt

**Objectif** : Ajouter les statistiques par arrêt et, depuis les courses déjà listées dans le tooltip de la V1, afficher le détail d'une course arrêt par arrêt et visualiser la dérive de retard sur chaque tronçon. Ces analyses sont hors périmètre V1, qui se concentre sur la durée complète de la ligne.

### Parcours utilisateur

1. Survol d'une tranche V1 → voir les identifiants de course et la comparaison des durées prévue/estimée.
2. Clic sur une course → schéma "thermomètre" (arrêts reliés par des segments colorés selon `segment_drift`) ou carte Leaflet/MapLibre avec le tracé GTFS par tronçon.

---

## Données GTFS statiques

Le GTFS statique de TCL est le fichier horaire théorique complet du réseau. Il est nécessaire pour comparer les durées des courses dans la V1; l’agrégateur peut fonctionner sans lui en mode de repli, mais ne peut alors fournir les durées GTFS complètes.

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

1. **Connaître l'heure théorique exacte** de passage à chaque arrêt → comparer les prévisions TCL aux horaires GTFS; la source actuelle ne donne pas l'heure réelle de franchissement.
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

**Choix V1** : PostgreSQL est lancé localement avec Docker Compose, plutôt que de servir directement des fichiers JSON, afin de valider les imports et les requêtes interactives. Le schéma est conçu pour pouvoir migrer ensuite vers PostgreSQL cloud (Neon ou Supabase) ; le déploiement cloud n'est pas inclus dans la V1 locale.

### Table 1 — `hourly_line_stats` (alimente la V1, ultra légère)

Une ligne par `(service_date, line_id, direction_id, hour_slot)`, conformément au JSON produit par `scripts/aggregate_tcl_passages.py`.

| Colonne | Type | Description |
|---|---|---|
| `service_date` | DATE | Jour de service |
| `line_id` | TEXT | Identifiant de la ligne TCL |
| `direction_id` | TEXT | Sens de la ligne |
| `hour_slot` | SMALLINT | Créneau horaire de **départ théorique** (0–23) |
| `trip_count` | INTEGER | Nombre de courses dans le créneau |
| `scheduled_trip_count` | INTEGER | Départs prévus par le calendrier GTFS actif ce jour-là, indépendamment des observations |
| `observation_count` | INTEGER | Nombre de mesures de passage conservé comme diagnostic/compatibilité, pas une statistique V1 |
| `median_delay_sec` | INTEGER | Médiane des retards de passage conservée pour compatibilité; non exposée par le frontend V1 |
| `p90_delay_sec` | INTEGER | 90e percentile des retards de passage conservé pour compatibilité; non exposé par le frontend V1 |
| `on_time_ratio` | NUMERIC(4,2) | Ratio des passages à l'heure conservé pour compatibilité; non exposé par le frontend V1 |
| `status_color` | TEXT | Couleur de la médiane de `duration_delta_sec` (bleu/vert/orange/rouge/indisponible) |
| `has_alert` | BOOLEAN | Indique la présence d'une alerte sur le créneau |
| `alert_label` | TEXT | Libellé de l'alerte, vide en l'absence d'alerte |

**Note** : `hour_slot` est le créneau de classement basé sur l'heure de départ théorique au terminus, conformément à la décision décrite plus haut. Les départs planifiés actifs viennent des calendriers GTFS; un créneau sans observation a `trip_count=0`, `observation_count=0` et le statut `indisponible`. La requête V1 filtre sur ce champ. La clé primaire est `(service_date, line_id, direction_id, hour_slot)`.

La V1 présente les durées complètes prévues/estimées par course et l'écart correspondant. Les colonnes de retards de passage sont conservées pour compatibilité avec les agrégats et imports existants, mais ne sont ni renvoyées par `/api/stats` ni montrées comme indicateurs V1. Les statistiques ciblées par arrêt et par tronçon seront conçues pour la V2.

**Volume** : 24 créneaux × 2 sens × 15 jours = 720 lignes par ligne TCL. Même sur 30 lignes, < 2 Mo.

### Table 2 — `trip_journeys` (détails de course V1)

Une ligne par course du créneau; alimente le tooltip de la grille horaire. `vehicle_label` utilise le numéro de véhicule s'il est fourni par la source, sinon le `trip_id` (`coursetheorique`).

| Colonne | Type | Description |
|---|---|---|
| `service_date`, `line_id`, `direction_id`, `hour_slot` | DATE/TEXT/SMALLINT | Identité du créneau de départ théorique |
| `trip_id` | TEXT | Identifiant `coursetheorique` |
| `vehicle_label` | TEXT | Numéro véhicule s'il existe, sinon identifiant de course |
| `start_stop_id`, `end_stop_id` | TEXT | Terminus GTFS de la course |
| `scheduled_duration_sec` | INTEGER | Durée terminus-à-terminus prévue par le GTFS |
| `effective_duration_sec` | INTEGER | Durée estimée : durée prévue + retard à l'arrivée − retard au départ |
| `duration_delta_sec` | INTEGER | Écart estimé à la durée prévue; négatif si la course est plus rapide |
| `start_delay_sec`, `end_delay_sec` | INTEGER | Retards observés/estimés aux deux terminus |

La durée affichée est une estimation à partir des prévisions TCL aux terminus, pas une mesure GPS réelle. Elle reste nulle si le GTFS ou l'observation d'un des deux terminus manque.

### Table 3 — `trip_stop_segments` (alimente la V2 à la demande)

Au lieu de stocker chaque ping GPS brut, le batch de fin de journée reconstitue chaque course et ne stocke que le passage effectif à chaque arrêt (ou chaque tronçon inter-arrêt).

| Colonne | Type | Description |
|---|---|---|
| `service_date` | DATE | Jour de service |
| `line_id` | TEXT | Identifiant de la ligne |
| `direction_id` | TEXT | Sens de la ligne |
| `hour_slot` | SMALLINT | Créneau horaire de départ théorique |
| `trip_id` | TEXT | Identifiant de la course |
| `vehicle_label` | TEXT | Identifiant du véhicule |
| `stop_sequence` | SMALLINT | Ordre de l'arrêt dans le trajet |
| `from_stop_id` | TEXT | Arrêt de départ du tronçon |
| `to_stop_id` | TEXT | Arrêt d'arrivée du tronçon |
| `scheduled_duration_sec` | INTEGER | Durée prévue entre les arrêts |
| `actual_duration_sec` | INTEGER | Durée réelle entre les arrêts |
| `delay_delta_sec` | INTEGER | Retard pris spécifiquement sur ce tronçon |

**Gestion du volume** : Ne garder en base cloud qu'une fenêtre glissante de 15–30 jours sur cette table détaillée (purge automatique dans le script nocturne). L'historique illimité reste sur le serveur local.

### Table 4 — `stops` (référence statique, alimente la V2)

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

## Calculs du batch de fin de journée (automatisation à faire)

### Étapes du batch nocturne

Quand l’agrégation/import seront automatisés, un batch pourra s’exécuter vers 2h–3h du matin (cron ou systemd timer) :

1. **Traiter les archives `.tar.gz`** de la journée écoulée directement avec l’agrégateur; après un export complet réussi, déplacer les archives dans `data/processed_archives/` pour éviter de les retraiter.
2. **Parser `delaipassage`** : gérer les délais en minutes, `Proche` et les valeurs représentant une heure (`"23h34"`, à ignorer).
3. **Charger le GTFS statique** (`trips.txt`) pour mapper chaque `trip_id` (champ `coursetheorique`) vers son heure de départ théorique au terminus.
4. **Classer chaque passage** dans le créneau horaire de son heure de départ théorique (`hour_slot`).
5. **Grouper par date de service, ligne, direction et heure de départ** : calculer le nombre de courses, les durées complètes prévues/estimées et l’écart médian entre ces durées pour les couleurs V1. Les statistiques spécifiques aux arrêts sont reportées à la V2.
6. **Détecter les courses annulées** : si une course figure dans le GTFS mais n'a jamais émis en temps réel.
7. **UPSERT vers PostgreSQL** : insérer ou mettre à jour `hourly_line_stats` (et `trip_stop_segments` pour la V2).
8. **Purger les données anciennes** : ne garder en base cloud qu'une fenêtre glissante de 15–30 jours sur `trip_stop_segments`.

### Mesures V1 et V2

1. **Écart de durée terminus-à-terminus V1** (`duration_delta_sec = durée effective estimée − durée prévue`) : colore la V1. La durée estimée ajoute au temps GTFS la différence entre les retards prévisionnels numériques et suffisamment frais aux terminus.
2. **Dérive inter-arrêt V2** (`segment_drift = retard à l'arrêt B − retard à l'arrêt A`) : pourra colorer les tronçons V2.
   - Si un bus part de Bellecour avec +6 min et arrive à Cordeliers avec +6 min → tronçon vert (0 min pris sur ce segment, retard accumulé plus tôt).
   - S'il passe de +2 min à +6 min → tronçon rouge (+4 min perdues ici — point noir de circulation).

---

## Stack technique livrée et évolutions envisagées

| Couche | Technologie | Rôle |
|---|---|---|
| Collecte | Python (existant, hors Docker) | Collecte brute toutes les 2 min |
| Agrégation et import V1 | Python (hôte) | Production du JSON agrégé et import dans PostgreSQL local |
| Base V1 locale | PostgreSQL via Docker Compose | Stockage agrégé et requêtes interactives |
| Frontend V1 | Next.js avec TypeScript via Docker Compose | Tableau de bord interactif et routes API |
| Base future | PostgreSQL (Neon/Supabase) | Cible de migration après validation locale |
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
| Base de données | Service `db` PostgreSQL 16 via Docker Compose | Stockage de `hourly_line_stats`, `service_alerts` et `trip_journeys`, port hôte `5432`, volume persistant |
| Frontend et API | Service `frontend` Next.js avec TypeScript via Docker Compose | Interface et routes API dans le même conteneur, port hôte `3000` |
| Collecte et agrégation | Scripts Python exécutés sur l'hôte | Restent hors Docker pour le moment |
| Script d'import | Python (`scripts/import_to_db.py`) exécuté sur l'hôte | UPSERT du JSON agrégé via `localhost:5432` |

### Pipeline local

```
Collecte/agrégation (`aggregate_tcl_passages.py`, hôte) → aggregated_tcl_passages.json → import_to_db.py (hôte)
    → PostgreSQL (`db`, Docker Compose) → API Next.js (`frontend`, Compose) → Grille V1
```

Compose démarre les deux services, PostgreSQL et Next.js, avec une seule commande. Le conteneur Next.js contacte PostgreSQL sur le réseau Compose via `DB_HOST=db`; les scripts Python exécutés sur l'hôte utilisent `DB_HOST=localhost`. Cette configuration permet de valider le frontend et les requêtes SQL avant une éventuelle migration vers Vercel et Neon/Supabase.

### Schéma SQL local

Le fichier `postgres/init.sql` crée les tables `hourly_line_stats`, `service_alerts` et `trip_journeys`, ainsi que les index nécessaires. L’importeur applique aussi le DDL idempotent de `trip_journeys` afin de mettre à niveau un volume PostgreSQL déjà initialisé. Les statistiques, alertes et courses sont mises à jour par UPSERT.

## V1 locale — architecture et livraison

### Objectif et périmètre

La grille « pyramide horaire », son tooltip par course et l’environnement local à **deux services Docker Compose** sont implémentés. Next.js contient l’interface et ses routes API; il n’y a pas de conteneur API séparé. La collecte, l’agrégation et l’import Python restent exécutés sur l’hôte.

**Inclus** : PostgreSQL 16 et son schéma, import/UPSERT du JSON agrégé et des durées par course, application Next.js App Router en TypeScript, routes `/api/lines`, `/api/stats` et `/api/trips`, grille V1 et tooltip de comparaison des durées, documentation de démarrage.

**Hors périmètre** : conteneuriser la collecte ou l'agrégation, automatiser le batch nocturne/cron, déployer en production, authentification, et fonctionnalités V2 (détail inter-arrêt, carte, vue thermomètre).

### Décisions d'architecture

- `docker-compose.yml` orchestre les services `db` (PostgreSQL 16) et `frontend` (Next.js).
- PostgreSQL publie `5432:5432` et conserve les données dans un volume nommé. Un healthcheck vérifie que la base accepte les connexions; le frontend attend cet état sain.
- Le conteneur Next.js lance `npm run dev`, publie `3000:3000` et monte les sources nécessaires au rechargement à chaud. Son accès à PostgreSQL utilise `DB_HOST=db` et le port interne `5432`.
- Les commandes Python sur l'hôte utilisent `DB_HOST=localhost` et `DB_PORT=5432`. Les valeurs de développement sont configurées par variables d'environnement et documentées dans `.env.example`; les secrets locaux ne sont pas ajoutés au dépôt.
- Les routes API utilisent le pilote Node `pg`, tournent dans le runtime Node.js et emploient des requêtes SQL paramétrées.
- Le contrat JSON comprend `hourly_line_stats`, `service_alerts` et `trip_journeys`; les parcours sont importés dans `trip_journeys` avec UPSERT par course.
- Les scripts de collecte, d'agrégation et d'import ne deviennent pas des services Compose dans cette étape.

### Fichiers et composants livrés

```text
docker-compose.yml
postgres/init.sql
scripts/import_to_db.py
frontend/
  Dockerfile
  .dockerignore
  package.json
  src/app/
    layout.tsx
    page.tsx
    api/lines/route.ts
    api/stats/route.ts
    api/trips/route.ts
  src/components/
    LineSelector.tsx
    HourlyGrid.tsx
    HourlyBar.tsx
    AlertBadge.tsx
```

- `scripts/import_to_db.py` lit `data/aggregated_tcl_passages.json` par défaut, ou un chemin fourni en argument; il met à jour les créneaux par `ON CONFLICT` et dédoublonne les alertes par identifiant.
- `GET /api/lines` renvoie les identifiants distincts triés depuis `hourly_line_stats`.
- `GET /api/stats?line=T4&date=YYYY-MM-DD` renvoie les statistiques horaires et alertes de la ligne et date demandées.
- `GET /api/trips?line=T4&date=YYYY-MM-DD&hour=8` fournit les courses et leurs durées prévues/estimées au survol.
- `LineSelector` charge les lignes depuis l'API; `HourlyGrid` organise les jours et les heures; `HourlyBar` représente la couleur et le volume de courses; `AlertBadge` rend les alertes et leur libellé.
- Le tooltip de `HourlyBar` compare la durée GTFS prévue à la durée effective estimée terminus-à-terminus (`durée prévue + retard arrivée − retard départ`); il affiche le numéro véhicule si disponible, sinon `coursetheorique`. Cette estimation n’est pas une mesure réelle; elle est indisponible si le GTFS ou les observations terminus manquent.
- Les barres ont une largeur proportionnelle à `trip_count`. La couleur reflète la médiane de `durée effective estimée − durée prévue` : bleu en avance de plus de 5 min, vert dans ±5 min, orange jusqu’à +15 min, rouge au-delà et gris si aucune durée n’est estimable.

### Étapes livrées

1. **PostgreSQL dans Compose** — service PostgreSQL 16, volume persistant, healthcheck, initialisation par `postgres/init.sql` et tables `hourly_line_stats`, `service_alerts`, `trip_journeys`.
2. **Import des agrégats depuis l'hôte** — validation du JSON, UPSERT transactionnel et remplacement des statistiques/courses pour les périmètres date/ligne d’un export complet.
3. **Next.js et API dans Compose** — application App Router, routes `/api/lines`, `/api/stats`, `/api/trips`, pilote `pg` et requêtes paramétrées.
4. **Grille V1 et documentation** — sélection de ligne, grille horaire colorée, alertes et tooltip indiquant l’identifiant véhicule si disponible, sinon `coursetheorique`, avec durées prévues et estimées.

### Stratégie de validation

- `python3 -m unittest discover -v` : 33 tests réussis, couvrant collecte, agrégation/GTFS et import.
- Une agrégation réelle ciblée sur la ligne 115 a été contrôlée : 2 017 instantanés, 123 statistiques et 413 fiches de courses, dont 407 avec durée estimée; le 23/11 à 18 h, les 12 courses attendues ont une durée estimée.
- Le démarrage local des deux services et les routes du frontend ont été vérifiés précédemment. Il reste à refaire le parcours complet avec un export non filtré produit par la version actuelle de l’agrégateur et importé avec le remplacement des périmètres.

## Prochaines étapes

1. **Valider les données complètes** : exécuter `scripts/aggregate_tcl_passages.py` sans filtre de ligne sur les sources souhaitées, vérifier dates, périmètres et couverture GTFS, puis importer avec `scripts/import_to_db.py` et contrôler API/interface. Pour un lot volontairement partiel, utiliser `--keep-existing-scope` afin de ne pas supprimer des données hors lot.
2. **Automatiser l’exploitation locale** : décider d’un déclenchement après la collecte, de la fréquence de mise à jour du GTFS, de la rétention et du rapport d’échec avant d’ajouter un batch nocturne.
3. **Préparer la production** : définir l’hébergement, sécuriser les secrets, ajouter l’authentification si nécessaire et migrer la base/frontend; ce n’est pas inclus dans la V1 locale.
4. **Développer la V2** : enrichir le modèle avec les segments par arrêt et les arrêts GTFS, puis ajouter la vue thermomètre ou cartographique lorsque la qualité des identifiants et observations le permet.
