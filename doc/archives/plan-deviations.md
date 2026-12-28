# Plan — tronçons déviés sur la carte d’une course

**Livré le 22/12/2026**, recalcul depuis le 04/12/2026 terminé le 28/12/2026 : 20 280 courses avec écart du 07 au 27/12, 457 Ko par jour en base (~165 Mo par an).

Ce plan se suit étape par étape ; chaque étape est petite, testable et commitable seule. Les valeurs marquées **(à valider)** se fixent sur les chiffres de l’étape 1, avant de coder les étapes suivantes.

## 0. Avant de commencer

**Prérequis** : V4 livrée ([`plan-v4.md`](plan-v4.md)) : onglet « Carte » d’une course, tracé WFS par motif (`pattern_shapes`).

**À lire d’abord** : `doc/calculs.md`, « Départ et arrivée mesurés par la position des véhicules » et « Retards à chaque arrêt (V3) » ; `scripts/aggregation/positions.py` (`locate_track`, `measured_stop_delays`, `measure_service_date`) ; `doc/site.md`, « Carte ».

**Vérification** : `make test` et `make frontend-check` à la fin de chaque étape.

**Règles** : français partout ; documentation et ligne de `CHANGELOG.md` dans le même commit que le code ; tests sans réseau ni `data/`, relevés au format réel (`vehicle_activities`) ; **la déviation sert à l’affichage seulement** : aucun retard, aucune statistique, aucun arrêt « non desservi » n’en dépend.

## 1. Objectif et périmètre

**Objectif** : sur la carte d’une course suivie par GPS, montrer où le véhicule a quitté son itinéraire : tronçons prévus non suivis en pointillés, trajet relevé par GPS par-dessus ; dans la liste des arrêts, une ligne « Trajet relevé par GPS, différent du tracé officiel entre X et Y ».

**Pourquoi cette approche** : le tracé officiel reste la référence (propre, léger) ; le GPS ne sert qu’à repérer les portions quittées et à en garder quelques points. Stockage : uniquement pour les courses déviées, quelques dizaines de points chacune, contre 30 à 60 Mo par jour pour garder toutes les traces.

**Hors périmètre** : marquer les arrêts sautés comme non desservis (ROADMAP, « Gestion des déviations », point 1 : à reprendre ensuite sur ces détections), choix du tracé de travaux selon les alertes, métro et funiculaires (pas de positions), courses sans GPS.

## 2. Définition d’une déviation

Calculée sur la partie desservie d’une **course de bus** suivie par GPS, par rapport au **tracé WFS rapproché de la course** (`match_pattern`, le même que sur la carte), dans `positions.detect_detours` :

1. Relevé **hors parcours** : à plus de 150 m du tracé (`SEARCH_RADIUS_M`). Les autres sont situés le long du tracé sans reculer de plus de 50 m (`DETOUR_BACKTRACK_M`) ; un relevé près d’une partie déjà parcourue (boucle) n’est ni hors parcours ni repère.
2. **Déviation** : au moins `DETOUR_MIN_POINTS` = 2 relevés hors parcours consécutifs, encadrés par un relevé situé avant et un après, dans la partie desservie (une suite au début ou à la fin de la trace est une attente ou un dépôt).
3. **Tronçons déviés** : du dernier arrêt avant le relevé situé avant (`from`) au premier arrêt après le relevé situé après (`to`) ; deux déviations qui se touchent sont fusionnées.
4. **Points gardés** : du relevé situé avant au relevé situé après, en `[longitude, latitude]` au millionième de degré.
5. **Pas de détection** hors bus (un tram ou un train ne quitte pas ses voies ; le tracé grossier de Rhônexpress faisait 100 % de fausses déviations), sans tracé WFS convenable, ou si un arrêt de la course n’a pas de coordonnées.

**Référence écartée** : segments droits entre arrêts (premier essai de l’étape 1) : 25 % des courses suivies marquées déviées le 09/12/2026, trams T3, T5, T7, navette fluviale et lignes express en tête (courbes entre arrêts éloignés).

## 3. Étapes

### Étape 1 — Détection et mesure sur données réelles (avant tout stockage)

**Fichiers** : `scripts/aggregation/positions.py` (`detect_detours`, `trip_projection`, `measure_service_date`), `scripts/diagnose_detours.py` et cible `make diagnose-detours` (`DIAGNOSE_DETOURS_ARGS`), `tests/test_detours.py`.

**Interfaces produites** :

- `detect_detours(track, stop_ids, coordinates, first, last, projection) -> list[dict]` : `[{"from": rang, "to": rang, "points": [[lon, lat], ...]}]` ; `projection` : `Projection` de `match_pattern` (une position par arrêt de `stop_ids`).
- `trip_projection(gtfs, schedule, stop_ids, coordinates, shapes_by_line, cache) -> Projection | None` : bus seulement, mise en cache par ligne et suite d’arrêts.
- `measure_service_date(tracks, gtfs, service_date, shapes_by_line=None)` : `result["detours"]` (liste vide sans détection), compteur `courses_deviees` ; sans `shapes_by_line`, aucune détection (le calcul journalier reste inchangé jusqu’à l’étape 2).

**Tests** (`tests/test_detours.py`, relevés toutes les 30 s, tracés `Shape` construits) : déviation encadrée ; **crochet du tracé entre deux arrêts suivi par le véhicule : pas de déviation** ; véhicule resté sur la droite d’un tracé courbe : déviation ; relevé isolé ; suites non encadrées (début, fin) ; relevé sur une partie déjà parcourue ; déviations voisines fusionnées ; partie desservie seulement ; tram, sans tracé, tracé trop éloigné : aucune détection.

**Diagnostic** (`make diagnose-detours DIAGNOSE_DETOURS_ARGS="--date-from AAAA-MM-JJ [--date-to …] [--lines 115] [--geojson f.geojson]"`) : pour chaque date, GTFS et tracés en vigueur, positions (`load_vehicle_tracks`), puis `measure_service_date` ; affiche les courses suivies et déviées par ligne, avec la présence d’un tracé de travaux (`TVX`), puis les tronçons les plus souvent déviés (noms d’arrêts) ; `--geojson` écrit les traces des déviations pour les regarder sur une carte.

**Acceptation** : la 115 déviée au même endroit sur la plupart de ses courses ; peu de déviations sur les lignes sans alerte ; décision sur la référence du parcours et les seuils.

**Fait le 22/12/2026** (copie locale : positions du 04 au 20/12, sans le 05 ni le 06 ; GTFS des 04, 08 et 10/12 ; tracés bus des 17 et 19/12, les plus anciens servant avant le 17/12) :

- **Segments droits entre arrêts, écartés** : 25 % des courses suivies « déviées » le 09/12, trams T3, T5, T7, navette fluviale, Rhônexpress et lignes express en tête.
- **Tracé WFS, bus seulement, retenu** : 13 341 courses déviées sur 164 582 suivies (8,1 %), stable de 5 % à 10 % selon les jours ; 16 % sur les 21 lignes qui ont un tracé de travaux, 6 % sur les autres. Seuil peu sensible : de 50 à 150 m du tracé, 23 % à 21 % des détections par segments droits restent.
- **115** : Pont de La Mulatière ↔ Gare d’Oullins sur environ 150 courses par jour du 04 au 11/12, plus aucune à partir du 12/12 : fin de la seconde alerte « Déviée deux sens » (01/12 → 12/12, 02:30) ; La Mouche ↔ La Maillette ensuite (déviation longue, 16/11 → 01/03). La détection suit les alertes jour par jour.
- Le 09/12, sur les 23 lignes les plus déviées, 12 ont une alerte « Déviée » ou « Arrêt … reporté » (115, C8, 117, C16, 60, 93, 52, 36, 85, C12, 63). Sans alerte, deux familles : **écart large et variable** (87 et 54 entre Gare de Vénissieux et Coblod - Rosenberg, environ 395 m ; 151, environ 290 m), proche des déviations annoncées ; **écart modéré et constant** (C25 à Saint-Priest, 205 à 210 m, 80 % des courses sur 14 jours ; 88, environ 180 m ; 125, environ 225 m), plutôt un tracé WFS qui suit une autre rue que le bus. Dans les deux cas, le bus ne passe pas où la carte le dessine.
- Flux SIRI Lite *Estimated Timetables* et *Situation Exchange*, NeTEx : aucune information de lieu sur les déviations (`doc/api-donnees-grand-lyon.md`, section 5).

**Décision du 22/12/2026** : libellé neutre sur le site, « Trajet relevé par GPS, différent du tracé officiel », plutôt que « Déviée », puisqu’un écart peut venir d’un tracé WFS inexact. Contrôle visuel de C25, 88 et 87 sur la trace (`--geojson`) facultatif.

### Étape 2 — Calcul journalier et base

**Fichiers** : `pipeline.py` et `aggregate_tcl_passages.py` (tracés en vigueur chargés pour chaque date, `pattern_shapes.shapes_version` + `load_shapes`, dossier `--shapes-dir`, défaut `TCL_DATA_DIR/shapes` ; absent : avertissement, pas de détection), `journeys.py` (`stop_delays_record`, `attach_stop_delays`), `reporting.py`, `scripts/import_to_db.py`, `postgres/init.sql`, tests d’agrégation et d’import ; `doc/calculs.md`, `doc/exploitation.md`, `CHANGELOG.md` (Calculs).

**Interfaces** :
- `measure_service_date(…, shapes_by_line)` appelé avec les tracés de la date (environ 5 s de chargement par version, rapprochement mis en cache par motif).
- `stop_delays_record(source, stops, delays, detours=None)` : ajoute `"detours"` (liste, vide si aucune) ; `attach_stop_delays` le passe seulement pour la source `mesure` (une course `estimation` n’a pas de trace exploitable).
- Base : colonne `trip_stop_delays.detours JSONB` (NULL : aucune), migration `ALTER TABLE … ADD COLUMN IF NOT EXISTS` dans `pending_schema_migrations` (détectée par `trip_stop_delays.detours` absente de `columns`) ; `_validate_stop_delays` vérifie `from < to`, rangs dans la course, au moins 2 points valides.
- Journal : « Déviations : N course(s) déviée(s) sur M suivie(s) par GPS ».

**Tests** : fiche d’une course déviée → `stop_delays.detours` rempli ; course `estimation` → pas de `detours` ; import : colonne écrite, NULL sans déviation, refus d’un rang hors de la course ; migration présente une seule fois ; fiches et grille inchangées (`UnchangedJourneysTests`).

**Acceptation** : `make test` ; recalcul d’une journée sur le serveur (`make pipeline AGGREGATE_ARGS="--service-date …"`) et volume de la colonne noté dans `doc/exploitation.md` ; journées depuis le 04/12/2026 (début des positions) : `--service-date-from … --service-date-to …` en tâche de fond.

**Code fait le 22/12/2026** : colonne `trip_stop_delays.detours` (migration par `make db-migrate`), `--shapes-dir` du calcul journalier (`deployment/run.sh`), `stop_delays.detours` pour la source `mesure` ; détail dans `doc/calculs.md`, « Écart au tracé officiel ». Volume estimé sur la copie locale : 93 à 284 Ko de JSON par jour (5 points par écart en médiane, 84 au plus). **Recalcul fait sur le serveur**, vérifié le 28/12/2026 sur les journées du 04 au 27/12 : 6 à 11 % des courses suivies par GPS ont un écart, 144 à 609 Ko par jour depuis le 09/12 (370 Ko en moyenne). Aucune course suivie les 05 et 06/12 : collecte des positions arrêtée du 05/12 00:36 au 07/12 13:13 UTC par un refus HTTP 401 isolé (corrigé depuis), journées non récupérables.

### Étape 3 — Affichage

**Fait le 22/12/2026** : `toDetours` (`lib/tripStops.ts`), `detours` dans `/api/trips/stops` (lu sur le premier arrêt seulement) ; `tripMapData(…, detours)` renvoie les traces dans une collection à part (`detours`) plutôt qu'avec `properties.detour` dans les tronçons : couche MapLibre sans filtre ; mention sous la carte complétée (pointillés gris) ; ligne violette dans la liste des arrêts.

**Complément du 22/12/2026** (contrôle en production, 125 du 10/12 entre Kimmerling – Genêts et Monge) : un écart qui ne remplace que des lignes droites (tracé WFS qui ne passe pas par les arrêts) n'est pas un écart ; sa trace GPS remplace ces lignes, qui traversaient les immeubles (`splitDetours`, `lib/tripShape.ts`). Tracé chargé par `TripView` (`useTripShape`) pour trier les écarts de la liste.

**Positions en points** (22/12/2026) : chaque position GPS d'une trace est marquée d'un point, le trait entre deux positions (30 s) coupant les virages. **Recalage sur les rues (map matching, OSRM) écarté** par le responsable du projet : il resterait une approximation, présentée de façon plus crédible.

**Fichiers** : `frontend/src/app/api/trips/stops/route.ts`, `frontend/src/types.ts`, `lib/tripShape.ts` (+ tests), `components/TripMap.tsx`, `components/TripView.tsx` ; `doc/site.md`, `CHANGELOG.md` (Site).

**Interfaces** :
- `types.ts` : `interface TripDetour { from: number; to: number; points: [number, number][] }` ; `TripStopsResponse.detours: TripDetour[]` (vide sans déviation).
- `/api/trips/stops` : lit `detours` avec la course, validé par `toDetours(value: unknown, stopCount: number): TripDetour[]` dans `lib/tripStops.ts` (déviation mal formée écartée seule, jamais d’erreur).
- `tripMapData(stops, shape, segments, range, detours)` : tronçons `from..to-1` en pointillés couleur `is-unserved` ; une ligne par déviation, trait plein violet (`DETOUR_COLOR = '#7c3aed'`), `properties.detour = true`, couche au-dessus des tronçons.
- `TripMap` : mention sous la carte quand un écart existe : « Trajet relevé par GPS, différent du tracé officiel (une position toutes les 30 s environ, tracé approximatif) ».
- `TripView`, onglet « Arrêts » : une ligne « Trajet relevé par GPS, différent du tracé officiel entre {arrêt from} et {arrêt to} » par écart, alternative textuelle de la carte.

**Tests** (`node --test`) : `toDetours` écarte rang hors course, `from ≥ to`, points invalides ; `tripMapData` passe en pointillés exactement les tronçons déviés et ajoute une ligne par déviation ; sans déviation, sortie identique à aujourd’hui.

**Acceptation** : `make frontend-check` ; contrôle visuel en production sur une course de la 115 (ordinateur et mobile) par le responsable du projet.

### Étape 4 — Clôture

`ROADMAP.md` : V4, tronçons déviés livrés ; « Gestion des déviations », point 1 : les arrêts sautés en milieu de ligne peuvent partir de ces détections. Plan déplacé dans `doc/archives/`.

## 4. Points d’attention pour la relecture

- **Boucles et lignes qui repassent au même endroit** : un relevé situé sur un segment ultérieur par erreur ne doit pas fabriquer une déviation (tester une boucle de terminus).
- **Véhicule publié sous la course suivante** (relais, demi-tour) : relevés après la fin de la partie desservie ignorés.
- **Trous de relevés** : deux relevés hors parcours séparés de plus de `MAX_GAP` (3 min) restent une même déviation s’ils sont encadrés ; les points sont reliés en ligne droite, d’où la mention « approximatif ».
- **Arrêt sans coordonnées** dans la partie déviée : rangs `from`/`to` toujours dans la liste complète des arrêts.
- **Recalcul** : une journée recalculée remplace ses déviations avec `trip_stop_delays` (même transaction).
