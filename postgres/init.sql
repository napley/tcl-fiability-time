CREATE TABLE IF NOT EXISTS hourly_line_stats (
    service_date DATE NOT NULL,
    line_id TEXT NOT NULL CHECK (btrim(line_id) <> ''),
    direction_id TEXT NOT NULL CHECK (btrim(direction_id) <> ''),
    hour_slot SMALLINT NOT NULL CHECK (hour_slot BETWEEN 0 AND 23),
    trip_count INTEGER NOT NULL CHECK (trip_count >= 0),
    scheduled_trip_count INTEGER NOT NULL DEFAULT 0 CHECK (scheduled_trip_count >= 0),
    observation_count INTEGER NOT NULL CHECK (observation_count >= 0),
    median_delay_sec INTEGER NOT NULL,
    p90_delay_sec INTEGER NOT NULL,
    on_time_ratio NUMERIC(4,2) NOT NULL CHECK (on_time_ratio BETWEEN 0 AND 1),
    status_color TEXT NOT NULL CHECK (status_color IN ('bleu', 'vert', 'orange', 'rouge', 'indisponible')),
    has_alert BOOLEAN NOT NULL DEFAULT FALSE,
    alert_label TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (service_date, line_id, direction_id, hour_slot),
    CHECK (trip_count <= observation_count),
    CHECK (p90_delay_sec >= median_delay_sec)
);

CREATE INDEX IF NOT EXISTS idx_hourly_line_stats_line_date
    ON hourly_line_stats (line_id, service_date DESC);

CREATE TABLE IF NOT EXISTS service_alerts (
    alert_id TEXT PRIMARY KEY CHECK (btrim(alert_id) <> ''),
    starts_at TIMESTAMP,
    ends_at TIMESTAMP,
    cause TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    affected_lines TEXT[] NOT NULL DEFAULT '{}',
    severity TEXT NOT NULL DEFAULT '',
    message TEXT NOT NULL DEFAULT '',
    CHECK (starts_at IS NULL OR ends_at IS NULL OR ends_at >= starts_at)
);

CREATE INDEX IF NOT EXISTS idx_service_alerts_affected_lines
    ON service_alerts USING GIN (affected_lines);

CREATE INDEX IF NOT EXISTS idx_service_alerts_period
    ON service_alerts (starts_at, ends_at);

CREATE TABLE IF NOT EXISTS trip_journeys (
    service_date DATE NOT NULL,
    line_id TEXT NOT NULL CHECK (btrim(line_id) <> ''),
    direction_id TEXT NOT NULL CHECK (btrim(direction_id) <> ''),
    hour_slot SMALLINT NOT NULL CHECK (hour_slot BETWEEN 0 AND 23),
    departure_time_sec INTEGER CHECK (departure_time_sec >= 0),
    trip_id TEXT NOT NULL CHECK (btrim(trip_id) <> ''),
    vehicle_label TEXT NOT NULL CHECK (btrim(vehicle_label) <> ''),
    start_stop_id TEXT,
    end_stop_id TEXT,
    scheduled_duration_sec INTEGER CHECK (scheduled_duration_sec >= 0),
    effective_duration_sec INTEGER CHECK (effective_duration_sec >= 0),
    duration_delta_sec INTEGER,
    start_delay_sec INTEGER,
    end_delay_sec INTEGER,
    is_observed BOOLEAN NOT NULL DEFAULT TRUE,
    -- Arrêts où les retards ont été estimés (terminus ou arrêt voisin)
    start_delay_stop_id TEXT,
    end_delay_stop_id TEXT,
    -- Durée prévue entre l'arrêt d'estimation de l'arrivée et le terminus
    end_delay_lead_sec INTEGER CHECK (end_delay_lead_sec >= 0),
    -- Annonce incohérente (avance de plus de 20 min) : conservée, hors statistiques
    is_suspect BOOLEAN NOT NULL DEFAULT FALSE,
    -- V2 : source des retards (position des véhicules ou estimation du flux) et
    -- estimation gardée à côté de la mesure ; NULL avant le recalcul (estimation) ;
    -- repli_gps : arrivée estimée d'après la dernière position GPS (repli de dernière chance)
    start_delay_source TEXT CHECK (start_delay_source IN ('mesure', 'estimation')),
    end_delay_source TEXT CHECK (end_delay_source IN ('mesure', 'estimation', 'repli_gps')),
    start_delay_estimate_sec INTEGER,
    end_delay_estimate_sec INTEGER,
    -- Trajet modifié (demi-tour avant le terminus ou départ en cours de route, mesuré par
    -- la position du véhicule) : la fiche décrit la partie desservie ; décalage prévu de
    -- son premier arrêt par rapport au départ de la course
    route_modified BOOLEAN NOT NULL DEFAULT FALSE,
    served_start_offset_sec INTEGER NOT NULL DEFAULT 0 CHECK (served_start_offset_sec >= 0),
    PRIMARY KEY (service_date, line_id, direction_id, hour_slot, trip_id),
    CHECK (effective_duration_sec IS NULL OR scheduled_duration_sec IS NOT NULL),
    CHECK (
        (effective_duration_sec IS NULL AND duration_delta_sec IS NULL)
        OR duration_delta_sec = effective_duration_sec - scheduled_duration_sec
    )
);

CREATE INDEX IF NOT EXISTS idx_trip_journeys_lookup
    ON trip_journeys (line_id, service_date, hour_slot, direction_id);

-- V3 : retards à chaque arrêt d'une course, une ligne par fiche de trip_journeys qui en a
-- (même clé), tableaux alignés sur les arrêts prévus ; source unique par course (positions
-- GPS interpolées ou estimations du flux) ; un élément NULL de delay_sec : retard inconnu
CREATE TABLE IF NOT EXISTS trip_stop_delays (
    service_date DATE NOT NULL,
    line_id TEXT NOT NULL,
    direction_id TEXT NOT NULL,
    hour_slot SMALLINT NOT NULL,
    trip_id TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('mesure', 'estimation')),
    stop_ids TEXT[] NOT NULL,
    scheduled_sec INTEGER[] NOT NULL,
    delay_sec INTEGER[] NOT NULL,           -- éléments NULL : retard inconnu à cet arrêt
    detours JSONB,                          -- écarts au tracé officiel relevés par GPS ; NULL : aucun
    PRIMARY KEY (service_date, line_id, direction_id, hour_slot, trip_id),
    CHECK (cardinality(stop_ids) = cardinality(scheduled_sec)),
    CHECK (cardinality(stop_ids) = cardinality(delay_sec))
);

-- V3 : référentiel des arrêts (GTFS en vigueur, mis à jour à chaque import) ; coordonnées
-- NULL si le GTFS ne les renseigne pas
CREATE TABLE IF NOT EXISTS stops (
    stop_id TEXT PRIMARY KEY,
    stop_name TEXT NOT NULL,
    stop_lat DOUBLE PRECISION,
    stop_lon DOUBLE PRECISION,
    parent_station TEXT
);

-- V4 : tronçons d'un motif de course (suite d'arrêts) pour la carte, par version des tracés
-- WFS (jour de la version) ; stops_key = md5(array_to_string(stop_ids, '|')) ; segments :
-- un tronçon par paire d'arrêts, {"coordinates": [[lon, lat], …], "on_route": bool} ; gid
-- NULL : aucun tracé convenable, segments droits (scripts/pattern_shapes.py)
CREATE TABLE IF NOT EXISTS pattern_shapes (
    stops_key TEXT NOT NULL,
    valid_from DATE NOT NULL,
    line TEXT NOT NULL,
    gid TEXT,
    segments JSONB NOT NULL,
    PRIMARY KEY (stops_key, valid_from)
);

-- Mesure d'audience (doc/site.md, « Mesure d’audience ») : compteurs agrégés par jour (heure de Paris),
-- écrits par le frontend ; consulted_date NULL pour les visites et les lignes
CREATE TABLE IF NOT EXISTS site_audience (
    day DATE NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('visite', 'ligne', 'journee', 'course', 'carte')),
    line_id TEXT NOT NULL DEFAULT '',
    consulted_date DATE,
    count INTEGER NOT NULL CHECK (count > 0),
    UNIQUE NULLS NOT DISTINCT (day, kind, line_id, consulted_date)
);

CREATE TABLE IF NOT EXISTS collection_gaps (
    gap_start_at TIMESTAMPTZ NOT NULL,
    gap_end_at TIMESTAMPTZ NOT NULL,
    duration_seconds INTEGER NOT NULL CHECK (duration_seconds > 0),
    -- 'collecte' : serveur ou collecteur arrêté ; 'api' : appels à l'API en échec ;
    -- 'flux_vide' : flux temps réel vide alors que des courses sont prévues
    cause TEXT NOT NULL DEFAULT 'collecte'
        CONSTRAINT collection_gaps_cause_check CHECK (cause IN ('collecte', 'api', 'flux_vide')),
    PRIMARY KEY (gap_start_at, gap_end_at),
    CHECK (gap_end_at > gap_start_at)
);

CREATE TABLE IF NOT EXISTS planned_offer (
    service_date DATE NOT NULL,
    line_id TEXT NOT NULL CHECK (btrim(line_id) <> ''),
    -- Courses prévues ce jour-là par la version du GTFS du calcul, et par la version en
    -- vigueur une semaine avant (référence, NULL sans version assez ancienne) :
    -- scripts/planned_offer.py
    planned_trip_count INTEGER NOT NULL CHECK (planned_trip_count >= 0),
    reference_trip_count INTEGER CHECK (reference_trip_count >= 0),
    gtfs_first_seen DATE NOT NULL,
    reference_first_seen DATE,
    PRIMARY KEY (service_date, line_id),
    CHECK ((reference_trip_count IS NULL) = (reference_first_seen IS NULL))
);

CREATE TABLE IF NOT EXISTS service_date_imports (
    -- Dernier calcul de chaque journée par le pipeline journalier et version du GTFS
    -- utilisée (NULL sans historique des versions) : encart « Les données du projet »
    service_date DATE PRIMARY KEY,
    imported_at TIMESTAMPTZ NOT NULL,
    gtfs_first_seen DATE,
    gtfs_sha256 TEXT
);

CREATE TABLE IF NOT EXISTS task_runs (
    task TEXT PRIMARY KEY CHECK (task IN ('collect', 'collect-vehicles', 'aggregate')),
    last_success_at TIMESTAMPTZ,
    last_attempt_at TIMESTAMPTZ,
    last_attempt_ok BOOLEAN
);
