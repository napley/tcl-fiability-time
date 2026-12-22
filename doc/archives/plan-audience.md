# Plan — mesure d’audience du site

Ce plan se suit étape par étape ; chaque étape est petite, testable et commitable seule.

## 0. Avant de commencer

**À lire d’abord** : `doc/site.md` (panneaux, vue d’une course, carte), `doc/exploitation.md` (« Base de données », rôle du frontend en lecture seule, `make db-migrate`), `scripts/import_to_db.py` (`pending_schema_migrations`, `frontend_role_statements`).

**Vérification** : `make test` et `make frontend-check` à la fin de chaque étape.

**Règles** : français partout ; documentation et ligne de `CHANGELOG.md` dans le même commit que le code ; le comptage ne doit **jamais** ralentir ni casser l’affichage (envoi en tâche de fond, erreurs ignorées).

## 1. Objectif et périmètre

**Objectif** : savoir combien de personnes consultent le site et ce qu’elles regardent (lignes, journées, vues d’une course, carte), sur une page privée `/audience` et par une commande sur le serveur.

**Décisions du 22/12/2026** : compteur maison (ni outil tiers ni journaux du proxy) ; visites et contenu consulté ; consultation privée ; refus du suivi respecté (GPC, DNT) ; 120 signaux par minute et par adresse IP ; exemption de consentement retenue par le responsable du projet (compteurs agrégés, limités au site).

**Hors périmètre** : visiteurs uniques (impossible sans identifiant), provenance (`Referer`), appareil, pays, temps passé.

## 2. Données personnelles

- **Rien n’identifie un visiteur** : ni cookie, ni stockage dans le navigateur, ni adresse IP, ni `User-Agent` enregistrés. La base ne garde que des **compteurs agrégés** par jour.
- Mesure d’audience strictement limitée au site, non croisée avec d’autres données : exemptée de consentement (lignes directrices de la CNIL sur les traceurs), donc **pas de bandeau**. À vérifier par le responsable du projet avant la livraison.
- **Transparence** : une phrase dans « Les données du projet » : « Le site compte ses visites et les pages consultées, sans cookie ni donnée sur les visiteurs. »
- **Refus respecté** : aucun signal si le navigateur envoie `Global Privacy Control` ou `Do Not Track`.

## 3. Ce qui est compté

Un **signal** par action, envoyé par le navigateur à `POST /api/audience` :

| `kind` | Quand | `line` | `date` |
|---|---|---|---|
| `visite` | chargement de la page (une fois par chargement ; un rechargement compte à nouveau) | ligne de l’adresse si présente | — |
| `ligne` | ligne affichée (choix dans la liste, ou adresse `?line=`) | oui | — |
| `journee` | panneau d’une journée ouvert | oui | journée consultée |
| `course` | vue d’une course ouverte | oui | journée de la course |
| `carte` | onglet « Carte » ouvert | oui | journée de la course |

Une **visite** est donc un chargement du site, pas une personne : chiffre indicatif, à lire en tendance.

## 4. Étapes

### Étape 1 — Table, droits et route de comptage

**Fichiers** : `scripts/import_to_db.py`, `postgres/init.sql`, `tests/test_import_to_db.py` ; `frontend/src/lib/audience.ts` (+ `audience.test.ts`), `frontend/src/app/api/audience/route.ts` ; `doc/exploitation.md`.

**Table** `site_audience` :

```sql
CREATE TABLE IF NOT EXISTS site_audience (
    day DATE NOT NULL,              -- jour du signal, heure de Paris
    kind TEXT NOT NULL CHECK (kind IN ('visite', 'ligne', 'journee', 'course', 'carte')),
    line_id TEXT NOT NULL DEFAULT '',
    consulted_date DATE,            -- journée consultée ; NULL pour visite et ligne
    count INTEGER NOT NULL,
    UNIQUE NULLS NOT DISTINCT (day, kind, line_id, consulted_date)
);
```

Écriture : `INSERT … ON CONFLICT (day, kind, line_id, consulted_date) DO UPDATE SET count = site_audience.count + 1`. Migration par `pending_schema_migrations` (table absente), comme `pattern_shapes`.

**Droits** : `frontend_role_statements` ajoute `GRANT INSERT, UPDATE ON site_audience TO <rôle>` (et rien d’autre : le rôle reste en lecture seule ailleurs). Sans `FRONTEND_DB_USER`, le frontend utilise déjà le propriétaire.

**Route** `POST /api/audience` : corps JSON de 1 Ko au plus ; `parseAudienceSignal(body: unknown, today: string): AudienceSignal | null` dans `lib/audience.ts` (`kind` de la liste ; `line` : identifiant de ligne au format attendu, ≤ 20 caractères ; `date` : `AAAA-MM-JJ` valide, entre le 01/12/2026 et aujourd’hui). Signal invalide : 204 sans écriture (pas d’indice pour un abus). Réponse toujours **204**, même si la base est indisponible. Ligne inconnue de la base : ignorée (`SELECT` sur `hourly_line_stats`, mis en cache).

**Abus** : n’importe qui peut gonfler les compteurs ; limites : liste fermée des `kind` et lignes connues (nombre de lignes de la table borné), au plus 120 signaux par minute et par adresse IP, comptés **en mémoire** seulement (jamais écrits) ; sans adresse transmise par le proxy (`X-Forwarded-For`, `X-Real-IP`), pas de limite.

**Tests** : `parseAudienceSignal` (chaque `kind`, ligne absente ou trop longue, date future, mal formée, avant le 01/12/2026, corps non objet) ; migration présente une seule fois ; table identique dans `init.sql` ; `GRANT INSERT, UPDATE ON site_audience` dans les droits du rôle, pas de `DELETE`.

**Fait le 22/12/2026** : `SITE_AUDIENCE_CREATE` et droit `INSERT, UPDATE` du rôle du frontend (`scripts/import_to_db.py`, `postgres/init.sql`), `lib/audience.ts` (`parseAudienceSignal`, `parisDay`, `createRateLimiter`, `shouldSendAudience`) et `app/api/audience/route.ts`.

### Étape 2 — Signaux côté navigateur

**Fait le 22/12/2026** : `audienceSignal` et `sendAudienceSignal` (`lib/audience.ts`) ; signaux dans `Dashboard`, `DayPanel` (journée, envoyé par le panneau plutôt que par `Dashboard`) et `TripView` ; phrase de transparence ; `doc/site.md` (« Mesure d’audience »).

**Fichiers** : `frontend/src/lib/audience.ts` (`sendAudienceSignal(signal: AudienceSignal): void`), `components/Dashboard.tsx` (visite, ligne, journée), `components/TripView.tsx` (course, carte) ; `doc/site.md`.

- `navigator.sendBeacon` (repli `fetch` avec `keepalive`) : n’attend rien, n’affiche aucune erreur.
- Aucun signal si `navigator.globalPrivacyControl` ou `navigator.doNotTrack === '1'`, ni si `navigator.webdriver` (navigateur piloté par un robot) : `shouldSendAudience`, déjà dans `lib/audience.ts`.
- `ligne` : une fois par ligne affichée, pas à chaque changement de filtre de la même ligne.

**Tests** : `shouldSendAudience(navigatorLike)` (GPC, DNT, webdriver) ; construction des signaux depuis l’état d’ouverture d’un panneau.

### Étape 3 — Page `/audience`

**Fait le 22/12/2026** : `proxy.ts` (Next 16 remplace `middleware.ts` par `proxy.ts`), page revérifiant l'accès elle-même, `lib/audienceAuth.ts`, `lib/audienceSummary.ts`, `components/AudienceVisitsChart.tsx` (barres en SVG rendu serveur, info-bulle native, tableau replié).

**Fichiers** : `frontend/src/middleware.ts`, `frontend/src/lib/audienceAuth.ts` (+ test), `frontend/src/app/audience/page.tsx`, `app/robots.ts`, `docker-compose.yml` (variable `AUDIENCE_PASSWORD`), `README.md` (tableau des variables), `doc/site.md`.

- **Accès** : authentification HTTP Basic, mot de passe `AUDIENCE_PASSWORD` du `.env` (nom d’utilisateur libre), comparaison en temps constant ; **variable vide : 404**, la page n’existe pas. `isAudienceAuthorized(header: string | null, password: string): boolean`.
- **Exclue des moteurs** : `noindex`, `Disallow: /audience` dans `robots.ts`, absente du sitemap.
- **Contenu** (rendu serveur, lecture directe de la base) : visites par jour sur 30 jours (barres) ; totaux 7 et 30 jours de chaque `kind` ; 15 lignes les plus consultées (lignes, journées, courses, carte) ; journées les plus consultées. Graphique conçu avec le skill `dataviz`.

**Tests** : `isAudienceAuthorized` (sans en-tête, mauvais mot de passe, bon mot de passe, mot de passe vide toujours refusé) ; agrégations de la page dans une fonction pure testée (`audienceSummary(rows)`).

### Étape 4 — Commande `make audience`

**Fait le 22/12/2026** : `scripts/audience_report.py` (`summarize`, `format_report`, `--days` de 7 à 366), cible `make audience` (`AUDIENCE_ARGS`), `tests/test_audience_report.py`, `doc/exploitation.md`.

**Fichiers** : `scripts/audience_report.py`, `Makefile` (`AUDIENCE_ARGS="--days 30"`), `tests/test_audience_report.py`, `doc/exploitation.md`.

Même résumé que la page, en texte, depuis le serveur (connexion de `import_to_db.database_config`). **Tests** : mise en forme sur des lignes construites, sans base.

### Étape 5 — Clôture

**Fait le 22/12/2026** : phrase de transparence livrée à l’étape 2 ; ROADMAP (élément 14) ; plan archivé ; renvois du code vers `doc/site.md`, « Mesure d’audience ».

Phrase de transparence dans « Les données du projet » (étape 2 au plus tard, avant le premier signal en production) ; `ROADMAP.md` ; plan déplacé dans `doc/archives/`.

## 5. Points d’attention pour la relecture

- **Prérendu et navigation interne** : un chargement côté serveur ne compte rien ; seul le navigateur envoie les signaux. Le « précédent » du navigateur qui ferme un panneau ne recompte pas son ouverture.
- **Fuseau** : `day` en heure de Paris (un signal à 00:30 appartient au jour qui commence).
- **Base indisponible** : la route répond 204 et le site continue ; aucun signal en attente côté navigateur.
- **Rôle du frontend** : `INSERT, UPDATE` sur cette seule table ; vérifier qu’`ALTER DEFAULT PRIVILEGES` ne donne pas d’écriture sur les tables futures.
- **Page privée** : aucun lien vers `/audience` depuis le site public.
