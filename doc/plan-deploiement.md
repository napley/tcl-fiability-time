# Plan — droits sur le serveur et mise à jour automatique

Ce plan se suit étape par étape, comme [`plan-v2.md`](plan-v2.md) : chaque étape est **petite, testable et commitable seule**, et ne passe à la suivante qu’une fois ses critères d’acceptation remplis. Il détaille l’étape 11 des prochaines étapes de [`ROADMAP.md`](../ROADMAP.md). Rédigé le 09/12/2026, à valider avant de coder.

## 0. Avant de commencer

**À lire d’abord** : [`AGENTS.md`](../AGENTS.md), puis dans [`README.md`](../README.md) les sections « Déploiement sur le serveur », « Mise à jour », « Configuration » et « Positions des véhicules (collecte d’essai) » ; `deployment/install.sh`, `deployment/update.sh` et les unités de `deployment/`.

**Vérification à la fin de chaque étape** : `make test` et, si le frontend est touché, `make frontend-check`. Les étapes 2 et 3 se vérifient en plus **sur le serveur**, à un moment calme, en suivant la procédure de l’étape.

**Règles** : dépôt public, donc ni chemin, ni nom de machine, ni domaine de l’installation dans le code, la doc ou les commits (exemples neutres : `/srv/tcl/data`) ; pas de lecture ni d’affichage de `.env` ou de `/etc/tcl-collect/credentials` ; README mis à jour dans le même commit que le code.

## 1. Objectif et constat

**Objectif** : mettre en production en poussant un tag (`git tag v2026.12.09 && git push --tags`), sans connexion SSH pour les cas courants, **sans qu’un service du projet tourne en root** et sans ouvrir le serveur à GitHub.

**Constat du 09/12/2026** :

- Aucune unité de `deployment/` ne déclare `User=` : collecte des passages et des positions (appels à une API externe toutes les 30 s à 2 min), agrégation, archive des tracés et sauvegarde tournent en root.
- Les données (instantanés, archives, positions, GTFS, `daily_pipeline_state.json`) appartiennent à root (`sudo mkdir` dans `install.sh`) ; `/etc/tcl-collect/credentials` est en 600 root. Presque tout `make` demande donc `sudo`.
- `update.sh` fait `git pull --ff-only` puis, si `scripts/`, `deployment/` ou `requirements.txt` changent, `sudo bash deployment/install.sh`, qui réinstalle les unités et redémarre la collecte.
- Pas d’intégration continue : les tests ne tournent que sur le poste de développement.

## 2. Principes de sécurité

1. **Aucune exécution déclenchée depuis l’extérieur** : pas de runner GitHub Actions sur le serveur (déconseillé par GitHub pour un dépôt public : du code venu d’un fork peut s’y exécuter), pas de connexion SSH entrante depuis GitHub, aucun secret du serveur sur GitHub. Le serveur **vient chercher** les tags.
2. **Un droit `sudo` sur un fichier modifiable vaut root** : si l’utilisateur qui met à jour le dépôt peut lancer `sudo deployment/install.sh`, il lui suffit de modifier `install.sh`. Aucune règle sudoers ni polkit ne doit désigner un script du dépôt ; seules des commandes système fixes (`systemctl restart <unité>`) sont autorisées.
3. **Ce qui touche à root reste manuel** : une modification de `deployment/` (unités, `install.sh`) n’est jamais appliquée par la mise à jour automatique ; elle est signalée et attend `sudo make update` en SSH.
4. **Un tag n’est déployé que si la CI de son commit est passée** et s’il est sur `main`.
5. **Docker équivaut à root** : un membre du groupe `docker` peut monter `/` dans un conteneur. L’utilisateur qui reconstruit le frontend ou lance `make db-backup` a donc, en pratique, les droits root via Docker. Ce compromis est accepté et documenté (voir les points ouverts).
6. **La confiance repose sur le compte GitHub** : quiconque peut pousser un tag sur le dépôt déploie du code sous `tcl`. Double authentification obligatoire sur le compte, protection de `main` et des tags `v*` (règles du dépôt GitHub).

## 3. Étapes

### Étape 1 — Intégration continue GitHub

- `.github/workflows/ci.yml` : sur `push` vers `main`, sur les tags `v*` et sur les pull requests ; `permissions: contents: read` ; machines hébergées par GitHub uniquement (`runs-on: ubuntu-latest`).
- Deux jobs :
  - **Python** : version de Python du serveur, `pip install -r requirements.txt`, puis `python -m unittest discover -v` (comme `make test`) ;
  - **Frontend** : Node de la version du `Dockerfile`, `npm ci`, `npm run lint`, `npm run typecheck`, `npm run build` dans `frontend/`. `make frontend-check` passe par Docker Compose et `compose-check` : vérifier s’il fonctionne tel quel sur un runner, sinon appeler `npm` directement.
- Aucun secret : les tests n’utilisent ni `data/` ni le `.env` (règle d’isolation d’`AGENTS.md`), ni la base.

**Critères d’acceptation** : la CI passe sur `main` ; une erreur volontaire dans un test la fait échouer (essai sur une branche, puis supprimé) ; README (« Tests et vérifications ») mis à jour.

### Étape 2 — Utilisateur système `tcl`

**Code (`install.sh`, unités, README)** :

- `install.sh` crée l’utilisateur et le groupe système `tcl` s’ils manquent (`useradd --system --user-group --no-create-home --shell /usr/sbin/nologin tcl`).
- Toutes les unités : `User=tcl`, `Group=tcl`, `NoNewPrivileges=yes`, `PrivateTmp=yes`, `ProtectSystem=strict`, `ProtectHome=read-only`, `ReadWritePaths=` limité au dossier des données, au dossier des positions et aux dossiers du projet où le pipeline écrit (sortie de l’agrégation, dossiers temporaires). Vérifier chaque chemin écrit avant de fermer le reste.
- `tcl-db-backup.service` : sous `tcl` avec `SupplementaryGroups=docker` (principe 5), puisqu’il appelle `make db-backup`, donc le Makefile du dépôt : le laisser en root ferait du Makefile un chemin vers root.
- Données et dépôt en `tcl:tcl` ; identifiants en `root:tcl`, mode 640.
- `make pipeline-background` : `systemd-run --property=User=tcl --property=Group=tcl …` avec les mêmes protections que `tcl-aggregate.service`.
- Le compte d’exploitation rejoint le groupe `tcl` : lecture des données et des journaux, `make detect-gaps`, `gtfs-list`, `compare-positions` sans `sudo`. Les commandes qui écrivent dans le dépôt ou les données se lancent avec `sudo -u tcl make …` (README).
- Tests : ce qui se vérifie hors serveur, par exemple que chaque unité de `deployment/` déclare `User=tcl` et les protections ci-dessus, et qu’aucune ne lance un script du dépôt en root.

**Migration sur le serveur** (à un moment calme, hors de 08:45–10:00 à cause de l’import de 9h) :

1. Sauvegarde de la base (`make db-backup`) et noter `git rev-parse HEAD`.
2. `sudo make update` : `install.sh` crée `tcl`, change le propriétaire des données (`chown -R`, sans copie, mais long sur des mois d’archives : prévoir plusieurs minutes), réinstalle les unités et redémarre les collecteurs (une capture peut manquer).
3. Vérifier : `systemctl status tcl-collect tcl-collect-vehicles` (utilisateur `tcl`, actifs), une nouvelle capture dans chaque dossier, `sudo systemctl start tcl-aggregate.service` puis son journal, `make db-backup` sous `tcl`.
4. **Retour arrière** : `git checkout <commit noté>` puis `sudo bash deployment/install.sh` réinstalle les unités en root ; les fichiers restent lisibles par root, rien d’autre à défaire.

**Critères d’acceptation** : plus aucun processus du projet en root (`ps -o user= -C python3`) ; collecte, agrégation de 9h, sauvegarde et recalcul en arrière-plan fonctionnent un jour complet ; README (installation, mise à jour, identifiants) à jour.

### Étape 3 — Mise à jour automatique par tag

**Préalable** : étapes 1 et 2 en production.

- `deployment/update.sh` accepte une cible : `UPDATE_REF=v2026.12.09` fait `git fetch --tags` puis `git merge --ff-only <tag>` sur `main` (au lieu de `git pull`) ; sans `UPDATE_REF`, comportement actuel. Les modifications de `scripts/` ou `requirements.txt` ne redémarrent plus la collecte par `install.sh` mais par `systemctl restart tcl-collect tcl-collect-vehicles` ; seul `deployment/` demande `install.sh`.
- `deployment/auto_update.sh`, lancé par `tcl-auto-update.timer` (toutes les 15 min) sous `tcl`, avec un verrou (`flock`) partagé avec `make update` :
  1. `git fetch --tags origin` ; tag le plus récent de la forme `vAAAA.MM.JJ[.n]` ; rien à faire s’il est déjà déployé ;
  2. tag sur `main` (`git merge-base --is-ancestor <tag> origin/main`), sinon refus ;
  3. CI réussie pour le commit du tag : API publique de GitHub (`/repos/<propriétaire>/<dépôt>/commits/<sha>/check-runs`, sans jeton, 60 requêtes par heure suffisent) ; propriétaire et dépôt déduits de `git remote get-url origin`, jamais écrits en dur ; CI en cours : nouvel essai au cycle suivant ; échec : refus ;
  4. **modifications de `deployment/`** entre le commit déployé et le tag : refus, avec le message « mise à jour manuelle requise : sudo make update » dans le journal ;
  5. attendre si `tcl-aggregate` ou `tcl-pipeline` tourne, et ne rien faire entre 08:45 et 10:00 ;
  6. `UPDATE_REF=<tag> deployment/update.sh` ; résultat (tag, commit, succès ou erreur) dans le journal et dans un petit fichier d’état lisible plus tard par la page d’état.
- Redémarrage des collecteurs sans root : règle polkit (`/etc/polkit-1/rules.d/`, installée par `install.sh`) qui autorise `tcl` à `restart` uniquement les unités `tcl-collect.service` et `tcl-collect-vehicles.service` ; rien d’autre.
- Tests : choix du tag (formes valides et invalides, ordre), refus d’un tag hors `main`, refus si `deployment/` change, refus si la CI a échoué, attente si la CI est en cours (réponse de l’API au format réel), créneau 08:45–10:00. Scripts en Bash testés depuis Python avec un dépôt Git temporaire et une API simulée, ou logique de décision écrite en Python (`scripts/auto_update.py`) pour la tester comme le reste.

**Critères d’acceptation** : un tag poussé sur un commit dont la CI est passée est déployé en moins de 20 min ; un tag sur un commit en échec, hors de `main` ou qui modifie `deployment/` ne l’est pas et le journal dit pourquoi ; `sudo make update` reste possible à tout moment ; README (« Mise à jour ») décrit les deux chemins.

## 4. Points ouverts

- **Docker sans root** (Docker rootless ou Podman) pour supprimer le compromis du principe 5 ; à évaluer après l’étape 3 (volumes de PostgreSQL, ports, redémarrage au boot).
- **Propriétaire du dépôt** : `tcl` (proposé, la mise à jour automatique doit y écrire) ou compte d’exploitation avec écriture par le groupe `tcl` ; à trancher à l’étape 2. Fichiers créés par les conteneurs dans `frontend/` (`node_modules`, `.next`) : vérifier leur propriétaire.
- **Prévenir d’un refus ou d’un échec** autrement que par le journal (courriel, notification) : à décider ; la page d’état en lecture seule (ROADMAP, étape 11) pourra afficher le fichier d’état.
- **Format des tags** : `vAAAA.MM.JJ` (date, `.n` pour un second déploiement le même jour) proposé ; tags non signés (pas de signature GPG ou SSH dans ce dépôt), d’où le principe 6.
- **Redémarrer la collecte automatiquement** fait perdre une capture à chaque mise à jour de `scripts/` ; acceptable avec la collecte à 30 s, sinon limiter ces redémarrages à un créneau (la nuit).
