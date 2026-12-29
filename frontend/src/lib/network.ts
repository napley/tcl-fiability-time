import { pool } from '@/lib/db';
import { ON_TIME_MAX_SEC } from '@/lib/delays';
import { earlyPassagesSql } from '@/lib/earlyPassages';
import { cachedByLine } from '@/lib/lineCache';
import { NETWORK_DAYS, networkKind, networkViews, type NetworkKind, type NetworkRow, type NetworkView } from '@/lib/networkSummary';

const RECENT_SQL = 'service_date > (SELECT max(service_date) FROM trip_journeys) - $1::int';

/** Courses par ligne et par jour, additionnées ensuite ; mêmes règles que `loadLineSummary`. */
const COUNTS_SQL = `
  SELECT line_id AS "lineId",
         to_char(service_date, 'YYYY-MM-DD') AS date,
         count(*)::int AS "plannedTrips",
         count(end_delay_sec) FILTER (WHERE NOT is_suspect)::int AS "arrivalTrips",
         count(*) FILTER (WHERE abs(end_delay_sec) <= $2::int AND NOT is_suspect)::int AS "onTimeTrips",
         count(*) FILTER (WHERE end_delay_sec > $2::int AND NOT is_suspect)::int AS "lateTrips",
         count(*) FILTER (WHERE end_delay_source = 'mesure' AND end_delay_sec IS NOT NULL
           AND NOT is_suspect)::int AS "gpsArrivalTrips"
  FROM trip_journeys
  WHERE ${RECENT_SQL}
  GROUP BY line_id, trip_journeys.service_date`;

/** Écart médian par famille de lignes (`$2` lignes, `$3` leur famille), et toutes ensemble. */
const MEDIAN_SQL = `
  SELECT coalesce(kinds.kind, 'all') AS kind,
         round(percentile_cont(0.5) WITHIN GROUP (ORDER BY end_delay_sec))::int AS median_end_delay_sec
  FROM trip_journeys
  JOIN unnest($2::text[], $3::text[]) AS kinds(line_id, kind) USING (line_id)
  WHERE ${RECENT_SQL}
    AND end_delay_sec IS NOT NULL
    AND NOT is_suspect
  GROUP BY GROUPING SETS ((kinds.kind), ())`;

/** Passages en avance aux arrêts, par ligne. */
const EARLY_SQL = `
  SELECT line_id AS "lineId", count(*)::int AS passages, count(*) FILTER (WHERE early)::int AS "earlyPassages"
  FROM (${earlyPassagesSql(`arrets.${RECENT_SQL}`)}
  ) AS passages
  GROUP BY line_id`;

async function loadNetwork(): Promise<NetworkView[]> {
  const [counts, early] = await Promise.all([
    pool.query<NetworkRow>(COUNTS_SQL, [2 * NETWORK_DAYS, ON_TIME_MAX_SEC]),
    pool.query<{ lineId: string; passages: number; earlyPassages: number }>(EARLY_SQL, [NETWORK_DAYS]),
  ]);
  const lineIds = [...new Set(counts.rows.map(({ lineId }) => lineId))];
  const medians = await pool.query<{ kind: NetworkKind; median_end_delay_sec: number | null }>(
    MEDIAN_SQL, [NETWORK_DAYS, lineIds, lineIds.map(networkKind)]);
  return networkViews(
    counts.rows, new Map(medians.rows.map((row) => [row.kind, row.median_end_delay_sec])), early.rows);
}

const cached = cachedByLine(loadNetwork);

/** État du réseau, gardé une heure en mémoire du serveur. */
export const cachedNetwork = () => cached('');
