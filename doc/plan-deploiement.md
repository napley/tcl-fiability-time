# Plan — droits sur le serveur et mise à jour automatique

Ce plan se suit étape par étape, comme [`plan-v2.md`](plan-v2.md) : chaque étape est **petite, testable et commitable seule**, et ne passe à la suivante qu’une fois ses critères d’acceptation remplis. Il détaille l’étape 11 des prochaines étapes de [`ROADMAP.md`](../ROADMAP.md). Rédigé le 09/12/2026, à valider avant de coder.

## 0. Avant de commencer

**À lire d’abord** : [`AGENTS.md`](../AGENTS.md), puis dans [`README.md`](../README.md) les sections « Déploiement sur le serveur », « Mise à jour », « Configuration » et « Positions des véhicules (collecte d’essai) » ; `deployment/install.sh`, `deployment/update.sh` et les unités de `deployment/`.

**Vérification à la fin de chaque étape** : `make test` et, si le frontend est touché, `make frontend-check`. Les étapes 2 et 3 se vérifient en plus **sur le serveur**, à un moment calme, en suivant la procédure de l’étape.

**Règles** : dépôt public, donc ni chemin, ni nom de machine, ni domaine de l’installation dans le code, la doc ou les commits (exemples neutres : `/srv/tcl/data`) ; pas de lecture ni d’affichage de `.env` ou de `/etc/tcl-collect/credentials` ; README mis à jour dans le même commit que le code.

## 1. Objectif et constat

**Objectif** : mettre en production en poussant un tag (`git tag v2026.12.09 && git push --tags`), sans connexion SSH pour les cas courants ; **aucun service du projet en root** ; serveur fermé à GitHub. `sudo` ne sert plus qu’à l’amorçage et aux modifications d’unités systemd, rares.

**Moyen retenu (09/12/2026, après l’essai sur le serveur)** : **unités système stables, qui tournent sous l’utilisateur `tcl`**. Les unités utilisateur (`systemctl --user`), envisagées d’abord, sont écartées : sur le serveur, les protections du système de fichiers y sont ignorées sans erreur (étape 2, point 1), et tous les services y hériteraient des groupes de `tcl`, dont `docker` (équivalent root, principe 5), sans pouvoir les retirer. Avec des unités système, c’est le gestionnaire système qui applique les protections et les groupes, unité par unité.

- **Unités stables** : elles ne contiennent que l’utilisateur, les protections, les dossiers et le calendrier des timers ; elles appellent un **lanceur du dépôt** (`deployment/run.sh <service>`) qui porte les réglages (intervalles, options). Changer un intervalle de collecte, comme le passage à 30 s du 09/12/2026, ne touche plus aucune unité.
- **Démarrages sans `sudo`** : une règle polkit, installée par root, autorise le groupe `tcl` à démarrer, arrêter et redémarrer **les seules unités `tcl-*` du projet**, dont un `tcl-pipeline.service` permanent qui remplace `systemd-run` (ses dates sont lues dans un fichier écrit par `tcl`).

**Constat du 09/12/2026** :

- Aucune unité de `deployment/` ne déclare `User=` : collecte des passages et des positions (appels à une API externe toutes les 30 s à 2 min), agrégation, archive des tracés et sauvegarde tournent en root.
- Les données (instantanés, archives, positions, GTFS, `daily_pipeline_state.json`) appartiennent à root (`sudo mkdir` dans `install.sh`) ; `/etc/tcl-collect/credentials` est en 600 root. Presque tout `make` demande donc `sudo`.
- `update.sh` fait `git pull --ff-only` puis, si `scripts/`, `deployment/` ou `requirements.txt` changent, `sudo bash deployment/install.sh`, qui réinstalle les unités et redémarre la collecte.
- Pas d’intégration continue : les tests ne tournent que sur le poste de développement.

## 2. Principes de sécurité

1. **Aucune exécution déclenchée depuis l’extérieur** : pas de runner GitHub Actions sur le serveur (déconseillé par GitHub pour un dépôt public : du code venu d’un fork peut s’y exécuter), pas de connexion SSH entrante depuis GitHub, aucun secret du serveur sur GitHub. Le serveur **vient chercher** les tags.
2. **Un droit `sudo` sur un fichier modifiable vaut root** : si l’utilisateur qui met à jour le dépôt peut lancer `sudo deployment/install.sh`, il lui suffit de modifier `install.sh`. Aucune règle sudoers ni polkit ne désigne un script du dépôt. La règle polkit autorise seulement à **démarrer des unités définies par root** : le code qu’elles lancent est dans le dépôt, modifiable par `tcl`, mais il tourne sous `tcl`, jamais en root.
3. **Ce qui touche à root reste manuel, et devient rare** : amorçage (`deployment/bootstrap.sh`) et modification des unités ou de la règle polkit (`deployment/*.service`, `*.timer`, `install.sh`, règle polkit) se font avec `sudo make install-units` en SSH ; la mise à jour automatique les signale et ne les applique pas.
4. **Un tag n’est déployé que si la CI de son commit est passée** et s’il est sur `main`.
5. **Docker équivaut à root** : un membre du groupe `docker` peut monter `/` dans un conteneur. `tcl` n’est donc **pas** dans le groupe `docker` : seules la sauvegarde et la mise à jour automatique le reçoivent, unité par unité (`SupplementaryGroups=docker`) ; les collecteurs, qui lisent des données venues d’Internet, et l’agrégation n’y ont pas accès. Compromis restant, documenté : la mise à jour automatique a, en pratique, les droits root via Docker (voir les points ouverts).
6. **La confiance repose sur le compte GitHub** : quiconque peut pousser un tag sur le dépôt déploie du code sous `tcl`. Double authentification obligatoire sur le compte, protection de `main` et des tags `v*` (règles du dépôt GitHub).

## 3. Étapes

### Étape 1 — Intégration continue GitHub

**Fait le 09/12/2026** : `.github/workflows/ci.yml` (lancée à chaque push, toutes les branches, pour pouvoir l’essayer sans pull request) ; premier passage réussi sur `main` (Python 3.10 et 3.12 en 11 à 13 s, frontend en 45 s ; matrice passée ensuite à 3.10 et 3.14, version du serveur sous Ubuntu 26.04) ; échec vérifié avec un test volontairement faux sur une branche temporaire, supprimée ensuite. Reste de votre côté : règles du dépôt GitHub du principe 6.

- `.github/workflows/ci.yml` : sur `push` (toutes les branches), sur les tags `v*` et sur les pull requests ; `permissions: contents: read` ; machines hébergées par GitHub uniquement (`runs-on: ubuntu-latest`).
- Deux jobs :
  - **Python** : version de Python du serveur, `pip install -r requirements.txt`, puis `python -m unittest discover -v` (comme `make test`) ;
  - **Frontend** : Node de la version du `Dockerfile`, `npm ci`, `npm run lint`, `npm run typecheck`, `npm run build` dans `frontend/`. `make frontend-check` passe par Docker Compose et `compose-check` : vérifier s’il fonctionne tel quel sur un runner, sinon appeler `npm` directement.
- Aucun secret : les tests n’utilisent ni `data/` ni le `.env` (règle d’isolation d’`AGENTS.md`), ni la base.

**Critères d’acceptation** : la CI passe sur `main` ; une erreur volontaire dans un test la fait échouer (essai sur une branche, puis supprimé) ; README (« Tests et vérifications ») mis à jour.

### Étape 2 — Utilisateur `tcl` et unités système stables

**1. Essai sur le serveur — fait le 09/12/2026** (Ubuntu 26.04.1, systemd 259, `kernel.apparmor_restrict_unprivileged_userns = 1` ; utilisateur jetable supprimé ensuite) :

- **Unités utilisateur** : *linger*, démarrage sans session, `systemctl --user` piloté depuis l’administration, `NoNewPrivileges`, `Nice`, `IOSchedulingClass`, `EnvironmentFile` en `root:groupe` 640 et journal lisible par le compte d’exploitation sans `sudo` fonctionnent ; **`PrivateTmp` et `ProtectSystem=strict` sont ignorés sans erreur, même avec `PrivateUsers=yes`** (espaces de noms utilisateur bloqués par AppArmor). Décision : unités système (section 1).
- Le même essai sur un poste en Ubuntu 22.04 (restriction absente) donnait des protections actives avec `PrivateUsers=yes` : le comportement dépend du système, d’où l’essai sur le serveur lui-même.
- À vérifier pendant la migration, dans des unités **système** : les protections ci-dessous (elles sont appliquées par le gestionnaire système, sans espace de noms utilisateur) et la règle polkit.

**2. Code** — **écrit le 09/12/2026** sur la branche `deploiement-tcl`, en attente de relecture et de migration : `deployment/{bootstrap,install,paths,run,update,uninstall}.sh`, unités, `tcl.rules`, `scripts/pipeline_request.py`, cibles `update`, `update-here`, `install-units`, `pipeline-background` ; `tcl-update.service` ajouté pour que `make update` tourne aussi sous `tcl`, avec Docker, sans `sudo` ; tests `tests/test_deployment.py` et `tests/test_pipeline_request.py`.

- **`deployment/bootstrap.sh`** (root, une fois, idempotent) : crée l’utilisateur système `tcl` (`useradd --system --user-group --no-create-home --shell /usr/sbin/nologin tcl`), change le propriétaire des données, des positions et du dépôt en `tcl:tcl`, place les identifiants en `root:tcl` 640, ajoute le compte d’exploitation au groupe `tcl`, puis lance `install.sh`.
- **`deployment/install.sh`** (root, `sudo make install-units`) : installe les unités et la règle polkit (`/etc/polkit-1/rules.d/`), `daemon-reload`, active et redémarre ce qui a changé. Ne change plus le propriétaire des fichiers (rôle de `bootstrap.sh`).
- **Unités** : `User=tcl`, `Group=tcl`, `NoNewPrivileges=yes`, `PrivateTmp=yes`, `ProtectSystem=strict`, `ProtectHome=yes` (ou `read-only` si le dépôt est sous `/home`), `ReadWritePaths=` limité aux dossiers des données et des positions ; fichiers temporaires de l’agrégation et du recalcul dans `CacheDirectory=` ; le dépôt et le dossier d’état (`HOME` des services avec Docker) en écriture pour `tcl-update` seulement (relecture indépendante du 09/12/2026 : un collecteur qui pouvait écrire dans ce `HOME` aurait pu y déposer un faux plugin Docker exécuté par la sauvegarde) ; `ExecStart=@PROJECT_DIR@/deployment/run.sh <service>` ; `SupplementaryGroups=docker` pour la sauvegarde seulement (et la mise à jour automatique, étape 3).
- **`deployment/run.sh`** : lanceur appelé par les unités, avec les réglages d’aujourd’hui (intervalles 120 s et 30 s, options de l’agrégation, dossiers passés par l’environnement de l’unité) ; refuse de tourner en root.
- **`tcl-pipeline.service`** permanent (remplace `systemd-run`) : lit les arguments de recalcul dans un fichier du dossier d’état écrit par `tcl` (`make pipeline-background AGGREGATE_ARGS=…` l’écrit puis `systemctl start tcl-pipeline`, sans `sudo`) ; arguments validés par le script (dates, options connues), jamais passés à un shell.
- **Règle polkit** : membres du groupe `tcl`, actions `start`, `stop`, `restart` sur la liste fermée des unités `tcl-*` du projet ; rien d’autre (ni `enable`, ni modification d’unités).
- **Makefile et README** : commandes sans `sudo` pour démarrer, arrêter, relancer et lire les journaux ; `sudo -u tcl make …` pour ce qui écrit dans les données ou le dépôt.
- **Tests** (hors serveur) : chaque unité déclare `User=tcl` et les protections, appelle `run.sh` et non un interpréteur avec des réglages ; seule la sauvegarde a `SupplementaryGroups=docker` ; la règle polkit ne nomme que des unités `tcl-*` existantes et des actions permises ; `run.sh` refuse root ; validation des arguments de `tcl-pipeline`.

**3. Migration sur le serveur** (à un moment calme, hors de 08:45–10:00 à cause de l’import de 9h) :

1. Sauvegarde de la base (`make db-backup`) et noter `git rev-parse HEAD`.
2. `git pull`, puis `sudo bash deployment/bootstrap.sh` : `chown -R` des données (sans copie, mais long sur des mois d’archives : prévoir plusieurs minutes), unités réinstallées, collecteurs redémarrés (une capture peut manquer).
3. Vérifier : `systemctl status tcl-collect tcl-collect-vehicles` (utilisateur `tcl`, actifs) ; une nouvelle capture dans chaque dossier ; **protections effectives** (une unité d’essai ou `systemd-analyze security tcl-collect`) ; `systemctl start tcl-aggregate.service` **sans `sudo`** (règle polkit) et son journal ; sauvegarde ; `make pipeline-background` sans `sudo` ; puis redémarrage du serveur.
4. **Retour arrière** : `git checkout <commit noté>` puis `sudo bash deployment/install.sh` (ancienne version) réinstalle les unités en root ; supprimer la règle polkit ; les fichiers restent lisibles par root.

**Critères d’acceptation** : plus aucun processus du projet en root (`ps -o user= -C python3`) ; collecteurs sans accès à Docker (`id` dans l’unité) ; collecte, agrégation de 9h, sauvegarde et recalcul fonctionnent un jour complet et après un redémarrage ; démarrage, arrêt, journaux et `pipeline-background` sans `sudo` ; README (déploiement, mise à jour, identifiants, journaux) à jour.

### Étape 3 — Mise à jour automatique par tag

**Préalable** : étapes 1 et 2 en production.

- `deployment/update.sh` accepte une cible : `UPDATE_REF=v2026.12.09` fait `git fetch --tags` puis `git merge --ff-only <tag>` sur `main` (au lieu de `git pull`) ; sans `UPDATE_REF`, comportement actuel. Sous `tcl`, sans `sudo` : `scripts/`, `deployment/run.sh` ou `requirements.txt` modifiés redémarrent la collecte (`systemctl restart tcl-collect tcl-collect-vehicles`, permis par la règle polkit) ; seules les unités, la règle polkit et `install.sh` demandent `sudo make install-units`.
- `deployment/auto_update.sh`, lancé par `tcl-auto-update.timer` (toutes les 15 min) sous `tcl`, avec un verrou (`flock`) partagé avec `make update` :
  1. `git fetch --tags origin` ; tag le plus récent de la forme `vAAAA.MM.JJ[.n]` ; rien à faire s’il est déjà déployé ;
  2. tag sur `main` (`git merge-base --is-ancestor <tag> origin/main`), sinon refus ;
  3. CI réussie pour le commit du tag : API publique de GitHub (`/repos/<propriétaire>/<dépôt>/commits/<sha>/check-runs`, sans jeton, 60 requêtes par heure suffisent) ; propriétaire et dépôt déduits de `git remote get-url origin`, jamais écrits en dur ; CI en cours : nouvel essai au cycle suivant ; échec : refus ;
  4. **modification d’une unité, de la règle polkit, d’`install.sh` ou de `bootstrap.sh`** entre le commit déployé et le tag : refus, avec le message « mise à jour manuelle requise : sudo make install-units » dans le journal ; `run.sh` et le reste du dépôt sont appliqués ;
  5. attendre si `tcl-aggregate` ou `tcl-pipeline` tourne, et ne rien faire entre 08:45 et 10:00 ;
  6. `UPDATE_REF=<tag> deployment/update.sh` ; résultat (tag, commit, succès ou erreur) dans le journal et dans un petit fichier d’état lisible plus tard par la page d’état.
- `tcl-auto-update.timer` et son service sont des unités système stables comme les autres, sous `tcl`, avec `SupplementaryGroups=docker` (reconstruction du frontend, migrations) ; installés par `install.sh`.
- Tests : choix du tag (formes valides et invalides, ordre), refus d’un tag hors `main`, refus si une unité, la règle polkit, `install.sh` ou `bootstrap.sh` change, application d’une modification de `run.sh`, refus si la CI a échoué, attente si la CI est en cours (réponse de l’API au format réel), créneau 08:45–10:00. Scripts en Bash testés depuis Python avec un dépôt Git temporaire et une API simulée, ou logique de décision écrite en Python (`scripts/auto_update.py`) pour la tester comme le reste.

**Critères d’acceptation** : un tag poussé sur un commit dont la CI est passée est déployé en moins de 20 min ; un changement de réglage (par exemple un intervalle de collecte, dans `run.sh`) est appliqué sans `sudo` ; un tag sur un commit en échec, hors de `main` ou qui modifie une unité ne l’est pas et le journal dit pourquoi ; `make update` sous `tcl` reste possible à tout moment ; README (« Mise à jour ») décrit les deux chemins.

## 4. Points ouverts

- **Docker sans root** (Docker rootless ou Podman) pour supprimer le compromis restant du principe 5 (mise à jour automatique et sauvegarde avec accès à Docker) ; à évaluer après l’étape 3 (volumes de PostgreSQL, ports, redémarrage au boot).
- **Fichiers créés par les conteneurs** dans `frontend/` (`node_modules`, `.next`) : vérifier leur propriétaire une fois le dépôt à `tcl`.
- **Emplacement du dépôt** : s’il est dans le dossier personnel du compte d’exploitation, `tcl` doit pouvoir traverser ce dossier, et `ProtectHome=` ne peut pas le masquer ; le déplacer hors de `/home` (par exemple `/srv/tcl/app`) simplifierait les droits et les protections. À trancher avant la migration de l’étape 2.
- **Prévenir d’un refus ou d’un échec** autrement que par le journal (courriel, notification) : à décider ; la page d’état en lecture seule (ROADMAP, étape 11) pourra afficher le fichier d’état.
- **Format des tags** : `vAAAA.MM.JJ` (date, `.n` pour un second déploiement le même jour) proposé ; tags non signés (pas de signature GPG ou SSH dans ce dépôt), d’où le principe 6.
- **Unités utilisateur** : écartées après l’essai du 09/12/2026 (étape 2, point 1). À reconsidérer seulement si Ubuntu permet les protections dans une unité utilisateur sans changer la politique AppArmor du système.
- **Redémarrer la collecte automatiquement** fait perdre une capture à chaque mise à jour de `scripts/` ; acceptable avec la collecte à 30 s, sinon limiter ces redémarrages à un créneau (la nuit).
