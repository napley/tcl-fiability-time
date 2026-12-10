# AGENTS.md — Consignes pour les agents

Le fonctionnement complet du projet est décrit dans **[`README.md`](README.md)**, la référence unique : lisez-le avant de modifier le code. Les changements visibles des lecteurs du site sont datés dans [`CHANGELOG.md`](CHANGELOG.md). La suite du projet est dans [`ROADMAP.md`](ROADMAP.md) et le format réel des API dans [`doc/api-donnees-grand-lyon.md`](doc/api-donnees-grand-lyon.md).

## Pièges connus

- **`delaipassage` est un temps d’attente, pas un retard.** Un retard se calcule toujours en comparant `heurepassage` à l’horaire GTFS.
- **`type` = `T` est l’horaire théorique** (toujours égal au GTFS) : ne jamais l’utiliser comme estimation temps réel.
- **`id`** est l’arrêt du passage, **`idtarretdestination`** le terminus de la course.
- **Aucun identifiant de véhicule** dans les sources du pipeline (passages, alertes, GTFS) : ne pas en inventer. Seul le flux SIRI Lite *Vehicle Monitoring* (`TCL_VEHICLES_DIR`) en a un (`VehicleRef`), utilisé uniquement pour dater une arrivée sous la course suivante du même véhicule (`relayed_arrival`) ; un même véhicule y apparaît parfois sur deux courses consécutives (voir `doc/api-donnees-grand-lyon.md`, section 5).
- **Fenêtre du flux des passages** : environ 90 min de passages, mais seules les deux prochaines dessertes de chaque ligne à un arrêt sont estimées (`E`), le reste est théorique (`T`). Un flux vide alors que des courses sont prévues est une coupure (`flux_vide`), pas une fin de service.
- **Annonces incohérentes** : le flux publie parfois une course sous l’identifiant d’une autre course du même véhicule (avance apparente d’1 h ou plus). Les heures publiées sont conservées et la course marquée `is_suspect`, exclue des statistiques ; ne pas la réattribuer à une autre course.
- **Rapprochement GTFS par `trip_id` exact uniquement** : le dernier segment du `trip_id` (`00201010`) numérote une course dans chaque service et désigne des courses différentes d’un service à l’autre ; un repli sur ce suffixe a rattaché des passages à des courses prévues 12 h plus tôt.
- **Ne pas dater un passage par sa disparition du flux** : le flux retire un passage 2 à 7 min après son heure annoncée, quel que soit le véhicule. Les retards viennent des estimations `E` près des terminus ; ce sont des estimations, pas des mesures.
- **Journée de service** = date civile du départ prévu (00:00 → 23:59, heure de Paris) ; un horaire GTFS au-delà de 24:00 appartient au jour civil suivant.
- **Horodatages** : noms de fichiers en UTC, champs de l’API en heure de Paris sans fuseau.
- **GTFS** : chaque date de service utilise la version en vigueur ce jour-là (`scripts/gtfs_versions.py`), jamais « le » GTFS courant par défaut.
- **Coupures** : un trou entre captures n’est pas une ligne sans données, et inversement ; des intervalles qui se touchent forment un seul incident, avec la cause la plus grave (voir la section « Coupures de collecte » du README).
- **Alertes : `n` n’est pas un identifiant** (rang dans la réponse, change au fil de la journée) : identifier une alerte par `alert_key` (`scripts/alerts_loader.py`). L’API peut aussi renvoyer une réponse incomplète : l’agrégation fait l’union des relevés, ne jamais traiter l’absence d’une alerte dans un relevé comme sa fin.
- **Dates de l’API du frontend** : `/api/stats` renvoie `service_date` en horodatage (`2026-12-03T00:00:00.000Z`) ; le normaliser en `AAAA-MM-JJ` avant tout calcul de date (`withPlainServiceDates` dans `Dashboard.tsx`) ; calculs de dates dans `lib/period.ts`.
- **Services sous l’utilisateur `tcl`, jamais en root** : les unités de `deployment/` restent stables (utilisateur, protections, dossiers, horaires) et lancent `deployment/run.sh`, qui porte les réglages (intervalles, options) : un réglage se change dans `run.sh`, pas dans une unité. Seules la sauvegarde et la mise à jour ont `SupplementaryGroups=docker` (Docker équivaut à root) ; aucune règle sudoers ou polkit ne doit désigner un script du dépôt (`doc/plan-deploiement.md`, principes ; vérifié par `tests/test_deployment.py`).
- **Positions des véhicules hors de `TCL_DATA_DIR`** : le pipeline et l’audit des coupures parcourent tout ce dossier, archives comprises.

## Règles de travail

- **Tests** : `make test` doit passer ; ajoutez des tests pour tout changement de calcul, avec des données au format réel. Côté frontend : `make frontend-check`.
- **Isolation des tests** : ne lisez ni `data/` ni le `.env` réel (passez des dossiers temporaires, `--gtfs-dir`, et neutralisez `COLLECTION_PAUSE_UNTIL`).
- **Documentation** : mettez à jour le README dans le même changement que le code ; ne recréez pas de document parallèle qui le recopie.
- **CHANGELOG** : tout changement de calcul, d’affichage ou de collecte ajoute une ligne datée dans `CHANGELOG.md` (rubriques Calculs, Site, Collecte, Données), dans le même commit ; une ligne, avec un renvoi au README si besoin. Rien sur le serveur ni le déploiement (unités, droits, sauvegardes, mise à jour).
- **Secrets** : ne lisez, n’affichez ni ne commitez `.env`, `/etc/tcl-collect/credentials` ou des identifiants Grand Lyon.
- **Dépôt public** : ni chemin, ni nom de machine, ni adresse réseau, ni nom de domaine de l’installation dans le code, la doc ou les messages de commit : exemples neutres (`/srv/tcl/data`, `192.168.1.10`). Commits faits sous l’identité GitHub du projet (nom et adresse `@users.noreply.github.com` en `git config --local`), jamais sous une identité professionnelle ; pas de signature GPG ou SSH.
- **Lancement des scripts** : `aggregate_tcl_passages.py` ajoute la racine du projet au `sys.path` pour importer `scripts.aggregation` ; les autres scripts gardent un import de repli sans préfixe `scripts.`.
