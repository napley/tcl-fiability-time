# Plan — droits sur le serveur et mise à jour automatique

Ce plan se suit étape par étape, comme [`plan-v2.md`](plan-v2.md) : chaque étape est **petite, testable et commitable seule**, et ne passe à la suivante qu’une fois ses critères d’acceptation remplis. Il détaille l’étape 11 des prochaines étapes de [`ROADMAP.md`](../../ROADMAP.md). Rédigé le 09/12/2026 ; **terminé le 15/12/2026** (étapes 1 à 3 en production, suites possibles dans la section 4).

## 0. Avant de commencer

**À lire d’abord** : [`AGENTS.md`](../../AGENTS.md), puis dans [`README.md`](../../README.md) les sections « Déploiement sur le serveur », « Mise à jour », « Configuration » et « Positions des véhicules (collecte d’essai) » ; `deployment/install.sh`, `deployment/update.sh` et les unités de `deployment/`.

**Vérification à la fin de chaque étape** : `make test` et, si le frontend est touché, `make frontend-check`. Les étapes 2 et 3 se vérifient en plus **sur le serveur**, à un moment calme, en suivant la procédure de l’étape.

**Règles** : dépôt public, donc ni chemin, ni nom de machine, ni domaine de l’installation dans le code, la doc ou les commits (exemples neutres : `/srv/tcl/data`) ; pas de lecture ni d’affichage de `.env` ou de `/etc/tcl-collect/credentials` ; README mis à jour dans le même commit que le code.

## 1. Objectif et constat

**Objectif** : mettre en production en poussant un tag (`git tag v2026.12.09 && git push --tags`), sans connexion SSH pour les cas courants ; **aucun service du projet en root** ; serveur fermé à GitHub. `sudo` ne sert plus qu’à la migration (une fois) et aux modifications d’unités systemd, rares.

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
3. **Ce qui touche à root reste manuel, et devient rare** : migration (commandes manuelles, une fois : étape 2, « Migration sur le serveur ») et modification des unités ou de la règle polkit (`deployment/*.service`, `*.timer`, `install.sh`, règle polkit) se font avec `sudo make install-units` en SSH ; la mise à jour automatique les signale et ne les applique pas.
4. **Un tag n’est déployé que si la CI de son commit est passée** et s’il est sur `main`.
5. **Docker équivaut à root** : un membre du groupe `docker` peut monter `/` dans un conteneur. `tcl` n’est donc **pas** dans le groupe `docker` : seules la sauvegarde et la mise à jour automatique le reçoivent, unité par unité (`SupplementaryGroups=docker`) ; les collecteurs, qui lisent des données venues d’Internet, et l’agrégation n’y ont pas accès. Compromis restant, documenté : la mise à jour automatique a, en pratique, les droits root via Docker (voir la section 4).
6. **La confiance repose sur le compte GitHub** : quiconque peut pousser un tag sur le dépôt déploie du code sous `tcl`. Double authentification obligatoire sur le compte, protection de `main` et des tags `v*` (règles du dépôt GitHub).

## 3. Étapes

### Étape 1 — Intégration continue GitHub

**Fait le 09/12/2026** : `.github/workflows/ci.yml` (lancée à chaque push, toutes les branches, pour pouvoir l’essayer sans pull request) ; premier passage réussi sur `main` (Python 3.10 et 3.12 en 11 à 13 s, frontend en 45 s ; matrice passée ensuite à 3.10 et 3.14) ; échec vérifié avec un test volontairement faux sur une branche temporaire, supprimée ensuite. Reste de votre côté : règles du dépôt GitHub du principe 6.

- `.github/workflows/ci.yml` : sur `push` (toutes les branches), sur les tags `v*` et sur les pull requests ; `permissions: contents: read` ; machines hébergées par GitHub uniquement (`runs-on: ubuntu-latest`).
- Deux jobs :
  - **Python** : version de Python du serveur, `pip install -r requirements.txt`, puis `python -m unittest discover -v` (comme `make test`) ;
  - **Frontend** : Node de la version du `Dockerfile`, `npm ci`, `npm run lint`, `npm run typecheck`, `npm run build` dans `frontend/`. `make frontend-check` passe par Docker Compose et `compose-check` : vérifier s’il fonctionne tel quel sur un runner, sinon appeler `npm` directement.
- Aucun secret : les tests n’utilisent ni `data/` ni le `.env` (règle d’isolation d’`AGENTS.md`), ni la base.

**Critères d’acceptation** : la CI passe sur `main` ; une erreur volontaire dans un test la fait échouer (essai sur une branche, puis supprimé) ; README (« Tests et vérifications ») mis à jour.

### Étape 2 — Utilisateur `tcl` et unités système stables

**Faite** : migration le 10/12/2026, validée le 12/12/2026. Serveur redémarré le 11/12/2026 ; collecteurs relancés sous `tcl`, sans le groupe `docker` (`ps -C python,python3 -o user=,group=,supgrp=,args=`) ; agrégation de 05h30 et sauvegarde de 06h00 du 12/12/2026 réussies en `User=tcl` (`systemctl show -p User,Result,ExecMainStatus`) ; recalcul (`pipeline-background`) et `make update` vérifiés le 10/12/2026, `sudo make install-units` le 11/12/2026.

**1. Essai sur le serveur — fait le 09/12/2026** (utilisateur jetable supprimé ensuite) :

- **Unités utilisateur** : *linger*, démarrage sans session, `systemctl --user` piloté depuis l’administration, `NoNewPrivileges`, `Nice`, `IOSchedulingClass`, `EnvironmentFile` en `root:groupe` 640 et journal lisible par le compte d’exploitation sans `sudo` fonctionnent ; **`PrivateTmp` et `ProtectSystem=strict` sont ignorés sans erreur, même avec `PrivateUsers=yes`** (espaces de noms utilisateur non privilégiés bloqués par le système). Décision : unités système (section 1).
- Le même essai sur un système sans cette restriction donnait des protections actives avec `PrivateUsers=yes` : le comportement dépend du système, d’où l’essai sur le serveur lui-même.
- À vérifier pendant la migration, dans des unités **système** : les protections ci-dessous (elles sont appliquées par le gestionnaire système, sans espace de noms utilisateur) et la règle polkit.

**2. Code** — **écrit le 09/12/2026** sur la branche `deploiement-tcl`, puis fusionné et migré le 10/12/2026 : `deployment/{install,paths,run,update,uninstall}.sh`, unités, `tcl.rules`, `scripts/pipeline_request.py`, cibles `update`, `update-here`, `install-units`, `pipeline-background` ; `tcl-update.service` ajouté pour que `make update` tourne aussi sous `tcl`, avec Docker, sans `sudo` ; tests `tests/test_deployment.py` et `tests/test_pipeline_request.py`.

- **Création de `tcl` et propriétaires** : commandes manuelles, une seule fois (point 3 ci-dessous) ; un script `bootstrap.sh`, écrit d’abord, a été retiré le 09/12/2026 : ces opérations ne resservent pas, et les lancer à la main permet de voir chaque résultat.
- **`deployment/install.sh`** (root, `sudo make install-units`) : installe les unités et la règle polkit (`/etc/polkit-1/rules.d/`), `daemon-reload`, crée les dossiers des données s’ils manquent, active les unités et ne relance la collecte que si son unité a changé. Ne change pas le propriétaire des fichiers existants (migration manuelle).
- **Unités** : `User=tcl`, `Group=tcl`, `NoNewPrivileges=yes`, `PrivateTmp=yes`, `ProtectSystem=strict`, `ProtectHome=yes` (ou `read-only` si le dépôt est sous `/home`), `ReadWritePaths=` limité aux dossiers des données et des positions ; fichiers temporaires de l’agrégation et du recalcul dans `CacheDirectory=` ; le dépôt et le dossier d’état (`HOME` des services avec Docker) en écriture pour `tcl-update` seulement (relecture indépendante du 09/12/2026 : un collecteur qui pouvait écrire dans ce `HOME` aurait pu y déposer un faux plugin Docker exécuté par la sauvegarde) ; `ExecStart=@PROJECT_DIR@/deployment/run.sh <service>` ; `SupplementaryGroups=docker` pour la sauvegarde seulement (et la mise à jour automatique, étape 3).
- **`deployment/run.sh`** : lanceur appelé par les unités, avec les réglages d’aujourd’hui (intervalles 120 s et 30 s, options de l’agrégation, dossiers passés par l’environnement de l’unité) ; refuse de tourner en root.
- **`tcl-pipeline.service`** permanent (remplace `systemd-run`) : lit les arguments de recalcul dans un fichier du dossier d’état écrit par `tcl` (`make pipeline-background AGGREGATE_ARGS=…` l’écrit puis `systemctl start tcl-pipeline`, sans `sudo`) ; arguments validés par le script (dates, options connues), jamais passés à un shell.
- **Règle polkit** : membres du groupe `tcl`, actions `start`, `stop`, `restart` sur la liste fermée des unités `tcl-*` du projet ; rien d’autre (ni `enable`, ni modification d’unités).
- **Makefile et README** : commandes sans `sudo` pour démarrer, arrêter, relancer et lire les journaux ; `sudo -u tcl make …` pour ce qui écrit dans les données ou le dépôt.
- **Tests** (hors serveur) : chaque unité déclare `User=tcl` et les protections, appelle `run.sh` et non un interpréteur avec des réglages ; seule la sauvegarde a `SupplementaryGroups=docker` ; la règle polkit ne nomme que des unités `tcl-*` existantes et des actions permises ; `run.sh` refuse root ; validation des arguments de `tcl-pipeline`.

**3. Migration sur le serveur** : commandes manuelles, une seule fois. Remplacer `<depot>`, `<donnees>` et `<positions>` par les chemins du serveur.

**⚠️ Nom du dossier du dépôt** : Docker Compose nomme ses volumes d’après le nom du dossier du projet, dont celui de la base PostgreSQL. Un dépôt déplacé doit **garder le même nom de dossier** (`tcl-fiability-time`), sinon Compose crée une base neuve et vide (l’ancienne reste intacte, mais invisible).

*A. Vérifications (lecture seule, à tout moment)*

```bash
cd <depot>
git remote -v                     # doit afficher https://… (tcl n'a pas de clé SSH) ; sinon git remote set-url origin <adresse HTTPS du dépôt>
command -v pkaction || echo "polkit absent"     # si absent : sudo apt install polkitd
getent group docker systemd-journal              # les deux doivent exister
systemctl cat tcl-collect.service tcl-collect-vehicles.service | grep -o -- '--output-dir [^ ]*'   # → <donnees>, <positions>
namei -m <depot> <donnees> <positions>           # droits de chaque dossier parent
```

`namei` : un dossier parent dont la dernière lettre est `x` (`drwxr-xr-x`) est traversable par `tcl` ; un `-` (`drwxr-x---`, cas fréquent d’un dossier personnel) oblige à **déplacer** ce qui est dessous (B3).

Dossier parent fermé (`drwxrwx---`) qu’on ne veut pas déplacer (par exemple des mois d’archives) : donner à `tcl` le seul droit de traverser, **après B5** (création de `tcl`) et avant B6. Avec une ACL d’abord, en vérifiant qu’elle est respectée :

```bash
sudo setfacl -m u:tcl:x <parent>
sudo -u tcl test -x <parent> && echo "traversée OK"
```

Sur un montage FUSE (`findmnt -no FSTYPE -T <parent>` → `fuse.…`, par exemple mergerfs avec `default_permissions`), l’ACL peut être ignorée : vérifier avec `sudo -u nobody test -x <parent>` après un `setfacl` d’essai, puis le retirer. Repli : `sudo setfacl -x u:tcl <parent>`, puis `sudo chmod o+x <parent>` (traverser sans lister ; les sous-dossiers ouverts aux autres, en `r-x`, deviennent atteignables par tous les comptes du serveur : les vérifier avec `ls -l <parent>`). Sur ce type de montage, vérifier aussi en C que les protections systemd (`ProtectSystem=strict` puis `ReadWritePaths=`) laissent démarrer les unités : un échec `226/NAMESPACE` dans `journalctl -u tcl-collect` désignerait ce cas.

*B. Migration* — à un moment calme : **ni entre 05:15 et 06:30** (agrégation, puis sauvegarde), **ni entre 07:15 et 07:50** (archive des tracés), **ni entre 11:45 et 12:15** (seconde tentative d’agrégation).

1. Sauvegarde et repère :
   ```bash
   cd <depot> && make db-backup
   git rev-parse HEAD > ~/tcl-avant-migration.txt
   ```
2. Arrêt de la collecte **et des timers** (sinon une ancienne unité en root créerait des fichiers à root pendant le changement de propriétaire) :
   ```bash
   sudo systemctl stop tcl-aggregate.timer tcl-db-backup.timer tcl-shapes-archive.timer tcl-collect.service tcl-collect-vehicles.service
   systemctl is-active tcl-aggregate.service tcl-pipeline.service    # « inactive » pour les deux
   ```
3. Déplacement, **seulement si `namei` a montré un dossier bloquant** (même nom de dossier) :
   ```bash
   sudo mkdir -p /srv/tcl && sudo mv <depot> /srv/tcl/      # → /srv/tcl/tcl-fiability-time
   cd /srv/tcl/tcl-fiability-time && docker compose up -d
   docker volume ls | grep postgres                          # même volume qu'avant ; le site garde ses données
   ```
   Données sous un dossier bloquant : les déplacer de même et corriger `TCL_DATA_DIR` dans le `.env`.
4. Nouveau code (branche fusionnée dans `main`) : `git pull`.
5. Utilisateur `tcl` (sans shell, dossier d’état `/var/lib/tcl`) :
   ```bash
   sudo useradd --system --user-group --home-dir /var/lib/tcl --no-create-home --shell /usr/sbin/nologin tcl
   sudo install -d -m 2770 -o tcl -g tcl /var/lib/tcl
   ```
6. Propriétaires (étape longue : plusieurs minutes sur des mois d’archives) :
   ```bash
   sudo chown -R tcl:tcl <depot> <donnees> <positions>
   sudo chmod -R g+rX <donnees> <positions>
   # Dépôt modifiable par le groupe tcl (compte d'exploitation) : écriture, setgid des
   # dossiers (nouveaux fichiers au groupe tcl), .git partagé ; tcl-update a UMask=0002.
   sudo chmod -R g+rwX <depot>
   sudo find <depot> -type d -exec chmod g+s {} +
   sudo -u tcl git -C <depot> config core.sharedRepository group
   sudo chmod 660 <depot>/.env
   sudo chown root:tcl /etc/tcl-collect /etc/tcl-collect/credentials
   sudo chmod 750 /etc/tcl-collect && sudo chmod 640 /etc/tcl-collect/credentials
   ```
7. Compte d’exploitation dans les groupes (règle polkit, données, journaux), puis **se déconnecter et se reconnecter** :
   ```bash
   sudo usermod -aG tcl,systemd-journal $USER
   git config --global --add safe.directory <depot>    # dépôt d'un autre propriétaire (tcl)
   ```
   Le compte d'exploitation a déjà les droits root (`sudo`, groupe `docker`) : l'écriture sur le dépôt ne lui donne rien de plus. Les services, eux, n'écrivent pas dans le dépôt (sauf `tcl-update`).
8. Accès de `tcl` :
   ```bash
   sudo -u tcl test -r <depot>/deployment/run.sh && echo "dépôt OK"
   sudo -u tcl test -w <donnees> && sudo -u tcl test -w <positions> && echo "données OK"
   ```
9. Environnement Python, **seulement si le dépôt a été déplacé** (un `.venv` déplacé est cassé) :
   ```bash
   cd <depot> && sudo -u tcl python3 -m venv --clear .venv && sudo -u tcl .venv/bin/pip install -r requirements.txt
   ```
10. Unités et règle polkit ; collecte et timers repartent sous `tcl` : `cd <depot> && sudo make install-units`.

*C. Vérifications* (dans l’ordre ; s’arrêter au premier problème)

```bash
systemctl show -p User tcl-collect.service tcl-collect-vehicles.service   # User=tcl
systemctl status tcl-collect.service tcl-collect-vehicles.service --no-pager
ls -lt <donnees> | head -3              # capture de moins de 2 min, propriétaire tcl
ls -lt <positions> | head -3            # positions de moins de 30 s, propriétaire tcl
systemd-analyze security tcl-collect.service | tail -1    # protections effectives (note d'exposition)
systemctl start tcl-aggregate.service   # sans sudo : règle polkit
journalctl -u tcl-aggregate.service -n 30 --no-pager
systemctl start tcl-db-backup.service   # Docker sous tcl, HOME en lecture seule
journalctl -u tcl-db-backup.service -n 20 --no-pager
make pipeline-background AGGREGATE_ARGS="--service-date <hier>"
make update                             # « Déjà à jour »
sudo reboot                             # puis les deux premières lignes de nouveau
```

*D. Retour arrière*

```bash
cd <depot>
sudo -u tcl git checkout $(cat ~/tcl-avant-migration.txt)
sudo bash deployment/install.sh         # ancienne version : unités en root
sudo rm -f /etc/polkit-1/rules.d/50-tcl.rules
```

Les fichiers appartenant à `tcl` restent utilisables par les anciennes unités en root : rien d’autre à défaire.

**Critères d’acceptation** : plus aucun processus du projet en root (`ps -C python,python3 -o user=,args=` : les collecteurs tournent sous le nom `python` du venv, que `-C python3` ne trouve pas) ; collecteurs sans accès à Docker (colonne `supgrp=` de `ps`) ; collecte, agrégation du matin, sauvegarde et recalcul fonctionnent un jour complet et après un redémarrage ; démarrage, arrêt, journaux et `pipeline-background` sans `sudo` ; README (déploiement, mise à jour, identifiants, journaux) à jour.

### Étape 3 — Mise à jour automatique par tag

**Code écrit le 10/12/2026** : `scripts/auto_update.py` (décision testée dans `tests/test_auto_update.py` sur de vrais dépôts Git temporaires et une réponse réelle de l'API check-runs), `UPDATE_REF` dans `deployment/update.sh`, `tcl-auto-update.service` et `.timer`, verrou commun avec `make update` (`run.sh`), README (« Déploiement automatique par tag »). Choix faits le 10/12/2026 : tags `vAAAA.MM.JJ[.n]`, **courriel aussi pour chaque déploiement réussi**, pas de nouvel essai d'un tag refusé ou en échec, courriel si l'attente dépasse 2 h. Règles du dépôt GitHub (principe 6) actives le 10/12/2026 : `main` sans suppression ni `force push` ; tags sans création, modification ni suppression, sauf pour le rôle *Repository admin*. **Installé le 10/12/2026** (`make update` puis `sudo make install-units`) : premier passage du timer à 17:30 sous `tcl`, `git fetch` en HTTPS, « v2026.12.11 déjà déployé ». Premier tag `v2026.12.11` posé sur le commit déjà en place : la date d'un tag doit suivre celle du dernier tag publié (le suivant est `v2026.12.11.2`), sinon il est ignoré. **Vérifié le 10/12/2026** : tag `v2026.12.11.2` poussé à 17:35 sur un commit dont la CI était passée, déployé au passage de 17:45 (avance rapide de `main` jusqu'au tag, aucun redémarrage pour un changement de documentation) et courriel « v2026.12.11.2 déployé » reçu avec la sortie de `update.sh`. Les refus (CI en échec, tag hors de `main`, unité modifiée, historique divergent) et les attentes ne sont vérifiés que par les tests ; l'application d'un changement de `run.sh` sans `sudo` le sera au premier changement de réglage.

**Préalable** : étapes 1 et 2 en production.

- `deployment/update.sh` accepte une cible : `UPDATE_REF=v2026.12.09` fait `git fetch --tags` puis `git merge --ff-only <tag>` sur `main` (au lieu de `git pull`) ; sans `UPDATE_REF`, comportement actuel. Sous `tcl`, sans `sudo` : `scripts/`, `deployment/run.sh` ou `requirements.txt` modifiés redémarrent la collecte (`systemctl restart tcl-collect tcl-collect-vehicles`, permis par la règle polkit) ; seules les unités, la règle polkit et `install.sh` demandent `sudo make install-units`.
- `deployment/auto_update.sh`, lancé par `tcl-auto-update.timer` (toutes les 15 min) sous `tcl`, avec un verrou (`flock`) partagé avec `make update` :
  1. `git fetch --tags origin` ; tag le plus récent de la forme `vAAAA.MM.JJ[.n]` ; rien à faire s’il est déjà déployé ;
  2. tag sur `main` (`git merge-base --is-ancestor <tag> origin/main`), sinon refus ;
  3. CI réussie pour le commit du tag : API publique de GitHub (`/repos/<propriétaire>/<dépôt>/commits/<sha>/check-runs`, sans jeton, 60 requêtes par heure suffisent) ; propriétaire et dépôt déduits de `git remote get-url origin`, jamais écrits en dur ; CI en cours : nouvel essai au cycle suivant ; échec : refus ;
  4. **modification d’une unité, de la règle polkit ou d’`install.sh`** entre le commit déployé et le tag : refus, avec le message « mise à jour manuelle requise : sudo make install-units » dans le journal ; `run.sh` et le reste du dépôt sont appliqués ;
  5. attendre si `tcl-aggregate` ou `tcl-pipeline` tourne, et ne rien faire entre 05:15 et 06:30 ni entre 11:45 et 12:15 (entre 08:45 et 10:00 avant le 11/12/2026, agrégation alors à 09:00) ;
  6. `UPDATE_REF=<tag> deployment/update.sh` ; résultat (tag, commit, succès ou erreur) dans le journal et dans un petit fichier d’état lisible plus tard par la page d’état.
- `tcl-auto-update.timer` et son service sont des unités système stables comme les autres, sous `tcl`, avec `SupplementaryGroups=docker` (reconstruction du frontend, migrations) ; installés par `install.sh`.
- Tests : choix du tag (formes valides et invalides, ordre), refus d’un tag hors `main`, refus si une unité, la règle polkit ou `install.sh` change, application d’une modification de `run.sh`, refus si la CI a échoué, attente si la CI est en cours (réponse de l’API au format réel), créneaux sans déploiement. Scripts en Bash testés depuis Python avec un dépôt Git temporaire et une API simulée, ou logique de décision écrite en Python (`scripts/auto_update.py`) pour la tester comme le reste.

**Critères d’acceptation** : un tag poussé sur un commit dont la CI est passée est déployé en moins de 20 min ; un changement de réglage (par exemple un intervalle de collecte, dans `run.sh`) est appliqué sans `sudo` ; un tag sur un commit en échec, hors de `main` ou qui modifie une unité ne l’est pas et le journal dit pourquoi ; `make update` sous `tcl` reste possible à tout moment ; README (« Mise à jour ») décrit les deux chemins.

## 4. Bilan et suites possibles

Plan terminé le 15/12/2026. Reste à vérifier en conditions réelles, au premier changement de réglage : l’application d’une modification de `run.sh` sans `sudo` (étape 3) ; les refus de déploiement ne sont vérifiés que par les tests.

**Améliorations possibles, hors de ce plan** :

- **Docker sans root** (Docker rootless ou Podman) pour supprimer le compromis restant du principe 5 (mise à jour automatique et sauvegarde avec accès à Docker) : volumes de PostgreSQL, ports, redémarrage au boot.
- **Emplacement du dépôt** : sous `/home`, `tcl` doit pouvoir traverser le dossier parent et `ProtectHome=` passe en `read-only` au lieu de masquer `/home` (`deployment/paths.sh`) ; un dépôt hors de `/home` (par exemple `/srv/tcl/app`) simplifie les droits et les protections. Déplacement : étape 2, B3 (même nom de dossier).

**Points réglés** :

- **Fichiers créés par les conteneurs** dans `frontend/` (`node_modules`, `.next`) : propriétaire `tcl` après la migration (vérifié le 15/12/2026).
- **Prévenir d’un refus ou d’un échec** autrement que par le journal : fait le 10/12/2026 par courriel (`tcl-notify-failure@.service`, `OnFailure=` de chaque service, README « Alertes d’échec »), après deux jours d’agrégation en échec passés inaperçus. Une mise à jour en échec (`git pull --ff-only` refusé, migration en erreur) déclenche aussi l’alerte ; des unités modifiées non appliquées ne sont qu’un message dans le journal. La page d’état en lecture seule (ROADMAP, étape 11) pourra afficher le fichier d’état.
- **Format des tags** : `vAAAA.MM.JJ` (date, `.n` pour un second déploiement le même jour), en service depuis le 10/12/2026 ; tags non signés (pas de signature GPG ou SSH dans ce dépôt), d’où le principe 6.
- **Unités utilisateur** : écartées après l’essai du 09/12/2026 (étape 2, point 1). À reconsidérer seulement si le système permet les protections dans une unité utilisateur sans assouplir sa politique de sécurité.
- **Redémarrer la collecte automatiquement** fait perdre une capture à chaque mise à jour de `scripts/` ; acceptable avec la collecte à 30 s, sinon limiter ces redémarrages à un créneau (la nuit).
