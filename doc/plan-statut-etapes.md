# Bloc « Statut » — plan d'implémentation

> **Pour l'agent qui exécute** : suivre les tâches dans l'ordre, cases `- [ ]` à cocher. Conception et décisions : [`plan-statut.md`](plan-statut.md), à lire d'abord.

**Objectif** : un bloc replié « Statut : collecte et calcul » qui montre, pour la collecte des annonces, la collecte des positions GPS et le calcul de la veille, la dernière réussite et la prochaine exécution.

**Architecture** : chaque tâche écrit son dernier passage dans une table `task_runs` (module `scripts/task_status.py`, erreurs avalées) ; une route `/api/status` (cache 30 s) la lit ; des fonctions pures `frontend/src/lib/taskStatus.ts` en déduisent l'état et la prochaine exécution ; un composant `StatusInfo` l'affiche dans le style de `ProjectInfo`.

**Pile** : Python 3.10+ (`unittest`, `psycopg` 3), PostgreSQL 16, Next.js / TypeScript, tests TypeScript avec `node --test` (Node 26 lit le TypeScript sans dépendance ajoutée).

**Conception** : [`plan-statut.md`](plan-statut.md).

## Contraintes globales

- La collecte ne dépend jamais de la base : aucune exception, aucun délai ajouté à un cycle (écriture dans un thread à part, `connect_timeout=2`).
- Aucune unité de `deployment/` ne change ; seul `deployment/run.sh` reçoit `--record-task aggregate`.
- Affichage public : jamais de message d'erreur, code, journal, chemin ni nom d'unité.
- Seuils : annonces « en retard » > 600 s, positions > 300 s, « interrompue » > 1 800 s ; calcul « en cours » 6 h après `last_attempt_at` avec `last_attempt_ok` nul, puis « en échec ».
- Calcul : codes 0 et 3 (`IMPORTED_WITH_WARNINGS_EXIT`) = réussite ; « Rien à rattraper » n'écrit rien ; seules les exécutions avec `--record-task` écrivent.
- Horaires : 05h30 et 12h00 (heure de Paris), intervalles 120 s et 30 s, identiques à `deployment/tcl-aggregate.timer` et `deployment/run.sh` (test).
- Rien ne tourne en local : vérifier par `make test` et `make frontend-check` seulement. README, ROADMAP et CHANGELOG dans le même changement que le code (`AGENTS.md`).

## Points d'attention pour la relecture

- Base arrêtée au démarrage d'un collecteur : la première capture est écrite à l'heure (test tâche 2).
- Table `task_runs` absente (migration pas encore passée) : collecteurs et calcul inchangés, route à `tasks: null` (tests tâches 1 et 4).
- Passage de minuit, heure de Paris, et changement d'heure : « aujourd'hui » et « demain » calculés en heure de Paris, pas en UTC (test tâche 4 avec `now` à 23h50 et 00h10 Paris).
- Collecteur relancé souvent (mise à jour) : le premier succès après démarrage est écrit tout de suite, sans attendre 60 s (test tâche 1).
- Calcul qui lève une exception Python : `ok = false` enregistré avant de la laisser remonter (test tâche 3).

---

### Tâche 1 : table `task_runs` et module `task_status`

**Fichiers** :
- Modifier : `postgres/init.sql` (après `planned_offer`), `scripts/import_to_db.py` (`SCHEMA_STATE_QUERY`, `pending_schema_migrations`, constante `TASK_RUNS_CREATE`)
- Créer : `scripts/task_status.py`, `tests/test_task_status.py`
- Tests existants à compléter : `tests/test_import_to_db.py`

**Interfaces** :
- Produit : `record_success(task: str, at: datetime | None = None, config: dict | None = None) -> bool`, `record_attempt(task: str, ok: bool | None, at: datetime | None = None, config: dict | None = None) -> bool` (renvoient `False` sur toute erreur, jamais d'exception), `class ThrottledSuccess(task: str, min_interval: float = 60.0, recorder=record_success, clock=time.monotonic)` avec `.success() -> None` (appel immédiat au premier succès, puis au plus un par `min_interval`, à exécuter par l'appelant dans son thread), `TASKS = ("collect", "collect-vehicles", "aggregate")`.

Table :

```sql
CREATE TABLE IF NOT EXISTS task_runs (
    task TEXT PRIMARY KEY CHECK (task IN ('collect', 'collect-vehicles', 'aggregate')),
    last_success_at TIMESTAMPTZ,
    last_attempt_at TIMESTAMPTZ,
    last_attempt_ok BOOLEAN
);
```

- [ ] **Étape 1 : tests qui échouent** (`tests/test_task_status.py`, `unittest`, `psycopg.connect` remplacé par un faux) :
  - `test_success_upserts_success_and_attempt` : la requête exécutée contient `ON CONFLICT (task)` et les paramètres `("collect", at, at, True)` ; renvoie `True`.
  - `test_attempt_started_records_null_result` : `record_attempt("aggregate", None, at)` → paramètres `("aggregate", at, None)`, `last_success_at` non modifié.
  - `test_database_down_returns_false_without_raising` : `connect` lève `psycopg.OperationalError` → `False`.
  - `test_missing_table_returns_false` : `execute` lève `psycopg.errors.UndefinedTable` → `False`.
  - `test_missing_driver_returns_false` : import de `psycopg` impossible (`patch.dict(sys.modules, {"psycopg": None})`) → `False`.
  - `test_warning_printed_at_most_once_per_hour` : trois échecs en 10 min → un seul message sur `stderr`.
  - `test_connect_uses_short_timeout` : `connect` reçoit `connect_timeout=2`.
  - `test_throttled_success_writes_first_then_once_per_minute` : horloge factice 0, 10, 59, 61 s → enregistrements à 0 et 61 seulement.
  - Dans `tests/test_import_to_db.py` : `pending_schema_migrations` sans colonne `task_runs.*` contient `TASK_RUNS_CREATE` ; avec les colonnes, ne la contient pas.
- [ ] **Étape 2** : `.venv/bin/python -m unittest tests.test_task_status tests.test_import_to_db` → échecs attendus (module absent).
- [ ] **Étape 3 : implémenter** `scripts/task_status.py` : configuration par `database_config()` de `import_to_db` (import de repli sans préfixe `scripts.`, règle d'`AGENTS.md`), `psycopg.connect(**config, connect_timeout=2)`, `INSERT … ON CONFLICT (task) DO UPDATE`, **sans `ensure_schema`** (pas de verrou depuis un collecteur) ; `except Exception` → avertissement limité à un par heure. Ajouter `TASK_RUNS_CREATE` à `import_to_db.py`, `'task_runs'` à la liste `table_name IN (…)`, la condition dans `pending_schema_migrations`, et la table à `postgres/init.sql`.
- [ ] **Étape 4** : même commande → tout passe ; puis `make test`.
- [ ] **Étape 5 : commit** `feat(statut): table task_runs et enregistrement des passages des tâches`.

### Tâche 2 : collecteurs

**Fichiers** :
- Modifier : `scripts/collect_tcl_passages.py` (`collect`), `scripts/collect_vehicle_positions.py` (`collect_vehicles`)
- Tests : `tests/test_collect_tcl_passages.py`, `tests/test_collect_vehicle_positions.py`

**Interfaces** :
- Consomme : `ThrottledSuccess` (tâche 1).
- Produit : paramètre `status_recorder: ThrottledSuccess | None = None` ajouté à `collect(...)` et `collect_vehicles(...)` (défaut : `ThrottledSuccess("collect")` / `ThrottledSuccess("collect-vehicles")`) ; `.success()` soumis à un `ThreadPoolExecutor(max_workers=1)` **distinct** de celui de l'archivage, après chaque instantané écrit ; rien sur un échec ni sur les alertes.

- [ ] **Étape 1 : tests qui échouent** :
  - `test_snapshot_success_submits_status_record` (passages, puis positions) : un cycle réussi (réponse au format réel, déjà utilisée par les tests existants) appelle `status_recorder.success` une fois ; un cycle en échec (HTTP 503) ne l'appelle pas.
  - `test_status_recorder_blocked_does_not_delay_the_snapshot` : `success` bloqué 5 s (`threading.Event`) → l'instantané est écrit et le cycle se termine en moins d'1 s.
  - Sortir de la boucle infinie comme les tests existants le font (`time.sleep` remplacé par une exception après un cycle).
- [ ] **Étape 2** : `.venv/bin/python -m unittest tests.test_collect_tcl_passages tests.test_collect_vehicle_positions` → échecs attendus.
- [ ] **Étape 3 : implémenter** (pour les positions, s'appuyer sur la valeur renvoyée par `fetch_vehicles_once` : un `Path` = succès).
- [ ] **Étape 4** : même commande puis `make test` → tout passe.
- [ ] **Étape 5 : commit** `feat(statut): les collecteurs enregistrent leur dernière réussite`.

### Tâche 3 : calcul de la veille

**Fichiers** :
- Modifier : `scripts/aggregate_tcl_passages.py` (`_build_parser`, `main`, `_run_catch_up`), `deployment/run.sh` (service `aggregate`)
- Tests : `tests/test_daily_catch_up.py`, `tests/test_deployment.py`

**Interfaces** :
- Consomme : `record_attempt`, `record_success` (tâche 1).
- Produit : option `--record-task {aggregate}` (défaut `None`) ; `_run_catch_up(args, gtfs, username, password, now=None)` lit `getattr(args, "record_task", None)`.

- [ ] **Étape 1 : tests qui échouent** (dans `CatchUpTests`, `record_attempt` et `record_success` remplacés par des faux ; `_args()` reçoit `record_task="aggregate"`) :
  - `test_records_attempt_then_success` : statut 0 → `record_attempt("aggregate", None)` puis `record_success("aggregate")`.
  - `test_import_with_warnings_counts_as_success` : statut 3 → `record_success`.
  - `test_failure_records_failed_attempt` : statut 1 → `record_attempt("aggregate", False)`, pas de `record_success`.
  - `test_exception_records_failure_and_reraises` : `_run_daily_import` lève `RuntimeError` → `record_attempt("aggregate", False)` puis l'exception remonte.
  - `test_nothing_to_do_records_nothing` : état à jour → aucun appel.
  - `test_without_record_task_records_nothing` : `record_task=None`, statut 0 → aucun appel.
  - `test_main_records_failure_when_gtfs_missing` : `main()` avec `--daily-import --catch-up --record-task aggregate` et `_load_run_gtfs` renvoyant `(None, None, None)` → `record_attempt("aggregate", False)`, code 1.
  - `tests/test_deployment.py` : `test_only_scheduled_aggregation_records_its_status` : `--record-task aggregate` apparaît dans le service `aggregate` de `run.sh` et nulle part ailleurs (ni `pipeline`, ni le `Makefile`).
- [ ] **Étape 2** : `.venv/bin/python -m unittest tests.test_daily_catch_up tests.test_deployment` → échecs attendus.
- [ ] **Étape 3 : implémenter** : dans `_run_catch_up`, après « Rattrapage des dates… », `record_attempt(task, None)` ; `try` autour de `_run_daily_import` (exception → `record_attempt(task, False)` puis `raise`) ; statut 0 ou 3 → `record_success(task)`, sinon `record_attempt(task, False)`. Dans `main`, les retours en erreur avant le rattrapage (GTFS absent, dossier de sortie) enregistrent `record_attempt(task, False)` si `--record-task`.
- [ ] **Étape 4** : même commande puis `make test` → tout passe.
- [ ] **Étape 5 : commit** `feat(statut): le calcul planifié enregistre ses passages`.

### Tâche 4 : route `/api/status` et règles d'affichage

**Fichiers** :
- Créer : `frontend/src/lib/taskStatus.ts`, `frontend/src/lib/taskStatus.test.ts`, `frontend/src/app/api/status/route.ts`
- Modifier : `frontend/src/types.ts` (`StatusResponse`), `frontend/package.json` (script `"test": "node --test src/lib/*.test.ts"`), `frontend/tsconfig.json` (`"allowImportingTsExtensions": true`), `Makefile` (`frontend-test`, ajouté à `frontend-check`), `.github/workflows/ci.yml` (`npm test` après `typecheck`), `tests/test_deployment.py`

**Interfaces** :
- Produit (`taskStatus.ts`, sans import `@/` pour rester exécutable par `node --test`) :
  - `type TaskId = 'collect' | 'collect-vehicles' | 'aggregate'` ; `interface TaskRun { task: TaskId; last_success_at: string | null; last_attempt_at: string | null; last_attempt_ok: boolean | null }`
  - `const COLLECT_INTERVAL_SEC = 120`, `VEHICLES_INTERVAL_SEC = 30`, `AGGREGATE_TIMES = ['05:30', '12:00']`
  - `type TaskState = 'ok' | 'late' | 'stopped' | 'running' | 'failed' | 'unknown'`
  - `describeTask(task: TaskId, run: TaskRun | undefined, now: Date): { state: TaskState; next: string }`
  - `formatAge(seconds: number): string` (« il y a 40 s », « il y a 3 min », « il y a 2 h 05 », « il y a 2 jours »)
- Produit (route) : `GET /api/status` → `StatusResponse = { tasks: TaskRun[] | null }`, réponse gardée 30 s ; `tasks: null` sur toute erreur de requête.

- [ ] **Étape 1 : tests qui échouent** (`taskStatus.test.ts`, `node:test` et `node:assert/strict` ; heures données en heure de Paris, décembre = UTC+1) :
  - collecte des annonces réussie il y a 5 min → `{ state: 'ok', next: 'en continu, toutes les 2 min' }` ; il y a 11 min → `'late'` ; il y a 31 min → `'stopped'` ; positions il y a 6 min → `'late'`, `next` « en continu, toutes les 30 s » ; `run` absent → `'unknown'`.
  - calcul réussi aujourd'hui à 05h38, maintenant 09h00 → `{ state: 'ok', next: 'demain à 05h30' }`.
  - calcul en échec à 05h31, maintenant 09h00 → `{ state: 'failed', next: 'nouvel essai à 12h00' }` ; en échec à 12h02, maintenant 13h00 → `next: 'prochain essai demain à 05h30'`.
  - dernière réussite hier 05h38, maintenant 04h00 → `next: 'aujourd'hui à 05h30'`.
  - dernière réussite il y a plus de 30 h sans échec enregistré (passage de 05h30 manqué, serveur éteint) → `'late'`.
  - `last_attempt_ok` nul, tentative il y a 1 h → `'running'` ; il y a 7 h → `'failed'`.
  - maintenant 23h50 puis 00h10 (Paris), réussite à 05h38 la veille du second cas → « demain à 05h30 » puis « aujourd'hui à 05h30 ».
  - `formatAge(40)`, `formatAge(180)`, `formatAge(7500)`, `formatAge(172800)` → les quatre libellés ci-dessus.
  - `tests/test_deployment.py` : `test_status_schedule_matches_timers_and_run_sh` : les constantes lues par expression régulière dans `taskStatus.ts` égalent les `OnCalendar` de `tcl-aggregate.timer` (`05:30`, `12:00`) et les `--interval` de `run.sh` (120, 30).
- [ ] **Étape 2** : `make frontend-test` et `.venv/bin/python -m unittest tests.test_deployment` → échecs attendus.
- [ ] **Étape 3 : implémenter** `taskStatus.ts` (heure de Paris par `Intl.DateTimeFormat('fr-FR', { timeZone: 'Europe/Paris', … })`), puis la route (même modèle que `api/about/route.ts` : `dynamic = 'force-dynamic'`, `runtime = 'nodejs'`, `pool.query('SELECT task, last_success_at, last_attempt_at, last_attempt_ok FROM task_runs')`, dates en ISO).
- [ ] **Étape 4** : `make frontend-check` (inclut `frontend-test`) et `make test` → tout passe.
- [ ] **Étape 5 : commit** `feat(statut): route /api/status et règles d'état des tâches`.

### Tâche 5 : bloc « Statut » et documentation

**Fichiers** :
- Créer : `frontend/src/components/StatusInfo.tsx`
- Modifier : `frontend/src/app/page.tsx` (`<StatusInfo />` juste avant `<ProjectInfo />`), `frontend/src/app/globals.css`, `README.md` (« Frontend », table des routes, « Base de données », « Collecte »), `ROADMAP.md` (étapes 11 et 12), `CHANGELOG.md` (15/12/2026 ou date du jour, rubrique Site), `doc/plan-statut.md` (en tête : « fait le … »)

**Interfaces** :
- Consomme : `GET /api/status`, `describeTask`, `formatAge`, styles `.project-info-*`.

Rendu : `<details className="page-help project-info status-info">`, résumé « Statut : collecte et calcul » ; chargé à l'ouverture et rechargé toutes les 60 s tant qu'il est ouvert (intervalle arrêté à la fermeture et au démontage) ; `project-info-body` avec une `project-info-row` par tâche : titres « Annonces », « Positions GPS », « Calcul de la veille » ; contenu : pastille `status-pill is-<state>` (libellés : à jour, en retard, interrompue, en cours, en échec, inconnu), « dernière réussite : il y a 3 min (15/12 à 16h02) », « prochaine : … ». `tasks: null` ou erreur réseau : « Statut indisponible pour le moment. » Couleurs : vert `#047857` sur `#ecfdf5`, orange `#b45309` sur `#fffbeb`, rouge `#b91c1c` sur `#fef2f2`, gris `#475569` sur `#f1f5f9`.

- [ ] **Étape 1** : écrire le composant, le placer dans `page.tsx`, ajouter les styles `.status-pill*`.
- [ ] **Étape 2** : `make frontend-check` → passe.
- [ ] **Étape 3** : README (bloc, route, table `task_runs`, enregistrement par les collecteurs et `--record-task`), ROADMAP (étape 11 : page d'état remplacée par le bloc ; étape 12 : dernière capture désormais affichée), CHANGELOG (une ligne, rubrique Site), en-tête de `doc/plan-statut.md`.
- [ ] **Étape 4** : `make test` et `make frontend-check` → passent.
- [ ] **Étape 5 : commit** `feat(site): bloc « Statut » de la collecte et du calcul`.

### Après les tâches

Push et tag `vAAAA.MM.JJ[.n]` avec l'accord de l'utilisateur. Au déploiement, `update.sh` applique la migration (fichiers `scripts/import_to_db.py` et `postgres/` modifiés) puis redémarre les collecteurs. Contrôle en production par l'utilisateur : les trois lignes à jour, la collecte « il y a moins de 2 min » ; le calcul n'a sa première réussite qu'au passage de 05h30 suivant (« inconnu » d'ici là).
