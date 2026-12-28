import { pool } from '@/lib/db';
import { cachedByLine } from '@/lib/lineCache';
import { lineMapEnds, lineMapSections, type LinePatternRow } from '@/lib/slowSegmentsMap';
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
import type { LineMapResponse, SlowSegmentsResponse } from '@/types';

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
           count(*) FILTER (WHERE heure >= $4::int AND heure < $5::int)::int AS morning_count,
           (avg(perte) FILTER (WHERE heure >= $4::int AND heure < $5::int))::float8 AS morning_sec,
           count(*) FILTER (WHERE heure >= $6::int AND heure < $7::int)::int AS evening_count,
           (avg(perte) FILTER (WHERE heure >= $6::int AND heure < $7::int))::float8 AS evening_sec
    FROM troncons
    GROUP BY stop_id, next_stop_id
    HAVING count(*) >= $8::int
  )
  SELECT moyennes.direction_id,
         moyennes.stop_id AS from_stop_id,
         moyennes.next_stop_id AS to_stop_id,
         COALESCE(depart.stop_name, moyennes.stop_id) AS from_name,
         COALESCE(arrivee.stop_name, moyennes.next_stop_id) AS to_name,
         trip_count, mean_sec, morning_count, morning_sec, evening_count, evening_sec
  FROM moyennes
  LEFT JOIN stops AS depart ON depart.stop_id = moyennes.stop_id
  LEFT JOIN stops AS arrivee ON arrivee.stop_id = moyennes.next_stop_id`;

/** Journées retenues, d'après la dernière journée calculée du réseau. */
async function measuredPeriod(): Promise<{ lastDate: string | null; dates: string[] }> {
  const latest = await pool.query<{ last_date: string | null }>(
    `SELECT to_char(max(service_date), 'YYYY-MM-DD') AS last_date FROM trip_stop_delays`,
  );
  const lastDate = latest.rows[0]?.last_date ?? null;
  return { lastDate, dates: lastDate ? slowSegmentDates(lastDate) : [] };
}

async function loadSlowSegments(lineId: string): Promise<SlowSegmentsResponse> {
  const { dates } = await measuredPeriod();
  const [days, segments] = await Promise.all([
    pool.query<{ service_date: string }>(
      `SELECT DISTINCT to_char(service_date, 'YYYY-MM-DD') AS service_date
       FROM trip_stop_delays
       WHERE line_id = $1 AND service_date = ANY($2::date[]) AND source = 'mesure'
       ORDER BY 1`,
      [lineId, dates],
    ),
    pool.query<SegmentRow>(SEGMENTS_SQL, [
      lineId, dates, SLOW_SEGMENTS_MAX_DRIFT_SEC,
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

export const cachedSlowSegments = cachedByLine(loadSlowSegments);

/**
 * Tracé officiel de la ligne vers chaque terminus de l'encart : motifs (suites d'arrêts) des courses mesurées sur
 * la même période, avec leurs tronçons de `pattern_shapes` dans la version la plus récente en
 * vigueur, sinon la plus proche après (comme /api/trips/shape).
 */
async function loadLineMap(lineId: string): Promise<LineMapResponse> {
  const [{ groups }, { lastDate, dates }] = await Promise.all([cachedSlowSegments(lineId), measuredPeriod()]);
  const patterns = await pool.query<LinePatternRow & { direction_id: string }>(
    `WITH motifs AS (
       SELECT direction_id, stop_ids, count(*)::int AS trip_count
       FROM trip_stop_delays
       WHERE line_id = $1 AND service_date = ANY($2::date[]) AND source = 'mesure'
       GROUP BY direction_id, stop_ids
     )
     SELECT motifs.direction_id, motifs.stop_ids, motifs.trip_count, trace.gid, trace.segments,
            COALESCE(depart.stop_name, motifs.stop_ids[1]) AS start_name,
            COALESCE(arrivee.stop_name, motifs.stop_ids[cardinality(motifs.stop_ids)]) AS end_name
     FROM motifs
     CROSS JOIN LATERAL (
       SELECT gid, segments
       FROM pattern_shapes
       WHERE stops_key = md5(array_to_string(motifs.stop_ids, '|'))
       ORDER BY (valid_from <= $3::date) DESC, abs(valid_from - $3::date)
       LIMIT 1
     ) AS trace
     LEFT JOIN stops AS depart ON depart.stop_id = motifs.stop_ids[1]
     LEFT JOIN stops AS arrivee ON arrivee.stop_id = motifs.stop_ids[cardinality(motifs.stop_ids)]
     ORDER BY motifs.trip_count DESC`,
    [lineId, dates, lastDate],
  );
  return {
    lineId,
    directions: groups.map((group) => {
      const rows = patterns.rows.filter((row) => row.direction_id === group.direction_id);
      return { direction_id: group.direction_id, sections: lineMapSections(rows, group), ...lineMapEnds(rows) };
    }),
  };
}

export const cachedLineMap = cachedByLine(loadLineMap);
