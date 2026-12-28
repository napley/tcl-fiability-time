# Plan de la V4 — carte de la course

**V4 livrée le 21/12/2026.**

Ce plan se suit étape par étape. Chaque étape est **petite, testable et commitable seule**. Les décisions marquées **(à valider)** sont à confirmer avant de coder l’étape concernée ; celles qui engagent des services tiers (tuiles, licences, données personnelles) relèvent du responsable du projet.

Révisé le 08/12/2026 : **source unique, le WFS Grand Lyon** (données officielles, licence ouverte). Les données de bus-tracker.fr ne sont pas utilisées ; seule sa démarche (un tracé par course, rattaché à la suite de ses arrêts) inspire le rapprochement de l’étape 3.

## 0. Avant de commencer

**Prérequis** : V3 livrée ([`plan-v3.md`](plan-v3.md)) : la carte est un onglet de la vue d’une course.

**À lire d’abord** : [`ROADMAP.md`](historique-roadmap.md), section « V4 » (décision du 02/12/2026 : **pas de suivi en direct**, la carte montre une course passée) ; [`doc/api-donnees-grand-lyon.md`](../api-donnees-grand-lyon.md), section 4 (couches WFS, URL, pièges) ; README, `make shapes-archive`.

**Vérification** : `make test` et `make frontend-check` à la fin de chaque étape.

**Règles** : français partout ; documentation (README et `doc/`) dans le même commit que le code ; tests sans réseau, au format réel des réponses WFS ; le tracé sert **à l’affichage seulement**, jamais aux mesures.

## 1. Objectif et périmètre

**Objectif** : dans la vue d’une course (V3), un onglet « Carte » montre son parcours, chaque tronçon coloré par sa dérive, les arrêts en pastilles colorées par leur retard, sur un fond plan (satellite reporté, voir § 4).

**Hors périmètre** : véhicules en mouvement, carte de toute une ligne ou du réseau, calculs sur le tracé.

## 2. Ce que fournit le WFS, et ce qui manque

- Cinq couches (bus, tram, métro-funiculaire, navette fluviale, Rhônexpress), **archivées chaque jour depuis le 08/12/2026** quand elles changent (`make shapes-archive`, `TCL_DATA_DIR/shapes/`). Le WFS n’a pas d’historique : les journées antérieures s’afficheront sur la première version archivée.
- Un tracé par **variante et sens** d’une ligne (`ligne`, `code_trace`, `sens`, `type_trace`), géométrie `MultiLineString`, coordonnées en longitude, latitude.
- **Rien ne relie un tracé à une course** : `origine` et `destination` n’utilisent pas les identifiants d’arrêts du GTFS ; une ligne a plusieurs variantes (branches, services partiels), et des tracés de travaux publiés en même temps que les tracés normaux (4 sur 18 en tram le 08/12/2026). C’est l’objet des étapes 2 et 3.

## 3. Étapes

### Étape 1 — Archive (faite le 08/12/2026)

`scripts/shapes_archive.py`, timer `tcl-shapes-archive.timer` (07h30) : une copie compressée de chaque couche par version, empreinte sans les horodatages nocturnes, réponses tronquées refusées. Version en vigueur pour une date de service (fait le 21/12/2026) : `version_for_date`, la dernière archivée ce jour-là ou avant, ou la première pour les dates antérieures au 08/12/2026.

### Étape 2 — Mesurer la qualité du rapprochement (avant tout code de production)

Script d’analyse `scripts/diagnose_shapes.py` (`make diagnose-shapes`) : pour chaque **motif de course** d’une ligne (suite distincte d’arrêts dans le GTFS en vigueur), appliquer le rapprochement de l’étape 3 et mesurer :

- la distance de chaque arrêt au tracé retenu (médiane, P95, maximum) ;
- le respect de l’ordre des arrêts le long du tracé ;
- l’écart avec le second meilleur tracé (rapprochement ambigu ?) ;
- la part des motifs sans tracé convenable (seuils de l’étape 3).

Sur T1, T4, C1, C13, 38, 86, 115, puis sur toutes les lignes. **Repère** : un tracé calculé course par course place les arrêts à 2–4 m en médiane, toujours dans l’ordre (mesure du 08/12/2026 sur des tracés de bus-tracker.fr, à titre de comparaison seulement).

**Acceptation** : chiffres notés dans ce plan (étape 3) ; décision de continuer (ou d’ajuster les seuils) prise sur ces chiffres.

**Fait le 08/12/2026** : `make diagnose-shapes`, algorithme dans `scripts/shape_matching.py` (déjà celui de l’étape 3). **97 % des courses** rapprochées sur tout le réseau, arrêts à 5 m du tracé en médiane (P95 21 m) sur 170 312 courses (GTFS du 01/12, WFS du 08/12, 12 s pour tout le réseau) : lignes régulières 97 %, scolaires JD 89 % ; métros, trams, Rhônexpress, 115, 86, C13 à 100 %, funiculaires à 33–37 m (stations au centre d’un bâtiment, tracés de 4 sommets) ; 4 % de choix ambigus entre deux parcours de longueurs différentes, 6 % sur un tracé de travaux. Restent sans tracé : TS et JD858 (absentes du WFS), la 106, deux variantes de la C1 par la Cité Internationale ; sur T4, les trois derniers arrêts vers IUT Feyssine sont hors du tracé WFS (prolongement absent du WFS). Seuils ajustés sur ces chiffres : médiane ≤ 40 m (funiculaires à 33–37 m), maximale ≤ 150 m (terminus en gare routière, Perrache à 102–111 m), jusqu’à 10 % d’arrêts hors du tracé (un détour ou un arrêt déplacé ne fait plus rejeter tout le parcours). **Décision : continuer avec le WFS.**

### Étape 3 — Rapprochement d’une course et d’un tracé

Un rapprochement par **motif de course** (et non par course : quelques centaines de motifs par ligne et par version au lieu de 22 000 courses par jour), refait pour chaque nouvelle version du GTFS ou du WFS :

1. **Assembler** chaque tracé : relier les parties de la `MultiLineString` bout à bout (une partie peut être à l’envers ; plus proche extrémité d’abord), en signalant les trous de plus de 50 m.
2. **Candidats** : les tracés dont `ligne` est le nom court de la ligne du GTFS (`route_short_name`) ; à défaut (lignes absentes du WFS), tous les tracés de la couche dont les extrémités sont à moins de 300 m des terminus du motif **(seuil à valider)**.
3. **Projection ordonnée** : projeter chaque arrêt sur le tracé **en avançant** (position le long du tracé jamais inférieure à celle de l’arrêt précédent), ce qui gère les boucles et choisit naturellement le bon sens ; un tracé qu’on ne peut parcourir dans l’ordre des arrêts est écarté.
4. **Score** : distance médiane des arrêts au tracé, pénalisée par la distance maximale et par la longueur de tracé hors des terminus du motif (une variante plus longue que la course ne doit pas l’emporter) ; `type_trace` = `TVX` (travaux) seulement si aucun tracé nominal ne convient **(à valider : ou selon la date de la course et les alertes travaux)**.
5. **Seuils** (fixés le 08/12/2026 d’après l’étape 2) : distance médiane ≤ 40 m, maximale ≤ 150 m, au plus 10 % d’arrêts hors du tracé, reliés localement par un segment droit ; sinon, **segments droits** entre tous les arrêts, signalés comme tels sur la carte.
6. **Découpage** : couper le tracé retenu aux positions projetées des arrêts, un tronçon par paire d’arrêts successifs.

**Acceptation** : tests sur des tracés construits au format réel : parties désordonnées ou inversées, boucle, deux variantes d’une même ligne (branche, service partiel), tracé de travaux, aucun tracé convenable (repli).

**Fait le 21/12/2026** : points 1 à 5 dans `scripts/shape_matching.py` depuis l’étape 2 ; découpage (point 6) par `cut_segments` : un tronçon par paire d’arrêts, de la projection d’un arrêt à celle du suivant (tronçons jointifs, sommets du tracé compris, sens inverse et boucles gérés), segment droit (`on_route` faux) pour un arrêt hors du tracé ou sans tracé retenu ; `to_lonlat` ramène les points en longitude, latitude.

### Étape 4 — Tracés en base

**Fait le 21/12/2026, conception simplifiée** : une seule table `pattern_shapes (stops_key, valid_from, line, gid, segments JSONB)`, sans copie brute des tracés ; motif = empreinte md5 de `trip_stop_delays.stop_ids` ; calcul par `scripts/pattern_shapes.py` après le calcul journalier (7 derniers jours, motifs absents seulement) et `make shapes-backfill` pour les journées passées ; détail dans `doc/calculs.md`, « Tracé d’une course (V4) ». Essai du 21/12/2026 sur les archives réelles (GTFS du 10/12, tracés en vigueur le 21/12), sans base : 2 362 motifs en 13 s (5 s de chargement des tracés), 6,7 Mo de JSON (2,9 Ko par motif, 13 Ko au plus), 279 000 points ; 497 motifs (21 %) en segments droits, soit 3 % des courses (diagnostic : 97 % des courses rapprochées, 98 % sur les lignes régulières, 77 % sur les scolaires JD). **Premier calcul sur le serveur** (21/12/2026, `make shapes-backfill` du 08 au 20/12) : 4 017 motifs écrits pour 13 journées, de 10 à 506 par journée (seuls les motifs nouveaux pour la version en vigueur), 2 à 4 % en segments droits, aucun hors GTFS ni sans coordonnées. Huit versions des tracés en 13 jours, réelles (entre les 17 et 19/12 : 204 tracés bus retirés, 2 ajoutés, 11 géométries modifiées, avec le passage aux horaires des vacances) : environ 330 Mo par an avant compression. Prévu initialement :

Tables `line_shapes (wfs_version, gid, ligne, code_trace, sens, type_trace, coordinates JSONB)` et `pattern_shapes (gtfs_version, wfs_version, pattern_id, gid, score, segments JSONB)` remplies au premier besoin d’une version, tracé simplifié (Douglas-Peucker, environ 5 m) **(tolérance à valider sur une ligne sinueuse)** ; motif d’une course retrouvé par la suite de ses arrêts.

**Acceptation** : tests d’import et de simplification ; volume en base noté dans `doc/exploitation.md`.

### Étape 5 — Route `/api/trips/shape`

**Fait le 21/12/2026** : `frontend/src/app/api/trips/shape/route.ts` et `lib/tripShape.ts` (testé) ; les arrêts restent ceux de `/api/trips/stops`, la route ne renvoie que les tronçons et la nature du tracé. Réponse non vérifiée sur une base réelle (rien ne tourne en local) : à contrôler sur le serveur une fois `pattern_shapes` remplie. Prévu initialement :

Paramètres `line`, `date`, `trip` ; versions choisies d’après la date de service ; renvoie les tronçons (coordonnées), les arrêts et la nature du tracé (`wfs` ou `segments-droits`).

**Acceptation** : `make frontend-check` ; réponse vérifiée sur la base locale avec un tracé de test.

### Étape 6 — Composant carte

**Fait le 21/12/2026**, sans contrôle visuel (rien ne tourne en local) : `TripMap.tsx`, MapLibre GL 6.23.0, onglets « Arrêts » / « Carte » ; écarts au plan : pas de sélecteur de fond (satellite reporté), style OpenFreeMap fixé dans le code plutôt que par `NEXT_PUBLIC_MAP_STYLE_URL` (variable lue à la construction de l’image, inutile tant qu’un seul fond existe), worker servi par `/api/map-worker`, repli en lignes droites tant que le tracé n’est pas calculé. Détail dans `doc/site.md`, « Carte ». Prévu initialement :

- Onglets « Arrêts » / « Carte » dans la vue d’une course (`TripView`, V3) ; carte chargée au premier clic sur l’onglet (`next/dynamic`, `ssr: false`).
- Tronçons colorés par la dérive (seuils de la V3), arrêts colorés par le retard, nom et retard au survol ou au toucher ; vue cadrée sur la course ; mention « tracé approximatif » pour les segments droits.
- Attributions visibles en permanence, mention du fournisseur des fonds (adresse IP, § 4), zoom au clavier ; hauteur adaptée sur mobile.
- La liste des arrêts reste l’alternative textuelle de la carte.

**Acceptation** : `make frontend-check` ; contrôle visuel sur ordinateur et mobile (tracé WFS, segments droits) ; rien ajouté au chargement initial de la page.

### Étape 7 — Documentation

Documentation : `doc/calculs.md` (rapprochement), `doc/site.md` et `doc/exploitation.md` (fonds de carte et leur configuration, attributions, volumétrie), ROADMAP (V4 livrée).

## 4. Décisions

1. **Bibliothèque** (décidé le 21/12/2026) : **MapLibre GL** (licence BSD-3-Clause), comme bus-tracker.fr ; tuiles vectorielles nettes à tout zoom ; son poids (environ 250 Ko compressé) ne pèse pas, la carte n’étant chargée qu’au clic sur l’onglet.
2. **Fond de carte** (décidé le 21/12/2026) : **plan seul, OpenFreeMap** (style Liberty ; gratuit, sans clé ni limite de vues, sans garantie de service ; attribution « © OpenMapTiles © OpenStreetMap » obligatoire), URL du style configurable (`NEXT_PUBLIC_MAP_STYLE_URL`) pour changer de fournisseur sans code. **Satellite reporté** (pas primordial) : orthophotographies IGN en tuiles raster, possibles plus tard avec MapLibre.
3. **Données personnelles** (décidé le 21/12/2026) : les tuiles sont demandées par le navigateur de chaque visiteur, qui transmet son adresse IP au fournisseur : **mention près de la carte**, pas de relais par le serveur.
4. **Licence des tracés WFS** (vérifiée le 21/12/2026 sur le miroir data.gouv.fr, le portail Grand Lyon étant rendu en JavaScript) : jeux « Lignes de bus / de tramway / de métro et funiculaire du réseau Transports en Commun Lyonnais », **Licence Ouverte v2.0** (Etalab), producteur SYTRAL Mobilités ; mention à afficher sous la carte : « Tracés : SYTRAL Mobilités (Licence Ouverte) ». À confirmer sur la fiche du portail avant la livraison.

## 5. Points ouverts

- **Journées antérieures au 08/12/2026** : affichées sur la première version archivée, sans garantie que le tracé était le même.
- **Lignes sans tracé** (scolaires `JD` par exemple) : à chiffrer à l’étape 2 ; repli sur segments droits.
- **Tronçons déviés** : la V2 voit les positions hors itinéraire ; les afficher demanderait de garder les positions d’une course (aujourd’hui seulement datées aux arrêts).
