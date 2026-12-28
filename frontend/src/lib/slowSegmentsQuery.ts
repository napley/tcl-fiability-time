import { pool } from '@/lib/db';
import { DRIFT_STEADY_MAX_SEC } from '@/lib/delays';
import {
  EVENING_PEAK,
  groupSlowSegments,
  isSchoolHoliday,
  MORNING_PEAK,
  SLOW_SEGMENTS_MAX_DRIFT_SEC,
  SLOW_SEGMENTS_MIN_TRIPS,
  slowSegmentDates,
  type SegmentRow,
} from '@/lib/slowSegments';
import type { SlowSegmentsResponse } from '@/types';

/**
 * Temps perdu entre deux arrêts consécutifs datés, courses mesurées par GPS seulement. Le
 * premier tronçon daté d'une course est écarté : le départ, daté à la sortie d'un rayon de
 * 250 m, le ferait paraître plus court. Un tronçon commun à plusieurs terminus est rangé sous
 * le plus fréquent.
 */
const SEGMENTS_SQL = `
  WITH arrets AS (
    SELECT course.direction_id, arret.stop_id, arret.delay_sec, arret.rang,
           ((arret.scheduled_sec % 86400) / 3600) AS heure,
           min(arret.rang) FILTER (WHERE arret.delay_sec IS NOT NULL) OVER course_entiere AS premier,
           lead(arret.stop_id) OVER suite AS next_stop_id,
           lead(arret.delay_sec) OVER suite AS next_delay_sec
    FROM trip_stop_delays AS course
    CROSS JOIN LATERAL unnest(course.stop_ids, course.scheduled_sec, course.delay_sec)
      WITH ORDINALITY AS arret(stop_id, scheduled_sec, delay_sec, rang)
    WHERE course.line_id = $1
      AND course.service_date = ANY($2::date[])
      AND course.source = 'mesure'
    WINDOW course_entiere AS (
             PARTITION BY course.service_date, course.direction_id, course.hour_slot, course.trip_id),
           suite AS (
             PARTITION BY course.service_date, course.direction_id, course.hour_slot, course.trip_id
             ORDER BY arret.rang)
  ), troncons AS (
    SELECT direction_id, stop_id, next_stop_id, heure,
           greatest(least(next_delay_sec - delay_sec, $3::int), -$3::int) AS perte
    FROM arrets
    WHERE delay_sec IS NOT NULL AND next_delay_sec IS NOT NULL AND rang > premier
  ), moyennes AS (
    SELECT mode() WITHIN GROUP (ORDER BY direction_id) AS direction_id,
           stop_id, next_stop_id,
           count(*)::int AS trip_count,
           avg(perte)::float8 AS mean_sec,
           avg((perte > $4::int)::int)::float8 AS slow_share,
           count(*) FILTER (WHERE heure >= $5::int AND heure < $6::int)::int AS morning_count,
           (avg(perte) FILTER (WHERE heure >= $5::int AND heure < $6::int))::float8 AS morning_sec,
           count(*) FILTER (WHERE heure >= $7::int AND heure < $8::int)::int AS evening_count,
           (avg(perte) FILTER (WHERE heure >= $7::int AND heure < $8::int))::float8 AS evening_sec
    FROM troncons
    GROUP BY stop_id, next_stop_id
    HAVING count(*) >= $9::int
  )
  SELECT moyennes.direction_id,
         COALESCE(depart.stop_name, moyennes.stop_id) AS from_name,
         COALESCE(arrivee.stop_name, moyennes.next_stop_id) AS to_name,
         trip_count, mean_sec, slow_share, morning_count, morning_sec, evening_count, evening_sec
  FROM moyennes
  LEFT JOIN stops AS depart ON depart.stop_id = moyennes.stop_id
  LEFT JOIN stops AS arrivee ON arrivee.stop_id = moyennes.next_stop_id`;

async function loadSlowSegments(lineId: string): Promise<SlowSegmentsResponse> {
  const latest = await pool.query<{ last_date: string | null }>(
    `SELECT to_char(max(service_date), 'YYYY-MM-DD') AS last_date FROM trip_stop_delays`,
  );
  const lastDate = latest.rows[0]?.last_date;
  const dates = lastDate ? slowSegmentDates(lastDate) : [];
  const [days, segments] = await Promise.all([
    pool.query<{ service_date: string }>(
      `SELECT DISTINCT to_char(service_date, 'YYYY-MM-DD') AS service_date
       FROM trip_stop_delays
       WHERE line_id = $1 AND service_date = ANY($2::date[]) AND source = 'mesure'
       ORDER BY 1`,
      [lineId, dates],
    ),
    pool.query<SegmentRow>(SEGMENTS_SQL, [
      lineId, dates, SLOW_SEGMENTS_MAX_DRIFT_SEC, DRIFT_STEADY_MAX_SEC,
      MORNING_PEAK.from, MORNING_PEAK.to, EVENING_PEAK.from, EVENING_PEAK.to, SLOW_SEGMENTS_MIN_TRIPS,
    ]),
  ]);
  const measuredDates = days.rows.map((row) => row.service_date);
  return {
    lineId,
    firstDate: measuredDates[0] ?? null,
    lastDate: measuredDates.at(-1) ?? null,
    dayCount: measuredDates.length,
    schoolHolidayCount: measuredDates.filter(isSchoolHoliday).length,
    evaluatedSegments: segments.rows.length,
    groups: groupSlowSegments(segments.rows),
  };
}

// La requête lit plusieurs semaines de courses alors que le résultat ne change qu'au calcul
// quotidien : gardée une heure en mémoire par ligne, oubliée en cas d'erreur. Nombre d'entrées
// borné : le paramètre `line` est libre.
const TTL_MS = 60 * 60 * 1000;
const MAX_ENTRIES = 300;
const entries = new Map<string, { expires: number; response: Promise<SlowSegmentsResponse> }>();

export function cachedSlowSegments(lineId: string): Promise<SlowSegmentsResponse> {
  const known = entries.get(lineId);
  if (known && known.expires > Date.now()) return known.response;
  entries.delete(lineId);
  if (entries.size >= MAX_ENTRIES) entries.delete(entries.keys().next().value as string);
  const entry = { expires: Date.now() + TTL_MS, response: loadSlowSegments(lineId) };
  entries.set(lineId, entry);
  entry.response.catch(() => {
    if (entries.get(lineId) === entry) entries.delete(lineId);
  });
  return entry.response;
}
