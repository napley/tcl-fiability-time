import { cache } from 'react';
import { pool } from '@/lib/db';
import { ON_TIME_MAX_SEC } from '@/lib/delays';
import { earlyPassagesSql } from '@/lib/earlyPassages';
import { SUMMARY_DAYS, type LineSummaryData } from '@/lib/lineSummary';

/** Lignes présentes dans les statistiques, triées (même source que /api/lines). */
export async function listLineIds(): Promise<string[]> {
  const result = await pool.query<{ line_id: string }>(
    `SELECT DISTINCT line_id
     FROM hourly_line_stats
     WHERE btrim(line_id) <> ''
     ORDER BY line_id`,
  );
  return result.rows.map((row) => row.line_id);
}

/** Vrai si la ligne a des statistiques ; une erreur de base remonte à l'appelant. */
export async function lineExists(lineId: string): Promise<boolean> {
  const result = await pool.query(
    'SELECT 1 FROM hourly_line_stats WHERE line_id = $1 LIMIT 1',
    [lineId],
  );
  return (result.rowCount ?? 0) > 0;
}

// Sitemap : lignes avec au moins une arrivée mesurée ou estimée sur les 30 dernières
// journées calculées (les lignes sans temps réel, scolaires JD comprises, n'y sont pas).
export const SITEMAP_REALTIME_DAYS = 30;

export async function listRealtimeLineIds(): Promise<string[]> {
  const result = await pool.query<{ line_id: string }>(
    `SELECT line_id
     FROM trip_journeys
     WHERE service_date > (SELECT max(service_date) FROM trip_journeys) - $1::int
       AND end_delay_sec IS NOT NULL
       AND NOT is_suspect
     GROUP BY line_id
     ORDER BY line_id`,
    [SITEMAP_REALTIME_DAYS],
  );
  return result.rows.map((row) => row.line_id);
}

// Liens de bas de page : la requête parcourt 30 journées de courses, alors que la liste ne
// change qu'au calcul quotidien. Gardée en mémoire du serveur, oubliée en cas d'erreur.
const LINE_LINKS_TTL_MS = 60 * 60 * 1000;
let lineLinks: { expires: number; lineIds: Promise<string[]> } | null = null;

export function cachedRealtimeLineIds(): Promise<string[]> {
  if (!lineLinks || lineLinks.expires <= Date.now()) {
    const entry = { expires: Date.now() + LINE_LINKS_TTL_MS, lineIds: listRealtimeLineIds() };
    lineLinks = entry;
    entry.lineIds.catch(() => {
      if (lineLinks === entry) lineLinks = null;
    });
  }
  return lineLinks.lineIds;
}

type SummaryRow = {
  first_date: string;
  last_date: string;
  day_count: number;
  planned_trips: number;
  arrival_trips: number;
  on_time_trips: number;
  gps_arrival_trips: number;
  median_end_delay_sec: number | null;
};

type DirectionRow = {
  direction_id: string;
  planned_trips: number;
  arrival_trips: number;
  stop_count: number | null;
  scheduled_sec: number | null;
  measured_sec: number | null;
  measured_trips: number | null;
};

const RECENT_DAYS_SQL = `
  SELECT DISTINCT service_date
  FROM hourly_line_stats
  WHERE line_id = $1
  ORDER BY service_date DESC
  LIMIT $2`;

/**
 * Courses par terminus et trajet le plus courant de chacun (suite d'arrêts des courses suivies),
 * hors annonces incohérentes et trajets modifiés. Temps réel : courses mesurées par GPS aux deux
 * bouts seulement, un départ estimé reprenant souvent l'heure prévue.
 */
const DIRECTIONS_SQL = `
  WITH recent AS (${RECENT_DAYS_SQL}
  ), totaux AS (
    SELECT direction_id, count(*)::int AS planned_trips,
           count(end_delay_sec) FILTER (WHERE NOT is_suspect)::int AS arrival_trips
    FROM trip_journeys
    WHERE line_id = $1 AND service_date IN (SELECT service_date FROM recent)
    GROUP BY direction_id
  ), courses AS (
    SELECT direction_id, arrets.stop_ids, fiche.scheduled_duration_sec,
           CASE WHEN fiche.start_delay_source = 'mesure' AND fiche.end_delay_source = 'mesure'
             THEN fiche.effective_duration_sec END AS measured_duration_sec
    FROM trip_stop_delays AS arrets
    JOIN trip_journeys AS fiche USING (service_date, line_id, direction_id, hour_slot, trip_id)
    WHERE line_id = $1
      AND service_date IN (SELECT service_date FROM recent)
      AND NOT fiche.is_suspect
      AND NOT fiche.route_modified
  ), motifs AS (
    SELECT direction_id, stop_ids, count(*) AS trip_count,
           round(percentile_cont(0.5) WITHIN GROUP (ORDER BY scheduled_duration_sec))::int AS scheduled_sec,
           round(percentile_cont(0.5) WITHIN GROUP (ORDER BY measured_duration_sec))::int AS measured_sec,
           count(measured_duration_sec)::int AS measured_trips
    FROM courses
    GROUP BY direction_id, stop_ids
  ), principaux AS (
    SELECT DISTINCT ON (direction_id) direction_id, scheduled_sec, measured_sec, measured_trips,
           (SELECT count(DISTINCT stop_id)::int FROM unnest(stop_ids) AS arret(stop_id)) AS stop_count
    FROM motifs
    ORDER BY direction_id, trip_count DESC, cardinality(stop_ids) DESC
  )
  SELECT totaux.direction_id, planned_trips, arrival_trips, stop_count, scheduled_sec, measured_sec, measured_trips
  FROM totaux
  LEFT JOIN principaux ON principaux.direction_id = totaux.direction_id
  ORDER BY planned_trips DESC, totaux.direction_id`;

/** Résumé des SUMMARY_DAYS dernières journées calculées de la ligne, null sans données. */
export const loadLineSummary = cache(async (lineId: string): Promise<LineSummaryData | null> => {
  const [result, directions, early] = await Promise.all([pool.query<SummaryRow>(
    `WITH recent AS (${RECENT_DAYS_SQL}
     )
     SELECT
       to_char(min(journeys.service_date), 'YYYY-MM-DD') AS first_date,
       to_char(max(journeys.service_date), 'YYYY-MM-DD') AS last_date,
       count(DISTINCT journeys.service_date)::int AS day_count,
       count(*)::int AS planned_trips,
       count(journeys.end_delay_sec) FILTER (WHERE NOT journeys.is_suspect)::int AS arrival_trips,
       count(*) FILTER (WHERE abs(journeys.end_delay_sec) <= $3 AND NOT journeys.is_suspect)::int
         AS on_time_trips,
       count(*) FILTER (WHERE journeys.end_delay_source = 'mesure' AND journeys.end_delay_sec IS NOT NULL
         AND NOT journeys.is_suspect)::int AS gps_arrival_trips,
       round(percentile_cont(0.5) WITHIN GROUP (ORDER BY journeys.end_delay_sec)
         FILTER (WHERE journeys.end_delay_sec IS NOT NULL AND NOT journeys.is_suspect))::int
         AS median_end_delay_sec
     FROM trip_journeys AS journeys
     WHERE journeys.line_id = $1
       AND journeys.service_date IN (SELECT service_date FROM recent)`,
    [lineId, SUMMARY_DAYS, ON_TIME_MAX_SEC],
  ), pool.query<DirectionRow>(DIRECTIONS_SQL, [lineId, SUMMARY_DAYS]),
  pool.query<{ passages: number; early_passages: number }>(
    `WITH recent AS (${RECENT_DAYS_SQL}
     )
     SELECT count(*)::int AS passages, count(*) FILTER (WHERE early)::int AS early_passages
     FROM (${earlyPassagesSql('arrets.line_id = $1 AND arrets.service_date IN (SELECT service_date FROM recent)')}
     ) AS passages`,
    [lineId, SUMMARY_DAYS],
  )]);
  const row = result.rows[0];
  if (!row || !row.first_date || row.planned_trips === 0) return null;
  return {
    lineId,
    firstDate: row.first_date,
    lastDate: row.last_date,
    dayCount: row.day_count,
    plannedTrips: row.planned_trips,
    arrivalTrips: row.arrival_trips,
    onTimeTrips: row.on_time_trips,
    gpsArrivalTrips: row.gps_arrival_trips,
    medianEndDelaySec: row.median_end_delay_sec,
    early: { passages: early.rows[0].passages, earlyPassages: early.rows[0].early_passages },
    directions: directions.rows.map((direction) => ({
      directionId: direction.direction_id,
      plannedTrips: direction.planned_trips,
      arrivalTrips: direction.arrival_trips,
      route: direction.stop_count === null ? null : {
        stopCount: direction.stop_count,
        scheduledSec: direction.scheduled_sec,
        measuredSec: direction.measured_sec,
        measuredTrips: direction.measured_trips ?? 0,
      },
    })),
  };
});
