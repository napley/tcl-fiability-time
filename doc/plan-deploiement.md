# Plan — droits sur le serveur et mise à jour automatique

Ce plan se suit étape par étape, comme [`plan-v2.md`](plan-v2.md) : chaque étape est **petite, testable et commitable seule**, et ne passe à la suivante qu’une fois ses critères d’acceptation remplis. Il détaille l’étape 11 des prochaines étapes de [`ROADMAP.md`](../ROADMAP.md). Rédigé le 09/12/2026, à valider avant de coder.

## 0. Avant de commencer

**À lire d’abord** : [`AGENTS.md`](../AGENTS.md), puis dans [`README.md`](../README.md) les sections « Déploiement sur le serveur », « Mise à jour », « Configuration » et « Positions des véhicules (collecte d’essai) » ; `deployment/install.sh`, `deployment/update.sh` et les unités de `deployment/`.

**Vérification à la fin de chaque étape** : `make test` et, si le frontend est touché, `make frontend-check`. Les étapes 2 et 3 se vérifient en plus **sur le serveur**, à un moment calme, en suivant la procédure de l’étape.

**Règles** : dépôt public, donc ni chemin, ni nom de machine, ni domaine de l’installation dans le code, la doc ou les commits (exemples neutres : `/srv/tcl/data`) ; pas de lecture ni d’affichage de `.env` ou de `/etc/tcl-collect/credentials` ; README mis à jour dans le même commit que le code.

## 1. Objectif et constat

**Objectif** : mettre en production en poussant un tag (`git tag v2026.12.09 && git push --tags`), **sans `sudo` ni connexion SSH**, y compris quand les unités systemd changent ; **aucun service du projet en root** ; serveur fermé à GitHub. Root n’intervient qu’une fois, à l’amorçage du serveur.

**Moyen retenu (09/12/2026)** : des **unités systemd utilisateur** de `tcl` (`~/.config/systemd/user/`, `systemctl --user`, démarrage au boot grâce à `loginctl enable-linger tcl`) au lieu d’unités système dans `/etc/systemd/system`. `tcl` installe, recharge et redémarre lui-même ses unités, qui ne tournent jamais avec plus de droits que les siens : la mise à jour automatique peut tout appliquer, `deployment/` compris. Repli si les unités utilisateur posent problème (étape 2, point 1) : unités système **stables**, qui appellent un lanceur du dépôt lisant ses réglages (intervalles, dossiers) dans un fichier, avec `sudo` seulement quand une unité change.

**Constat du 09/12/2026** :

- Aucune unité de `deployment/` ne déclare `User=` : collecte des passages et des positions (appels à une API externe toutes les 30 s à 2 min), agrégation, archive des tracés et sauvegarde tournent en root.
- Les données (instantanés, archives, positions, GTFS, `daily_pipeline_state.json`) appartiennent à root (`sudo mkdir` dans `install.sh`) ; `/etc/tcl-collect/credentials` est en 600 root. Presque tout `make` demande donc `sudo`.
- `update.sh` fait `git pull --ff-only` puis, si `scripts/`, `deployment/` ou `requirements.txt` changent, `sudo bash deployment/install.sh`, qui réinstalle les unités et redémarre la collecte.
- Pas d’intégration continue : les tests ne tournent que sur le poste de développement.

## 2. Principes de sécurité

1. **Aucune exécution déclenchée depuis l’extérieur** : pas de runner GitHub Actions sur le serveur (déconseillé par GitHub pour un dépôt public : du code venu d’un fork peut s’y exécuter), pas de connexion SSH entrante depuis GitHub, aucun secret du serveur sur GitHub. Le serveur **vient chercher** les tags.
2. **Un droit `sudo` sur un fichier modifiable vaut root** : si l’utilisateur qui met à jour le dépôt peut lancer `sudo deployment/install.sh`, il lui suffit de modifier `install.sh`. Aucune règle sudoers ni polkit ne désigne un script du dépôt ; avec les unités utilisateur, aucune n’est même nécessaire.
3. **Ce qui touche à root reste manuel, et devient exceptionnel** : seul l’amorçage (`deployment/bootstrap.sh`, lancé une fois avec `sudo` : utilisateur, *linger*, dossiers, identifiants, migration depuis les unités système) touche à root. Il ne fait pas partie des mises à jour : une modification de `bootstrap.sh` est signalée par la mise à jour automatique et attend `sudo bash deployment/bootstrap.sh` en SSH.
4. **Un tag n’est déployé que si la CI de son commit est passée** et s’il est sur `main`.
5. **Docker équivaut à root** : un membre du groupe `docker` peut monter `/` dans un conteneur. L’utilisateur qui reconstruit le frontend ou lance `make db-backup` a donc, en pratique, les droits root via Docker. Ce compromis est accepté et documenté (voir les points ouverts).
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

### Étape 2 — Utilisateur `tcl` et unités utilisateur

**1. Vérifier sur le serveur, avant de coder** (avec un utilisateur et une unité d’essai, supprimés ensuite) :

- `loginctl enable-linger` : l’unité d’essai démarre au boot sans session ouverte ;
- protections systemd dans une unité utilisateur : `NoNewPrivileges=yes`, `PrivateTmp=yes`, `ProtectSystem=strict` avec `ReadWritePaths=`, `ProtectHome=read-only`. Elles reposent sur les espaces de noms utilisateur, qu’Ubuntu restreint par AppArmor depuis la 23.10 (serveur en 26.04) (`kernel.apparmor_restrict_unprivileged_userns`) : noter lesquelles fonctionnent. Sans elles, le service reste limité aux droits de `tcl`, ce qui est déjà bien mieux que root ;
- `Nice=` et `IOSchedulingClass=idle` acceptés pour un utilisateur ;
- lecture des journaux depuis le compte d’exploitation (`journalctl _UID=<uid de tcl>`, groupe `adm` ou `systemd-journal`) ;
- `systemctl --user` lancé depuis une unité de `tcl` (cas de la mise à jour automatique) et depuis SSH (`sudo -u tcl XDG_RUNTIME_DIR=/run/user/<uid> systemctl --user …`, ou `machinectl shell tcl@`).

Si un point bloque, appliquer le repli (section 1) et réviser ce plan avant de continuer.

**2. Code** :

- **`deployment/bootstrap.sh`** (root, une fois) : crée l’utilisateur système `tcl` avec un dossier personnel hors de `/home` (`useradd --system --user-group --create-home --home-dir /var/lib/tcl --shell /usr/sbin/nologin tcl`), active le *linger*, crée les dossiers des données et des positions en `tcl:tcl`, place les identifiants en `root:tcl` mode 640, ajoute `tcl` au groupe `docker` (principe 5), **désactive et supprime les anciennes unités système** `tcl-*`, puis lance `install.sh` sous `tcl`. Idempotent : relancé, il ne change que ce qui manque.
- **`deployment/install.sh`** (sous `tcl`, sans `sudo`) : écrit les unités dans `~/.config/systemd/user/` (mêmes substitutions qu’aujourd’hui), `systemctl --user daemon-reload`, active et redémarre ce qui a changé. Il refuse de tourner en root.
- **Unités** : celles d’aujourd’hui, en unités utilisateur, avec les protections validées au point 1 ; `WantedBy=default.target` ; plus de `After=docker.service` (impossible entre gestionnaire utilisateur et système) : la sauvegarde et l’import réessaient si PostgreSQL n’est pas prêt au boot (l’import le gère déjà ; vérifier la sauvegarde).
- **Makefile** : `pipeline-background` devient `systemd-run --user …` (sans `sudo`) ; `status`, `logs` et les commandes du README passent à `systemctl --user` / `journalctl --user`, avec une aide pour les lancer depuis le compte d’exploitation.
- **Dépôt** : propriété de `tcl` (la mise à jour automatique y écrit) ; le compte d’exploitation lit par le groupe `tcl` et agit avec `sudo -u tcl make …`.
- **Tests** (hors serveur) : chaque unité de `deployment/` est une unité utilisateur sans `User=` (inutile) ni chemin vers root ; `install.sh` refuse root ; `bootstrap.sh` contient toutes les étapes root et `install.sh` aucune (`sudo` absent) ; substitutions des unités.

**3. Migration sur le serveur** (à un moment calme, hors de 08:45–10:00 à cause de l’import de 9h) :

1. Sauvegarde de la base (`make db-backup`) et noter `git rev-parse HEAD`.
2. `git pull`, puis `sudo bash deployment/bootstrap.sh` : `chown -R` des données (sans copie, mais long sur des mois d’archives : prévoir plusieurs minutes), arrêt des unités système, démarrage des unités utilisateur (une capture peut manquer).
3. Vérifier : `systemctl --user status` sous `tcl` (collecteurs actifs), nouvelle capture dans chaque dossier, `systemctl --user start tcl-aggregate.service` et son journal, sauvegarde, puis **redémarrage du serveur** pour vérifier que tout repart sans session ouverte.
4. **Retour arrière** : `git checkout <commit noté>` puis `sudo bash deployment/install.sh` (ancienne version) réinstalle les unités système en root ; désactiver les unités utilisateur (`sudo -u tcl … systemctl --user disable --now 'tcl-*'`) ; les fichiers restent lisibles par root.

**Critères d’acceptation** : plus aucun processus du projet en root (`ps -o user= -C python3`) ; collecte, agrégation de 9h, sauvegarde et recalcul en arrière-plan fonctionnent un jour complet et après un redémarrage du serveur ; `make pipeline-background` et la réinstallation des unités marchent sans `sudo` ; README (déploiement, mise à jour, identifiants, journaux) à jour.

### Étape 3 — Mise à jour automatique par tag

**Préalable** : étapes 1 et 2 en production.

- `deployment/update.sh` accepte une cible : `UPDATE_REF=v2026.12.09` fait `git fetch --tags` puis `git merge --ff-only <tag>` sur `main` (au lieu de `git pull`) ; sans `UPDATE_REF`, comportement actuel. Tout se fait sous `tcl`, sans `sudo` : `scripts/` ou `requirements.txt` modifiés redémarrent la collecte (`systemctl --user restart tcl-collect tcl-collect-vehicles`), `deployment/` modifié relance `install.sh` (unités réécrites et rechargées).
- `deployment/auto_update.sh`, lancé par `tcl-auto-update.timer` (toutes les 15 min) sous `tcl`, avec un verrou (`flock`) partagé avec `make update` :
  1. `git fetch --tags origin` ; tag le plus récent de la forme `vAAAA.MM.JJ[.n]` ; rien à faire s’il est déjà déployé ;
  2. tag sur `main` (`git merge-base --is-ancestor <tag> origin/main`), sinon refus ;
  3. CI réussie pour le commit du tag : API publique de GitHub (`/repos/<propriétaire>/<dépôt>/commits/<sha>/check-runs`, sans jeton, 60 requêtes par heure suffisent) ; propriétaire et dépôt déduits de `git remote get-url origin`, jamais écrits en dur ; CI en cours : nouvel essai au cycle suivant ; échec : refus ;
  4. **modification de `deployment/bootstrap.sh`** entre le commit déployé et le tag : refus, avec le message « amorçage requis : sudo bash deployment/bootstrap.sh » dans le journal ; les autres fichiers de `deployment/` sont appliqués ;
  5. attendre si `tcl-aggregate` ou `tcl-pipeline` tourne, et ne rien faire entre 08:45 et 10:00 ;
  6. `UPDATE_REF=<tag> deployment/update.sh` ; résultat (tag, commit, succès ou erreur) dans le journal et dans un petit fichier d’état lisible plus tard par la page d’état.
- `tcl-auto-update.timer` et son service sont des unités utilisateur de `tcl`, installées par `install.sh` comme les autres : aucune règle polkit ni sudoers.
- Tests : choix du tag (formes valides et invalides, ordre), refus d’un tag hors `main`, refus si `bootstrap.sh` change, application d’une modification d’unité, refus si la CI a échoué, attente si la CI est en cours (réponse de l’API au format réel), créneau 08:45–10:00. Scripts en Bash testés depuis Python avec un dépôt Git temporaire et une API simulée, ou logique de décision écrite en Python (`scripts/auto_update.py`) pour la tester comme le reste.

**Critères d’acceptation** : un tag poussé sur un commit dont la CI est passée est déployé en moins de 20 min ; une modification d’unité (par exemple un intervalle de collecte) est appliquée sans `sudo` ; un tag sur un commit en échec, hors de `main` ou qui modifie `bootstrap.sh` ne l’est pas et le journal dit pourquoi ; `make update` sous `tcl` reste possible à tout moment ; README (« Mise à jour ») décrit les deux chemins.

## 4. Points ouverts

- **Docker sans root** (Docker rootless ou Podman) pour supprimer le compromis du principe 5 ; à évaluer après l’étape 3 (volumes de PostgreSQL, ports, redémarrage au boot).
- **Fichiers créés par les conteneurs** dans `frontend/` (`node_modules`, `.next`) : vérifier leur propriétaire une fois le dépôt à `tcl`.
- **Prévenir d’un refus ou d’un échec** autrement que par le journal (courriel, notification) : à décider ; la page d’état en lecture seule (ROADMAP, étape 11) pourra afficher le fichier d’état.
- **Format des tags** : `vAAAA.MM.JJ` (date, `.n` pour un second déploiement le même jour) proposé ; tags non signés (pas de signature GPG ou SSH dans ce dépôt), d’où le principe 6.
- **Unités utilisateur refusées par le serveur** (étape 2, point 1) : repli sur des unités système stables, `sudo` seulement quand une unité change.
- **Redémarrer la collecte automatiquement** fait perdre une capture à chaque mise à jour de `scripts/` ; acceptable avec la collecte à 30 s, sinon limiter ces redémarrages à un créneau (la nuit).
