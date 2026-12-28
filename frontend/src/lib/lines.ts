import { cache } from 'react';
import { pool } from '@/lib/db';
import { ON_TIME_MAX_SEC } from '@/lib/delays';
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
  directions: string[] | null;
};

/** Résumé des SUMMARY_DAYS dernières journées calculées de la ligne, null sans données. */
export const loadLineSummary = cache(async (lineId: string): Promise<LineSummaryData | null> => {
  const result = await pool.query<SummaryRow>(
    `WITH recent AS (
       SELECT DISTINCT service_date
       FROM hourly_line_stats
       WHERE line_id = $1
       ORDER BY service_date DESC
       LIMIT $2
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
         AS median_end_delay_sec,
       array_agg(DISTINCT journeys.direction_id ORDER BY journeys.direction_id) AS directions
     FROM trip_journeys AS journeys
     WHERE journeys.line_id = $1
       AND journeys.service_date IN (SELECT service_date FROM recent)`,
    [lineId, SUMMARY_DAYS, ON_TIME_MAX_SEC],
  );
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
    directions: row.directions ?? [],
  };
});
