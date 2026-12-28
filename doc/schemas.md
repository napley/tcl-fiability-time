# D’une annonce TCL à une couleur sur le site

## Vue générale

Ce que deviennent les quatre sources de données au cours du calcul d’une journée, jusqu’au site.

```mermaid
flowchart TD
    PAS["Passages annoncés<br/>E : estimé, T : théorique"]
    GTFS["GTFS en vigueur ce jour-là"]
    VM["Positions GPS des véhicules"]
    ALE["Alertes trafic"]

    MATCH["Rapprochement avec le GTFS<br/>même course, même ligne<br/>trip_schedule_for()"]
    DAY["Journée de service<br/>date du départ prévu<br/>service_date_for_trip()"]
    JOUR["Une fiche par course<br/>estimations de TCL<br/>aggregate_trip_journeys()"]
    MES["Départs et arrivées mesurés<br/>measure_service_date()"]
    MERGE["La mesure remplace l’estimation<br/>apply_measured_endpoints()"]
    SLOT["Créneau de l’heure de départ prévue<br/>aggregate_by_hour()"]
    ALEJ["Alertes de la journée<br/>extract_service_alerts()"]
    DB[("PostgreSQL")]
    SITE["Site<br/>couleurs : delayStatus()"]

    PAS --> MATCH
    GTFS --> MATCH
    MATCH --> DAY --> JOUR --> MERGE
    VM --> MES
    GTFS --> MES
    MES --> MERGE --> SLOT --> DB
    GTFS -->|"courses prévues"| SLOT
    ALE --> ALEJ --> DB
    DB --> SITE
```

## Suivre une course

Ces deux schémas suivent **la même course** : un bus de la C25 qui doit partir à 18:05 et arriver à 18:40 (exemple inventé). Le premier répond à « comment sait-on qu’il est arrivé 7 min en retard ? », le second à « comment ce retard apparaît-il à l’écran ? ».

🟦 donnée reçue ou enregistrée, 🟨 question et fonction qui y répond, 🟩 résultat pour notre bus. Les règles complètes sont dans [Calculs](calculs.md) et [Site](site.md).

### 1. Le calcul (Python) : comment connaît-on le retard ?

```mermaid
flowchart TD
    PAS["Annonces de TCL aux arrêts"]:::donnee
    GTFS["Horaires prévus (GTFS)"]:::donnee
    GPS["Positions GPS des bus"]:::donnee

    Q1["1. De quelle course parle l’annonce ?<br/>trip_schedule_for()"]:::question
    R1["Celle de 18:05, arrivée prévue 18:40"]:::resultat
    Q2["2. À quelle journée appartient-elle ?<br/>service_date_for_trip()"]:::question
    R2["Le 27/12, jour du départ prévu"]:::resultat

    Q3A["3b. Que dit le GPS ?<br/>measured_endpoints()"]:::question
    R3A["Parti 18:07, arrivé 18:47"]:::resultat
    Q3B["3a. Qu’annonçait TCL ?<br/>_endpoint_delays()"]:::question
    R3B["Départ 18:05, arrivée 18:45"]:::resultat

    Q4["4. Qui croire ?<br/>le GPS d’abord, sinon TCL<br/>apply_measured_endpoints()"]:::question
    R4["Départ +2 min, arrivée +7 min"]:::resultat
    Q5["5. Dans quelle case de la grille ?<br/>l’heure du départ prévu<br/>aggregate_by_hour()"]:::question
    R5["Créneau 18 h"]:::resultat
    BASE[("6. Enregistré en base<br/>import_rows()")]:::donnee

    PAS --> Q1
    GTFS --> Q1
    Q1 --> R1 --> Q2 --> R2 --> Q3B --> R3B --> Q4
    GPS --> Q3A --> R3A --> Q4
    Q4 --> R4 --> Q5 --> R5 --> BASE

    classDef donnee fill:#dbeafe,stroke:#2563eb,color:#0f172a
    classDef question fill:#fef9c3,stroke:#ca8a04,color:#0f172a
    classDef resultat fill:#dcfce7,stroke:#16a34a,color:#0f172a
```

Sans GPS ni annonce utilisable, l’arrivée est déduite de la dernière position connue (`gps_fallback_arrival`) ; à défaut, elle reste inconnue. Tous les cas sont dans l’[arbre de classement](calculs.md#classement-dune-course).

### 2. Le site (Next.js) : comment ce retard s’affiche-t-il ?

```mermaid
flowchart TD
    BASE[("Base de données")]:::donnee

    Q1["1. De quelle couleur est la case 18 h ?<br/>médiane des arrivées du créneau<br/>/api/stats, delayStatus()"]:::question
    R1["Médiane +6 min : case orange<br/>dans la grille"]:::resultat

    CLIC1(["clic sur la case"]):::clic
    Q2["2. Quelles courses dans ce créneau ?<br/>/api/trips, fetchTrips()"]:::question
    R2["Tableau des courses<br/>18:05 : départ +2, arrivée +7"]:::resultat

    CLIC2(["clic sur la course"]):::clic
    Q3["3. Où le bus a-t-il perdu du temps ?<br/>/api/trips/stops, fetchTripStops()"]:::question
    R3["Courbe du retard et liste des arrêts"]:::resultat
    Q4["4. Par où est-il passé ?<br/>/api/trips/shape, fetchTripShape()"]:::question
    R4["Carte : tronçons colorés,<br/>écarts au tracé officiel"]:::resultat

    BASE --> Q1 --> R1 --> CLIC1 --> Q2 --> R2 --> CLIC2
    CLIC2 --> Q3 --> R3
    CLIC2 --> Q4 --> R4

    classDef donnee fill:#dbeafe,stroke:#2563eb,color:#0f172a
    classDef question fill:#fef9c3,stroke:#ca8a04,color:#0f172a
    classDef resultat fill:#dcfce7,stroke:#16a34a,color:#0f172a
    classDef clic fill:#ffffff,stroke:#64748b,color:#0f172a
```
