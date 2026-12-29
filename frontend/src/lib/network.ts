import { pool } from '@/lib/db';
import { ON_TIME_MAX_SEC } from '@/lib/delays';
import { earlyPassagesSql } from '@/lib/earlyPassages';
import { cachedByLine } from '@/lib/lineCache';
import { NETWORK_DAYS, networkCard, type NetworkCard } from '@/lib/networkSummary';

type CountRow = {
  line_id: string;
  service_date: string;
  planned_trips: number;
  arrival_trips: number;
  on_time_trips: number;
  late_trips: number;
  gps_arrival_trips: number;
};

const RECENT_SQL = 'service_date > (SELECT max(service_date) FROM trip_journeys) - $1::int';

/** Courses par ligne et par jour, additionnées ensuite ; mêmes règles que `loadLineSummary`. */
const COUNTS_SQL = `
  SELECT line_id,
         to_char(service_date, 'YYYY-MM-DD') AS service_date,
         count(*)::int AS planned_trips,
         count(end_delay_sec) FILTER (WHERE NOT is_suspect)::int AS arrival_trips,
         count(*) FILTER (WHERE abs(end_delay_sec) <= $2::int AND NOT is_suspect)::int AS on_time_trips,
         count(*) FILTER (WHERE end_delay_sec > $2::int AND NOT is_suspect)::int AS late_trips,
         count(*) FILTER (WHERE end_delay_source = 'mesure' AND end_delay_sec IS NOT NULL
           AND NOT is_suspect)::int AS gps_arrival_trips
  FROM trip_journeys
  WHERE ${RECENT_SQL}
  GROUP BY line_id, trip_journeys.service_date`;

const MEDIAN_SQL = `
  SELECT round(percentile_cont(0.5) WITHIN GROUP (ORDER BY end_delay_sec))::int AS median_end_delay_sec
  FROM trip_journeys
  WHERE ${RECENT_SQL}
    AND end_delay_sec IS NOT NULL
    AND NOT is_suspect`;

/** Passages en avance aux arrêts, par ligne. */
const EARLY_SQL = `
  SELECT line_id, count(*)::int AS passages, count(*) FILTER (WHERE early)::int AS early_passages
  FROM (${earlyPassagesSql(`arrets.${RECENT_SQL}`)}
  ) AS passages
  GROUP BY line_id`;

function addUp(rows: CountRow[]) {
  const sum = (key: 'planned_trips' | 'arrival_trips' | 'on_time_trips' | 'late_trips' | 'gps_arrival_trips') => (
    rows.reduce((total, row) => total + row[key], 0));
  return {
    plannedTrips: sum('planned_trips'),
    arrivalTrips: sum('arrival_trips'),
    onTimeTrips: sum('on_time_trips'),
    lateTrips: sum('late_trips'),
    gpsArrivalTrips: sum('gps_arrival_trips'),
  };
}

async function loadNetwork(): Promise<NetworkCard | null> {
  const [counts, median, early] = await Promise.all([
    pool.query<CountRow>(COUNTS_SQL, [NETWORK_DAYS, ON_TIME_MAX_SEC]),
    pool.query<{ median_end_delay_sec: number | null }>(MEDIAN_SQL, [NETWORK_DAYS]),
    pool.query<{ line_id: string; passages: number; early_passages: number }>(EARLY_SQL, [NETWORK_DAYS]),
  ]);
  const byLine = Map.groupBy(counts.rows, (row) => row.line_id);
  // Lignes sans aucune arrivée connue (métro, scolaires…) : hors du total des courses prévues.
  const lines = [...byLine].map(([lineId, rows]) => ({ lineId, ...addUp(rows) }))
    .filter(({ arrivalTrips }) => arrivalTrips > 0);
  const followed = new Set(lines.map(({ lineId }) => lineId));
  const byDay = Map.groupBy(counts.rows.filter((row) => followed.has(row.line_id)), (row) => row.service_date);
  return networkCard({
    medianEndDelaySec: median.rows[0]?.median_end_delay_sec ?? null,
    days: [...byDay].map(([date, rows]) => ({ date, ...addUp(rows) })).sort((a, b) => a.date.localeCompare(b.date)),
    lines,
    early: early.rows.map((row) => ({ lineId: row.line_id, passages: row.passages, earlyPassages: row.early_passages })),
  });
}

const cached = cachedByLine(loadNetwork);

/** État du réseau, gardé une heure en mémoire du serveur. */
export const cachedNetwork = () => cached('');
