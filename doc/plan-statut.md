# Plan — bloc « Statut » des tâches qui produisent les données du site

Rédigé le 15/12/2026, fait le 15/12/2026. Complète l'encart « Les données du projet » (README, « Frontend ») et remplace, pour le public, la « page d'état en lecture seule » de la ROADMAP (étape 11).

## 1. Intention

Le lecteur du site (et le mainteneur, sans SSH ni `journalctl`) doit voir d'un coup d'œil que les données sont vivantes : quand chaque tâche qui produit les données publiques a réussi pour la dernière fois, et quand elle repassera. Aujourd'hui, l'encart montre l'heure du dernier calcul, mais rien sur la collecte en cours ni sur la prochaine exécution, et un calcul en échec ne se voit que par l'absence de la journée.

## 2. Ce qui est décidé (avec l'utilisateur, 15/12/2026)

- **Un bloc « Statut » à part**, dans le style de l'encart « Les données du projet » (panneau teinté, coins arrondis, titres en petites capitales : `.project-info-*` de `globals.css`), pas une ligne de cet encart.
- **Trois tâches seulement**, celles qui produisent les données publiques :

  | Tâche | Unité | Rythme |
  |---|---|---|
  | Collecte des annonces (passages et alertes), affichée « Horaires temps réel aux arrêts » | `tcl-collect` | en continu, toutes les 2 min |
  | Collecte des positions GPS | `tcl-collect-vehicles` | en continu, toutes les 30 s |
  | Calcul de la veille | `tcl-aggregate` | 05h30, seconde tentative à 12h00 |

- **Hors périmètre** : sauvegarde, mise à jour par tag, archive des tracés, recalcul `pipeline-background`.
- **Pour chaque tâche** : dernière réussite et prochaine exécution. Un échec s'affiche **sans aucun détail** : seulement l'état (« en échec ») et ce qui vient ensuite (« nouvel essai à 12h00 »). Jamais de message d'erreur, de code, de journal, de chemin ni de nom d'unité (règle « dépôt public » d'`AGENTS.md`).

## 3. Contraintes

- **La collecte ne doit jamais dépendre de la base** : une base arrêtée, lente ou sans la nouvelle table ne doit ni arrêter, ni retarder, ni faire échouer une capture.
- **Unités stables** (`AGENTS.md`) : ne modifier aucune unité de `deployment/` ; tout passe par le code des scripts (les collecteurs ont déjà, comme l'agrégation, l'accès réseau local et le dépôt en lecture, donc le `.env` lu par `database_config()`). Une modification d'unité demanderait `sudo make install-units` et bloquerait le déploiement automatique.
- **Migrations** : comme pour `planned_offer`, ajouter `task_runs` à `postgres/init.sql` (base neuve), à la liste `table_name IN (…)` de `SCHEMA_STATE_QUERY` et à `pending_schema_migrations` de `scripts/import_to_db.py` (`CREATE TABLE IF NOT EXISTS`). `deployment/update.sh` lance `make db-migrate` quand `scripts/import_to_db.py` ou `postgres/` change, avant de redémarrer la collecte : ce sera le cas au déploiement.
- **Rien ne tourne en local** pendant le développement : vérification par `make test` et `make frontend-check` ; rendu contrôlé en production après déploiement.
- Tests au format réel, isolation (`AGENTS.md`) ; README et CHANGELOG (rubrique Site) dans le même changement.

## 4. Conception

### Données : table `task_runs`

Une ligne par tâche (`task` : `collect`, `collect-vehicles`, `aggregate`), mise à jour en place :

| Colonne | Sens |
|---|---|
| `task` (clé) | identifiant de la tâche |
| `last_success_at` (timestamptz) | fin de la dernière exécution réussie |
| `last_attempt_at` (timestamptz) | début de la dernière tentative |
| `last_attempt_ok` (boolean, null pendant l'exécution) | résultat de la dernière tentative |

Pas d'historique : seul l'état courant sert au bloc.

### Écriture par les scripts

- **Module commun** `scripts/task_status.py` : `record(task, *, started=None, ok=None)` ouvre une connexion courte (`connect_timeout` de 2 s), fait un `INSERT … ON CONFLICT (task) DO UPDATE`, et **avale toute erreur** (pilote absent, base arrêtée, table absente) en écrivant au plus un avertissement par heure dans le journal.
- **Collecteurs** (`collect_tcl_passages.py`, `collect_vehicles` de `collect_vehicle_positions.py`) : après une capture des passages ou des positions écrite avec succès, enregistrer `last_success_at`. Les échecs isolés (marqueur `.error`, coupure nocturne de l'API vers 01h00, 401 passagers) et ceux du relevé des alertes **ne sont pas enregistrés** : pour une collecte, seul compte l'âge de la dernière réussite (section « Prochaine exécution »). Écriture **au plus une fois par minute** et **dans un thread à part** (comme l'archivage quotidien), pour ne jamais allonger un cycle.
- **Calcul** : seules les exécutions planifiées sont enregistrées, par une option `--record-task aggregate` ajoutée dans `deployment/run.sh` (service `aggregate` seulement) ; `make aggregate`, `make pipeline` et `pipeline-background` passent aussi par `--daily-import` mais n'écrivent rien. Au début d'un passage qui a des dates à calculer : `last_attempt_at = now`, `last_attempt_ok = null` ; à la fin, `ok = true` et `last_success_at` pour les codes 0 et 3 (`IMPORTED_WITH_WARNINGS_EXIT` : données publiées, passages tardifs écartés), `ok = false` pour toute autre sortie en erreur. Un passage sans rien à calculer (« Rien à rattraper », typiquement 12h00 après une réussite de 05h30) **ne touche pas la ligne** : « dernière réussite » reste l'heure du dernier vrai calcul. Un arrêt brutal (SIGTERM, coupure de courant) ne passe pas par `finally` et laisse `ok = null` : le site affiche « en cours » pendant 6 h après `last_attempt_at` (un rattrapage de plusieurs jours peut durer), puis « en échec ».

### Lecture : `/api/about`

Nouvelle route `GET /api/status` (une requête sur `task_runs`), réponse gardée **30 s** seulement : le cache de 5 min de `/api/about` rendrait les seuils de fraîcheur de la collecte inatteignables. Table absente ou base indisponible : `tasks` vaut `null` et le bloc dit « Statut indisponible pour le moment ». Le bloc ouvert se recharge chaque minute ; l'âge (« il y a N min ») est calculé par le navigateur à partir de `last_success_at`, pas de l'heure de la réponse.

### Prochaine exécution

Calculée côté site (`frontend/src/lib/taskStatus.ts`), heure de Paris :

- **Collectes** : « en continu, toutes les 2 min » / « toutes les 30 s ». La dernière réussite est enregistrée au plus une fois par minute : état **« en retard »** (orange) au-delà de 10 min pour les annonces et de 5 min pour les positions, **« interrompue »** (rouge) au-delà de 30 min (tolérance des refus HTTP 401 des collecteurs) ; sinon « il y a N min ».
- **Calcul** : la prochaine exécution utile. Après une réussite : « demain à 05h30 » (le passage de 12h00 ne fait rien). Après un échec de 05h30 : « en échec, nouvel essai à 12h00 » ; après un échec de 12h00 : « en échec, prochain essai demain à 05h30 ». Avant 05h30 sans calcul du jour : « aujourd'hui à 05h30 ».
- Les horaires et intervalles sont recopiés dans `taskStatus.ts` ; **un test Python** (`tests/test_deployment.py`) vérifie qu'ils restent identiques à `deployment/tcl-aggregate.timer` et aux `--interval` de `deployment/run.sh`.

### Affichage

Bloc `<details>` replié, à part, juste au-dessus de « Les données du projet », titre « Statut : collecte et calcul ». Même panneau teinté ; une ligne par tâche, titre à gauche (au-dessus sur mobile), puis « dernière réussite » et « prochaine » ; une pastille d'état discrète (vert : à jour, orange : en retard, rouge : interrompue ou en échec, gris : en cours ou inconnu). Chargé à l'ouverture, puis rechargé chaque minute tant qu'il est ouvert.

## 5. Laissé au développeur

Libellés exacts, couleurs des pastilles (dans la palette du site), noms des composants, format de « il y a N min » au-delà d'une heure, factorisation des styles `.project-info-*` partagés par les deux blocs.

## 6. Critères d'acceptation

- Tests : écriture de `task_status` (succès, échec, base indisponible sans exception ni retard) ; collecteur qui continue de capturer base arrêtée ; calcul : codes 0 et 3 en réussite, autre code en échec, « Rien à rattraper » sans écriture, rien sans `--record-task` ; `--record-task` présent dans `run.sh aggregate` seulement ; cohérence des horaires avec les timers et `run.sh` ; prochaine exécution et états (avant 05h30, après une réussite, après un échec de 05h30 ou de 12h00, « en cours » puis « en échec » après 6 h, seuils de la collecte).
- `make test` et `make frontend-check` passent ; README (« Frontend », « Base de données », mention « la dernière capture n'est pas en base » à remplacer), ROADMAP (étapes 11 et 12) et CHANGELOG à jour.
- En production, après déploiement : les trois tâches à jour, la collecte « il y a moins de 2 min », le calcul à la bonne heure.
