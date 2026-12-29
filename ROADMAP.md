# Feuille de route

Ce qui reste à faire, et ce qu’on a choisi de ne pas faire. Un point terminé quitte cette page : ses effets visibles sont dans le [CHANGELOG](CHANGELOG.md), son fonctionnement dans la [documentation](README.md), ses mesures détaillées dans les [plans archivés](doc/archives/) ou l’[historique](doc/archives/historique-roadmap.md).

## Où en est le projet

Le site est en production et répond à « ma ligne est-elle à l’heure ? », heure par heure puis course par course.

| Version | Ce qu’elle apporte | Livrée le |
|---|---|---|
| V1 | Grille horaire et retards estimés par TCL | 03/12/2026 |
| [V2](doc/archives/plan-v2.md) | Départ et arrivée mesurés par GPS | 11/12/2026 |
| [V3](doc/archives/plan-v3.md) | Retard à chaque arrêt d’une course | 16/12/2026 |
| [V4](doc/archives/plan-v4.md) | Carte d’une course et [écarts au tracé officiel](doc/archives/plan-deviations.md) | 22/12/2026 |

## À vérifier

- **Arrivées de la 115 à Bellecour** : presque jamais datées jusqu’au 24/12/2026, presque toutes depuis le 25/12. Si cela se confirme, corriger [`doc/api-donnees-grand-lyon.md`](doc/api-donnees-grand-lyon.md).
- **Correction de 48 s du repli GPS des bus** (`GPS_FALLBACK_BUS_CORRECTION_SEC`) : à remesurer si une version du GTFS change les marges de fin de parcours.
- **Où la ligne perd du temps** : relire les tronçons affichés après deux ou trois semaines normales de janvier 2027 ; décembre mêle grève, Fête des Lumières et vacances.

## Idées, par ordre d’intérêt

Aucune n’est décidée ; chacune commence par une mesure sur les données réelles.

1. **Arrêts sautés en milieu de ligne** : les marquer « non desservis », à partir des écarts au tracé relevés par GPS. Les extrémités (demi-tour, départ en cours de route) le sont déjà.
2. **Portions de ligne sans service** : afficher « service interrompu » au lieu d’une absence de données. TCL ne les décrit que dans le texte des alertes ; [Lyon Pocket](https://github.com/solal3105/alerte-tcl) en tire un fichier `coupures.json` (usage non commercial, source à citer).
3. **Comparer deux semaines au choix** : pour le réseau et pour chaque ligne, au-delà des 7 jours précédents déjà comparés à l’accueil. Utile une fois plusieurs semaines d’école normales en base ; reprendre les garde-fous de l’accueil (semaines complètes, part mesurée par GPS proche, vacances signalées) et dire pourquoi deux semaines ne se comparent pas.
4. **Contenu propre à chaque ligne** : quelques phrases de plus que le résumé actuel, utiles au lecteur et au référencement.
5. **Navettes de remplacement** (course absente du GTFS) : les rattacher à leur ligne et à l’heure de départ observée.
6. **Recalcul demandé depuis le site**, seulement si les recalculs deviennent fréquents : le site écrit une demande en base, un service du serveur la valide et l’exécute. Page authentifiée, hors d’Internet ; jamais de `sudo` ni d’accès à Docker pour le site.
7. **Archive des captures en `.jsonl`** : un fichier par jour en ajout continu, plus robuste à un arrêt brutal que des JSON séparés.

## Écarté, et pourquoi

| Idée | Raison |
|---|---|
| Suivi des véhicules en direct | D’autres applications le font ; l’apport du projet est l’historique de la ponctualité |
| Marquer les courses supprimées | Les lignes en grève sont déjà retirées du GTFS du jour ; ni les alertes (texte libre) ni le statut `CANCELLED` (courses qui ont roulé) ne sont fiables (étude du 28/12/2026, ci-dessous) |
| Corriger les départs estimés par un décalage fixe | Le biais varie trop d’une course à l’autre ; le GPS les mesure quand il existe |
| Recalculer novembre 2026 | GTFS de l’époque disponible seulement chez une source payante |
| Détecter les captures anormalement pauvres | Aucun cas sur 17 journées ; une grève serait prise pour une panne |
| Repérer par GPS les courses mal étiquetées | 0,1 à 0,2 % des courses suivies : gain marginal |
| Arrêt de demi-tour donné par le flux (`MonitoredCall`) | Ne retrouve le bon arrêt que dans 24 à 59 % des cas ; l’arrêt le plus proche au GPS est meilleur |
| Recaler la trace GPS sur les rues | Resterait une approximation, présentée de façon plus crédible |
| Fond de carte satellite | Reporté : le plan suffit pour lire une course |
| Données de bus-tracker.fr ou du GTFS-RT de `gtfsrt-tcl` | Dérivées des mêmes sources, sans garantie de disponibilité |
| Base managée, comptes utilisateurs | Inutiles tant que le site est public et en lecture seule |

**Étude des courses supprimées (28/12/2026)** : le 08/12, jour de grève, 36 lignes « Ne circule pas » n’avaient aucune course au GTFS, et les courses absentes du flux étaient presque toutes des scolaires JD. L’alerte de NAVI1 couvrait du 07 au 09/12 pour un arrêt à partir de 17:00 seulement. Sur 39 courses `CANCELLED` le 10/12, 36 ont roulé. Sur les lignes suivies, 9 à 11 % des courses n’ont que l’horaire théorique, grève ou non : rien ne sépare les supprimées de celles sans temps réel.
