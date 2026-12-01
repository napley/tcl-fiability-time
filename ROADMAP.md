# ROADMAP.md — Tableau de bord de fiabilité TCL

## Contexte

Le projet collecte les données brutes TCL/Rhônexpress toutes les 2 minutes et dispose maintenant d’une V1 locale du **tableau de bord interactif**. Cette roadmap distingue l’état livré des validations et évolutions qui restent à faire.

## État d'avancement — 1 décembre 2026

**V1 locale implémentée** : PostgreSQL 16 et Next.js sont disponibles dans deux services Docker Compose; l’importeur et l’agrégateur Python s’exécutent sur l’hôte. L’interface, les routes `/api/lines`, `/api/stats`, `/api/trips`, les alertes et les détails de course sont présents. La couleur principale représente l’écart à l’horaire de l’arrivée inférée par disparition du passage au terminus final; le popover colore séparément l’écart de durée complète par course. L’arrivée est inférée à partir des captures, pas fournie comme événement explicite ni mesurée par GPS.

**Validations effectuées** : 65 tests unitaires Python réussis; typecheck, lint et build Next.js ont également réussi. L’agrégation ciblée sur la ligne 115 a traité 2 019 instantanés (20–24/11), produit 161 statistiques et 413 fiches de courses (407 avec durée estimée), puis été importée. Le pipeline quotidien est testé avec des sources synthétiques; l’audit des captures du 28/11 retrouve les intervalles manquants de 00:58–04:30 et 15:12–19:21 (heure française), enregistrés en base et vérifiés via `/api/stats`.

**À faire ensuite** : exécuter `make pipeline` sur les sources complètes disponibles, puis contrôler les dates/périmètres importés dans l’API et l’interface. Le déclenchement automatique après collecte reste à décider; la migration cloud, l’authentification applicative et les vues V2 restent hors de la V1 locale.

---

## Données collectées

### Structure des fichiers JSON

Chaque instantané JSON contient :

| Champ | Exemple | Description |
|-------|---------|-------------|
| `ligne` | `T4` | Identifiant de la ligne |
| `direction` | `Hôp. Feyzin Vénissieux` | Sens de la ligne |
| `heurepassage` | `2026-11-21 22:55:07` | Heure de passage **estimée** (ou théorique si `type` = `T`) |
| `delaipassage` | `22 min` | Temps d’attente affiché (pas un retard) |
| `type` | `E` | Hypothèse : E = estimé, T = théorique |
| `coursetheorique` | `550_T4A-1326T_01301060` | Identifiant de la course |
| `id` | `39413` | ID numérique de l'arrêt observé (pas le nom) |
| `idtarretdestination` | `48197` | ID numérique du terminus de destination |
| `last_update_fme` | `2026-11-21 22:33:00` | Dernière mise à jour des données |

**Important** : ce sont des **prochains passages** (prévisions), pas des passages passés. Le `delaipassage` est un temps d’attente; le retard se calcule par rapport au GTFS (voir [`doc/api-donnees-grand-lyon.md`](doc/api-donnees-grand-lyon.md)).

### Formats de `delaipassage`

Le champ `delaipassage` peut contenir :
- `"22 min"` → passage dans 22 minutes;
- `"Proche"` → passage dans moins d’une minute;
- `"23h34"` → passage dans une heure ou plus, affiché en heure.

Aucune de ces valeurs n’est un retard : le retard au départ est `heurepassage` moins l’horaire GTFS.

L’agrégateur actuel traite ces formats. Le traitement journalier est disponible à la demande; son déclenchement automatique après collecte reste à décider.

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

> « C'est un profil heure par heure des courses, construit sur le principe d'une pyramide démographique : chaque journée dessine une silhouette qui s'élargit aux heures de pointe et s'affine en heures creuses. La couleur principale compare l'heure de disparition du passage au terminus final à l'horaire prévu; le détail par course colore aussi la durée complète selon qu'elle est plus courte ou plus longue que prévu. »

### Structure de la grille

- Chaque **jour est une colonne verticale**.
- En haut de chaque colonne : **date** + **couleur globale du jour** + **pourcentage des heures avec une arrivée inférée au terminus dans la cible (±5 min)**.
- En dessous : **24 tranches horaires** (0h à 23h), chacune colorée selon la médiane du retard inféré à l’arrivée au terminus final.
- **Largeur de chaque barre** : proportionnelle au nombre de courses observées (`trip_count`). Si aucune observation n’existe, la grille montre le nombre de départs prévus par le GTFS, en gris et explicitement marqué « prévu »; ce volume ne représente pas des courses observées.

### Couleurs principales par heure (basées sur l’arrivée inférée par disparition au terminus final)

- 🔵 **Bleu** : retard à l’arrivée < −5 min — passage disparu plus de 5 min avant l’horaire
- 🟢 **Vert** : retard entre −5 et +5 min — passage disparu dans la cible horaire
- 🟠 **Orange** : retard > 5 min et ≤ 15 min à l’arrivée
- 🔴 **Rouge** : retard > 15 min à l’arrivée
- ⚪ **Gris** : aucune disparition exploitable au terminus final

Dans le popover, chaque course affiche également sa durée complète prévue et estimée. La durée estimée et son écart à la durée GTFS sont colorés selon `duration_delta_sec` (bleu si le trajet estimé est plus court de plus de 5 min, vert dans ±5 min, orange jusqu’à +15 min, rouge au-delà); cette couleur secondaire ne remplace pas celle de l’arrivée finale dans la grille.

### Couleur globale du jour

Basée sur la médiane des retards estimés à l’arrivée au terminus final pendant la journée.

### Pourcentage

Ratio des créneaux sans coupure dont l’écart médian à l’arrivée au terminus final est compris entre −5 et +5 min.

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

**Nuance importante pour le calcul des couleurs :**

La course reste classée dans le créneau de son heure de départ théorique. La couleur de la grille reflète le retard d’arrivée inféré depuis le milieu entre la dernière capture où le passage au terminus final était présent et la première où il est absent (`end_delay_sec`); cette absence doit être confirmée par la capture rapprochée suivante. À la cadence nominale de deux minutes, l’incertitude d’échantillonnage est d’environ ±1 minute si les captures sont régulières. Dans le popover, une couleur secondaire représente l’écart de durée complète `durée estimée − durée prévue` (`duration_delta_sec`). Le retard prévisionnel TCL à l’arrivée n’est pas utilisé. La durée complète estimée combine l’heure de disparition avec le retard numérique observé au départ, rattachés à la même course GTFS; l’observation de départ doit avoir un `last_update_fme` vieux de 10 minutes au plus. Une disparition avant l’horaire prévu, une coupure dépassant le seuil entre captures, `Proche` ou une valeur manquante/invalide ne produit pas d’arrivée ou de durée estimée. La source ne fournit pas d’événement explicite de franchissement : l’heure de disparition est une inférence depuis les captures, pas une mesure GPS.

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

Une ligne par départ GTFS planifié dans chaque périmètre date/ligne agrégé; les observations de la course complètent cette fiche au lieu de remplacer la liste des horaires. `is_observed` permet de distinguer les départs observés de ceux qui restent uniquement planifiés. `vehicle_label` utilise le numéro de véhicule s'il est fourni par la source, sinon le `trip_id` (`coursetheorique`).

| Colonne | Type | Description |
|---|---|---|
| `service_date`, `line_id`, `direction_id`, `hour_slot` | DATE/TEXT/SMALLINT | Identité du créneau de départ théorique |
| `trip_id` | TEXT | Identifiant `coursetheorique` |
| `vehicle_label` | TEXT | Identifiant de course (la source ne fournit pas le véhicule) |
| `start_stop_id`, `end_stop_id` | TEXT | Terminus GTFS de la course |
| `scheduled_duration_sec` | INTEGER | Durée terminus-à-terminus prévue par le GTFS |
| `effective_duration_sec` | INTEGER | Durée estimée : durée prévue + retard d'arrivée inféré par disparition − retard observé au départ |
| `duration_delta_sec` | INTEGER | Écart estimé à la durée prévue; négatif si la course est plus rapide |
| `start_delay_sec`, `end_delay_sec` | INTEGER | Retard numérique observé au départ et retard d'arrivée inféré depuis la disparition du passage au terminus final |
| `is_observed` | BOOLEAN | Indique si au moins une observation TCL de cette course a été collectée |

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
| Agrégation et import V1 | Python (hôte) | Traitement par date de service vers PostgreSQL; export JSON disponible séparément |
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
| Agrégation/import | Python (`scripts/aggregate_tcl_passages.py --daily-import`) exécuté sur l'hôte | SQLite temporaire par date de service et transaction PostgreSQL via `localhost:5432` |

### Pipeline local

```
Collecte (`collect_tcl_passages.py`, hôte) → instantanés JSON / archives
    → agrégation + import par date de service (`aggregate_tcl_passages.py --daily-import`)
    → PostgreSQL (`db`, Docker Compose) → API Next.js (`frontend`, Compose) → Grille V1
```

Compose démarre les deux services, PostgreSQL et Next.js, avec une seule commande. Le conteneur Next.js contacte PostgreSQL sur le réseau Compose via `DB_HOST=db`; les scripts Python exécutés sur l'hôte utilisent `DB_HOST=localhost`. Le pipeline quotidien parcourt les sources une seule fois, dédoublonne dans un SQLite temporaire par date de service, importe chaque journée dans une transaction, puis supprime ce SQLite. Une date de service couvre 03:01 à 03:00 le lendemain en heure `Europe/Paris` : les départs de 00:00 à 03:00, comme le départ TB11 de 01:00, appartiennent à la veille; les services GTFS sont néanmoins évalués sur la date civile réelle du départ. `--service-date YYYY-MM-DD` sélectionne une journée opérationnelle; `--service-date-from` et `--service-date-to` limitent le traitement à une plage inclusive. Une date explicitement sélectionnée sans filtre de ligne est entièrement remplacée, afin de retirer aussi les anciennes lignes absentes des sources. Dans tous les cas, le flux source est parcouru chronologiquement pour préserver les courses de nuit et détecter les observations tardives, et les archives ne sont pas déplacées en mode filtré. Le pipeline détecte aussi les trous entre captures supérieurs à 5 minutes, les enregistre dans `collection_gaps` et marque les créneaux concernés dans l'API et la grille; les créneaux touchés ne contribuent pas au résumé journalier et gardent leur couleur d'arrivée au terminus. `make detect-gaps` permet d'auditer les archives déjà traitées. Les logs donnent une progression toutes les 100 captures et un résumé par date/ligne; seuls les créneaux incomplets, non observés ou aux écarts extrêmes sont détaillés par défaut, et `--verbose` affiche tous les détails. L'export JSON global reste disponible avec `make aggregate` suivi de `make import`.

### Schéma SQL local

Le détecteur exclut la pause planifiée de 01:00 à 04:30, heure `Europe/Paris`, jusqu’à `COLLECTION_PAUSE_UNTIL` (collecte 24 h/24 ensuite), et découpe les interruptions qui la chevauchent. La prochaine synchronisation via `make pipeline` ou `make detect-gaps ... --register-in-database` retire également de PostgreSQL les anciennes alertes correspondant à cette pause.

Le fichier `postgres/init.sql` crée les tables `hourly_line_stats`, `service_alerts`, `trip_journeys` et `collection_gaps`, ainsi que les index nécessaires. L’importeur applique aussi les DDL idempotents nécessaires pour mettre à niveau un volume PostgreSQL déjà initialisé. Les statistiques, alertes, courses et coupures sont mises à jour par UPSERT.

## V1 locale — architecture et livraison

### Objectif et périmètre

La grille « pyramide horaire », son tooltip par course et l’environnement local à **deux services Docker Compose** sont implémentés. Next.js contient l’interface et ses routes API; il n’y a pas de conteneur API séparé. La collecte, l’agrégation et l’import Python restent exécutés sur l’hôte.

**Inclus** : PostgreSQL 16 et son schéma, import/UPSERT du JSON agrégé et pipeline direct quotidien par date de service, détection des interruptions de collecte, application Next.js App Router en TypeScript, routes `/api/lines`, `/api/stats` et `/api/trips`, grille V1 et tooltip de comparaison des durées, documentation de démarrage.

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

- `scripts/import_to_db.py` lit `data/aggregated_tcl_passages.json` par défaut, ou un chemin fourni en argument; il met à jour les créneaux par `ON CONFLICT` et dédoublonne les alertes par identifiant. `make pipeline` utilise aussi son contrat de validation et importe directement une date de service à la fois; `AGGREGATE_ARGS="--service-date YYYY-MM-DD"` sélectionne un jour et `--service-date-from/--service-date-to` sélectionnent une plage inclusive, sans déplacer les archives sources.
- `GET /api/lines` renvoie les identifiants distincts triés depuis `hourly_line_stats`.
- `GET /api/stats?line=T4&date=YYYY-MM-DD` renvoie les statistiques horaires, dont l’écart médian à l’arrivée au terminus final (`median_end_delay_sec`), `arrival_status_color` et l’écart médian de durée complète, ainsi que les alertes et interruptions de collecte chevauchant les créneaux demandés.
- `GET /api/trips?line=T4&date=YYYY-MM-DD&hour=8` fournit les courses et leurs durées prévues/estimées au survol.
- `LineSelector` charge les lignes depuis l'API; `HourlyGrid` organise les jours et les heures; `HourlyBar` représente la couleur et le volume de courses; `AlertBadge` rend les alertes et leur libellé.
- Le tooltip de `HourlyBar` compare la durée GTFS prévue à la durée totale estimée terminus-à-terminus (`durée prévue + retard arrivée − retard départ`); il affiche le numéro véhicule si disponible, sinon `coursetheorique`, ainsi que l’écart estimé à l’arrivée finale. Ces estimations ne sont pas des mesures réelles; la durée complète est indisponible si le GTFS ou l’une des observations aux terminus manque.
- Les barres ont une largeur proportionnelle à `trip_count`. La couleur principale reflète la médiane de l’écart estimé à l’arrivée au terminus final : bleu si l’arrivée est en avance de plus de 5 min, vert dans ±5 min, orange jusqu’à +15 min, rouge au-delà et gris si aucune arrivée n’est estimable. Dans le popover, la durée totale estimée et son écart à la durée prévue sont colorés séparément selon `duration_delta_sec`.

### Étapes livrées

1. **PostgreSQL dans Compose** — service PostgreSQL 16, volume persistant, healthcheck, initialisation par `postgres/init.sql` et tables `hourly_line_stats`, `service_alerts`, `trip_journeys`, `collection_gaps`.
2. **Import des agrégats depuis l'hôte** — validation du JSON, UPSERT transactionnel et remplacement des périmètres d’un export complet; un pipeline journalier direct sans export global est aussi disponible.
3. **Next.js et API dans Compose** — application App Router, routes `/api/lines`, `/api/stats`, `/api/trips`, pilote `pg` et requêtes paramétrées.
4. **Grille V1 et documentation** — sélection de ligne, grille horaire colorée, alertes et tooltip indiquant l’identifiant véhicule si disponible, sinon `coursetheorique`, avec durées prévues et estimées.

### Stratégie de validation

- `python3 -m unittest discover -v` : 65 tests réussis, couvrant collecte, agrégation/GTFS, détection des coupures et import.
- Une agrégation réelle ciblée sur la ligne 115 a été contrôlée : 2 017 instantanés, 123 statistiques et 413 fiches de courses, dont 407 avec durée estimée; le 23/11 à 18 h, les 12 courses attendues ont une durée estimée.
- Le démarrage local des deux services et les routes du frontend ont été vérifiés précédemment. Il reste à refaire le parcours complet avec un export non filtré produit par la version actuelle de l’agrégateur et importé avec le remplacement des périmètres.

## Prochaines étapes

1. **Valider le pipeline journalier sur les données complètes** : démarrer PostgreSQL puis exécuter `make pipeline` sur les sources souhaitées; contrôler les dates/périmètres importés, les routes API et l'interface. Le pipeline a une transaction par date et est relançable; il ne déplace les archives qu'après réussite complète. L'export JSON global reste disponible avec `make aggregate` puis `make import`.
2. **Automatiser l’exploitation locale** : décider d’un déclenchement après la collecte, de la fréquence de mise à jour du GTFS, de la rétention et du rapport d’échec avant d’ajouter un batch nocturne.
3. **Préparer la production** : définir l’hébergement, sécuriser les secrets, ajouter l’authentification si nécessaire et migrer la base/frontend; ce n’est pas inclus dans la V1 locale.
4. **Développer la V2** : enrichir le modèle avec les segments par arrêt et les arrêts GTFS, puis ajouter la vue thermomètre ou cartographique lorsque la qualité des identifiants et observations le permet.
