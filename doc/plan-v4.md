# Plan de la V4 — carte de la course

Ce plan se suit étape par étape. Chaque étape est **petite, testable et commitable seule**. Les décisions marquées **(à valider)** sont à confirmer avant de coder l’étape concernée ; celles qui engagent des services tiers (tuiles, licences, données personnelles) relèvent du responsable du projet.

## 0. Avant de commencer

**Prérequis** : V3 livrée ([`plan-v3.md`](plan-v3.md)) : la carte affiche le même déroulé arrêt par arrêt, sur fond plan ou satellite.

**À lire d’abord** : [`ROADMAP.md`](../ROADMAP.md), section « V4 » (décision du 02/12/2026 : **pas de suivi en direct**, la carte montre une course passée) ; [`doc/api-donnees-grand-lyon.md`](api-donnees-grand-lyon.md), sections 4 (WFS, tracés) et 6 (GTFS enrichi de bus-tracker.fr).

**Vérification** : `make test` et `make frontend-check` à la fin de chaque étape.

**Règles** : français partout ; README dans le même commit que le code ; tests sans réseau ni données réelles ; le tracé sert **à l’affichage seulement**, jamais aux mesures.

## 1. Objectif et périmètre

**Objectif** : dans la vue d’une course (V3), un onglet « Carte » montre son parcours, chaque tronçon coloré par sa dérive, les arrêts en pastilles colorées par leur retard, sur fond plan ou satellite.

**Hors périmètre** : véhicules en mouvement, carte de toute une ligne ou du réseau, calculs sur le tracé.

## 2. Décisions

1. **Tracé** (qualité vérifiée le 08/12/2026, voir `doc/api-donnees-grand-lyon.md`, section 6 : arrêts à 2–4 m de leur tracé en médiane, toujours dans l’ordre ; version alignée sur l’officielle en moins d’un jour) : `shapes.txt` du GTFS enrichi de bus-tracker.fr (`https://gtfs.bus-tracker.fr/tcl.zip`, mêmes `trip_id` que le GTFS officiel, un tracé par course calculé sur OpenStreetMap). Service tiers sans engagement : **archivé par version**, comme le GTFS officiel. Repli : WFS Grand Lyon (tracé par ligne et sens, tous les tracés en une requête avec `count=2000`), **archivé à chaque mise à jour** (au moins hebdomadaire, sans historique côté portail ; URL du bouton GeoJSON du portail, `SRSNAME=EPSG:4326&sortBy=gid`, environ 22 Mo pour les bus, voir `doc/api-donnees-grand-lyon.md`, section 4), puis segments droits entre arrêts.
2. **Attribution** : « © contributeurs OpenStreetMap » (ODbL) pour le tracé et le fond plan, mention IGN pour le satellite, visibles en permanence sur la carte.
3. **Bibliothèque** **(à valider)** : Leaflet (léger, tuiles raster, licence BSD-2-Clause) recommandé ; MapLibre GL si l’on veut des tuiles vectorielles. Chargée côté client uniquement (`next/dynamic`, `ssr: false`), seulement à l’ouverture de l’onglet.
4. **Fonds de carte** **(à valider par le responsable)** :
   - plan : tuiles OpenStreetMap, dont la politique d’usage interdit un usage intensif ; pour un site public, un fournisseur dédié ou un serveur de tuiles est plus sûr ;
   - satellite : orthophotographies IGN (Géoplateforme, WMTS ouvert, sans clé) ;
   - URL et attribution configurables (`NEXT_PUBLIC_MAP_TILES_PLAN`, `NEXT_PUBLIC_MAP_TILES_SATELLITE`).
5. **Données personnelles** : les tuiles sont demandées par le navigateur de chaque visiteur au fournisseur, qui reçoit son adresse IP. À mentionner dans les informations du site, ou à éviter par un relais de tuiles côté serveur ; décision du responsable du projet.

## 3. Étapes

### Étape 1 — Archive du GTFS enrichi

**Archivage fait le 08/12/2026, avant le reste de la V4** (aucune source ne garde d’historique) : `make shapes-archive`, timer quotidien `tcl-shapes-archive.timer`, GTFS enrichi et cinq couches WFS, une copie par version (voir README). Reste pour cette étape : l’import en base (étape 2) et le choix de la version d’après la date de service. La couverture est affichée au journal plutôt que bloquante : une version qui couvre mal le GTFS officiel en vigueur reste utile pour sa propre période.

Texte d’origine :

Commande `make gtfs-shapes-refresh` sur le modèle de `scripts/gtfs_versions.py` : télécharge le GTFS enrichi, vérifie que ses `trip_id` couvrent ceux de la version officielle en vigueur (taux affiché, refus sous 99 %), l’archive avec son empreinte et sa date ; ne garde de l’archive que `shapes.txt` et `trips.txt` (`trip_id` → `shape_id`). Lancée après chaque nouvelle version officielle (`make update` ou timer).

**Acceptation** : tests sur une archive construite dans le test (couverture suffisante, insuffisante, archive corrompue) ; `make gtfs-shapes-refresh` sur le serveur, taux de couverture noté dans le README.

### Étape 2 — Tracés en base

Tables `shapes (gtfs_version, shape_id, coordinates JSONB)` et `trip_shapes (gtfs_version, trip_id, shape_id)`, remplies à l’import d’une version ; tracé simplifié à l’import (Douglas-Peucker, tolérance d’environ 5 m) pour alléger les réponses **(tolérance à valider sur une ligne sinueuse)**.

**Acceptation** : tests d’import et de simplification ; volume en base noté dans le README.

### Étape 3 — Découpage par arrêt

Projeter chaque arrêt de la course sur son tracé, dans l’ordre (point du tracé le plus proche, en avançant le long du tracé pour gérer les boucles), et découper le tracé en tronçons entre arrêts successifs. En Python à l’import (résultat stocké) ou dans la route API **(à valider)**. Repli : segment droit pour un arrêt à plus de 100 m du tracé.

**Acceptation** : tests sur une ligne droite, une boucle, un arrêt hors tracé.

### Étape 4 — Route `/api/trips/shape`

Paramètres `line`, `date`, `trip` ; version du tracé choisie d’après la date de service ; renvoie les tronçons (coordonnées) et les arrêts (position, nom) ; 404 sans tracé (le frontend se replie sur les segments droits entre arrêts de `/api/trips/stops`).

**Acceptation** : `make frontend-check` ; réponse vérifiée sur la base locale avec un tracé de test.

### Étape 5 — Composant carte

- Onglets « Arrêts » / « Carte » dans la vue d’une course du panneau (`TripView`, V3) ; la carte n’est chargée qu’au premier clic sur l’onglet.
- Tronçons colorés par la dérive (mêmes seuils que la V3), arrêts en pastilles colorées par le retard, nom et retard au survol ou au toucher ; vue cadrée sur la course.
- Sélecteur plan / satellite, attributions visibles, zoom au clavier ; hauteur adaptée sur mobile.
- Accessibilité : la liste des arrêts (onglet « Arrêts ») reste l’alternative textuelle de la carte.

**Acceptation** : `make frontend-check` ; contrôle visuel sur ordinateur et mobile (course mesurée, course sans tracé, passage plan / satellite) ; poids ajouté au chargement initial de la page nul (bibliothèque chargée à la demande).

### Étape 6 — Repli WFS

Si la course n’a pas de tracé (version non archivée, course absente) : tracé du WFS Grand Lyon choisi par `ligne` et `sens` puis par proximité des arrêts. Préalable : vérifier la correspondance des codes `ligne` du WFS avec ceux du GTFS (`3085`, `BRMC`) et la signification de `type_trace`.

**Acceptation** : tests sur des réponses WFS au format réel ; part des courses affichées avec le repli, notée dans le README.

### Étape 7 — Documentation

README (sources du tracé, attributions, fonds de carte et leur configuration, volumétrie), ROADMAP (V4 livrée), `doc/api-donnees-grand-lyon.md` si le format réel diffère de ce qui est décrit.

## 4. Points ouverts

- **Tuiles pour un site public** : fournisseur, quotas, coût éventuel (décision 4).
- **Conditions d’utilisation de bus-tracker.fr** : seule l’attribution OpenStreetMap est publiée (`attributions.txt`) ; à confirmer auprès de l’éditeur avant un affichage public.
- **Durée de vie de bus-tracker.fr** : si le service disparaît, les versions archivées restent utilisables ; les nouvelles versions passeraient par le repli WFS.
- **Tronçons déviés** : la V2 voit les positions hors itinéraire ; les afficher sur la carte demanderait de garder les positions d’une course (aujourd’hui seulement datées aux arrêts).
