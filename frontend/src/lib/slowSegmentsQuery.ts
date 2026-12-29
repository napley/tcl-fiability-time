import { pool } from '@/lib/db';
import { earlyPassagesSql, groupEarlyStops, type EarlyStopRow } from '@/lib/earlyPassages';
import { cachedByLine } from '@/lib/lineCache';
import { branchDirections, lineMapEnds, lineMapSections, sectionKey, type LinePatternRow, type StopPattern } from '@/lib/slowSegmentsMap';
import {
  CALM_HOURS,
  delaysAt,
  EVENING_PEAK,
  groupSlowdowns,
  groupSlowSegments,
  hasRoundedSchedule,
  isComparable,
  isPeak,
  isSchoolHoliday,
  mainDirections,
  MOMENT_STARTS,
  MORNING_PEAK,
  SLOW_SEGMENTS_MAX_DRIFT_SEC,
  SLOW_SEGMENTS_MIN_TRIPS,
  slowSegmentDates,
  withMainDirections,
  worstMoment,
  type DelayRow,
  type SegmentRow,
} from '@/lib/slowSegments';
import type { LineMapResponse, SlowSegmentsResponse } from '@/types';

/**
 * Temps perdu sur l'horaire et temps de parcours réel entre deux arrêts consécutifs datés, courses mesurées par GPS seulement. Le
 * premier tronçon daté d'une course est écarté : le départ, daté à la sortie d'un rayon de
 * 250 m, le ferait paraître plus court. Un tronçon commun à plusieurs terminus est rangé sous
 * le plus fréquent.
 */
const SEGMENTS_SQL = `
  WITH arrets AS (
    SELECT course.direction_id, arret.stop_id, arret.scheduled_sec, arret.delay_sec, arret.rang,
           ((arret.scheduled_sec % 86400) / 3600) AS heure,
           min(arret.rang) FILTER (WHERE arret.delay_sec IS NOT NULL) OVER course_entiere AS premier,
           lead(arret.stop_id) OVER suite AS next_stop_id,
           lead(arret.scheduled_sec) OVER suite AS next_scheduled_sec,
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
           greatest(least(next_delay_sec - delay_sec, $3::int), -$3::int) AS perte,
           next_scheduled_sec + next_delay_sec - scheduled_sec - delay_sec AS duree,
           (heure < $9::int OR heure >= $10::int) AS calme,
           scheduled_sec % 60 = 0 AS rond
    FROM arrets
    WHERE delay_sec IS NOT NULL AND next_delay_sec IS NOT NULL AND rang > premier
  ), moyennes AS (
    SELECT mode() WITHIN GROUP (ORDER BY direction_id) AS direction_id,
           array_agg(DISTINCT direction_id) AS direction_ids,
           stop_id, next_stop_id,
           count(*)::int AS trip_count,
           avg(perte)::float8 AS mean_sec,
           count(*) FILTER (WHERE heure >= $4::int AND heure < $5::int)::int AS morning_count,
           (avg(perte) FILTER (WHERE heure >= $4::int AND heure < $5::int))::float8 AS morning_sec,
           count(*) FILTER (WHERE heure >= $6::int AND heure < $7::int)::int AS evening_count,
           (avg(perte) FILTER (WHERE heure >= $6::int AND heure < $7::int))::float8 AS evening_sec,
           count(*) FILTER (WHERE heure >= $11::int AND heure < $12::int)::int AS worst_count,
           (avg(perte) FILTER (WHERE heure >= $11::int AND heure < $12::int))::float8 AS worst_sec,
           count(*) FILTER (WHERE rond)::int AS rounded_count,
           count(*) FILTER (WHERE calme)::int AS calm_count,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY duree) FILTER (WHERE calme) AS calm_run_sec,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY duree)
             FILTER (WHERE heure >= $4::int AND heure < $5::int) AS morning_run_sec,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY duree)
             FILTER (WHERE heure >= $6::int AND heure < $7::int) AS evening_run_sec
    FROM troncons
    GROUP BY stop_id, next_stop_id
    HAVING count(*) >= $8::int
  )
  SELECT moyennes.direction_id,
         moyennes.direction_ids,
         moyennes.stop_id AS from_stop_id,
         moyennes.next_stop_id AS to_stop_id,
         COALESCE(depart.stop_name, moyennes.stop_id) AS from_name,
         COALESCE(arrivee.stop_name, moyennes.next_stop_id) AS to_name,
         trip_count, mean_sec, morning_count, morning_sec, evening_count, evening_sec,
         worst_count, worst_sec,
         rounded_count, calm_count, calm_run_sec, morning_run_sec, evening_run_sec
  FROM moyennes
  LEFT JOIN stops AS depart ON depart.stop_id = moyennes.stop_id
  LEFT JOIN stops AS arrivee ON arrivee.stop_id = moyennes.next_stop_id`;

/** Retards médians au départ et à l'arrivée par moment de la journée, par terminus et pour la ligne entière. */
const DELAYS_SQL = `
  SELECT direction_id, moment,
         count(*)::int AS trip_count,
         percentile_cont(0.5) WITHIN GROUP (ORDER BY start_delay_sec) AS start_sec,
         percentile_cont(0.5) WITHIN GROUP (ORDER BY end_delay_sec) AS end_sec
  FROM (
    SELECT direction_id, start_delay_sec, end_delay_sec,
           width_bucket(hour_slot::int, $3::int[]) AS moment
    FROM trip_journeys
    WHERE line_id = $1
      AND service_date = ANY($2::date[])
      AND start_delay_source = 'mesure' AND start_delay_sec IS NOT NULL
      AND end_delay_source = 'mesure' AND end_delay_sec IS NOT NULL
      AND NOT is_suspect
  ) AS courses
  GROUP BY GROUPING SETS ((direction_id, moment), (moment))`;

/** Passages en avance par arrêt et par terminus, avance médiane de ceux-ci. */
const EARLY_STOPS_SQL = `
  SELECT direction_id, passages.stop_id, COALESCE(min(stops.stop_name), passages.stop_id) AS stop_name,
         count(*)::int AS passages,
         count(*) FILTER (WHERE early)::int AS early_passages,
         percentile_cont(0.5) WITHIN GROUP (ORDER BY passages.delay_sec) FILTER (WHERE early) AS delay_sec
  FROM (${earlyPassagesSql('arrets.line_id = $1 AND arrets.service_date = ANY($2::date[])')}
  ) AS passages
  LEFT JOIN stops ON stops.stop_id = passages.stop_id
  GROUP BY direction_id, passages.stop_id`;

/** Journées retenues, d'après la dernière journée calculée du réseau. */
async function measuredPeriod(): Promise<{ lastDate: string | null; dates: string[] }> {
  const latest = await pool.query<{ last_date: string | null }>(
    `SELECT to_char(max(service_date), 'YYYY-MM-DD') AS last_date FROM trip_stop_delays`,
  );
  const lastDate = latest.rows[0]?.last_date ?? null;
  return { lastDate, dates: lastDate ? slowSegmentDates(lastDate) : [] };
}

/** Mesures communes à l'encart et à sa carte. */
const cachedMeasures = cachedByLine(async (lineId: string) => {
  const { lastDate, dates } = await measuredPeriod();
  const loadSegments = async () => {
    const delays = await pool.query<DelayRow>(DELAYS_SQL, [lineId, dates, MOMENT_STARTS]);
    const moment = worstMoment(delays.rows);
    const extra = moment && !isPeak(moment) ? moment : null;
    const segments = await pool.query<SegmentRow>(SEGMENTS_SQL, [
      lineId, dates, SLOW_SEGMENTS_MAX_DRIFT_SEC,
      MORNING_PEAK.from, MORNING_PEAK.to, EVENING_PEAK.from, EVENING_PEAK.to, SLOW_SEGMENTS_MIN_TRIPS,
      CALM_HOURS.before, CALM_HOURS.from, extra?.from ?? null, extra?.to ?? null,
    ]);
    return { delayRows: delays.rows, moment, rows: segments.rows };
  };
  const [days, patterns, { delayRows, moment, rows }, early] = await Promise.all([
    pool.query<{ service_date: string }>(
      `SELECT DISTINCT to_char(service_date, 'YYYY-MM-DD') AS service_date
       FROM trip_stop_delays
       WHERE line_id = $1 AND service_date = ANY($2::date[]) AND source = 'mesure'
       ORDER BY 1`,
      [lineId, dates],
    ),
    pool.query<StopPattern & { direction_id: string }>(
      `SELECT motifs.*,
              COALESCE(depart.stop_name, motifs.stop_ids[1]) AS start_name,
              COALESCE(arrivee.stop_name, motifs.stop_ids[cardinality(motifs.stop_ids)]) AS end_name
       FROM (
         SELECT direction_id, stop_ids, count(*)::int AS trip_count
         FROM trip_stop_delays
         WHERE line_id = $1 AND service_date = ANY($2::date[]) AND source = 'mesure'
         GROUP BY direction_id, stop_ids
       ) AS motifs
       LEFT JOIN stops AS depart ON depart.stop_id = motifs.stop_ids[1]
       LEFT JOIN stops AS arrivee ON arrivee.stop_id = motifs.stop_ids[cardinality(motifs.stop_ids)]
       ORDER BY motifs.trip_count DESC`,
      [lineId, dates],
    ),
    loadSegments(),
    pool.query<EarlyStopRow>(EARLY_STOPS_SQL, [lineId, dates]),
  ]);
  const byDirection = Map.groupBy(patterns.rows, (row) => row.direction_id);
  const frequent = mainDirections([...byDirection].map(([direction_id, motifs]) => (
    { direction_id, trip_count: motifs.reduce((sum, { trip_count }) => sum + trip_count, 0) })));
  const main = [...frequent, ...branchDirections(patterns.rows, frequent)];
  return {
    lastDate,
    dates,
    measuredDates: days.rows.map((row) => row.service_date),
    rows,
    earlyStops: groupEarlyStops(early.rows),
    worstMoment: moment,
    delays: delaysAt(delayRows, moment, main),
    groups: withMainDirections(groupSlowSegments(rows), main, rows, () => true),
    // Aucun tronçon comparable (heures calmes trop rares) : pas d'onglet « Ralentissements ».
    slowdowns: rows.some(isComparable) ? withMainDirections(groupSlowdowns(rows), main, rows, isComparable) : [],
  };
});

export async function loadSlowSegments(lineId: string): Promise<SlowSegmentsResponse> {
  const { measuredDates, rows, groups, slowdowns, worstMoment: moment, delays, earlyStops } = await cachedMeasures(lineId);
  return {
    lineId,
    firstDate: measuredDates[0] ?? null,
    lastDate: measuredDates.at(-1) ?? null,
    dayCount: measuredDates.length,
    schoolHolidayCount: measuredDates.filter(isSchoolHoliday).length,
    evaluatedSegments: rows.length,
    groups,
    slowdowns,
    worstMoment: moment,
    delays,
    earlyStops,
    roundedSchedule: hasRoundedSchedule(rows),
  };
}

/**
 * Tracé officiel de la ligne vers chaque terminus de l'encart : motifs (suites d'arrêts) des courses mesurées sur
 * la même période, avec leurs tronçons de `pattern_shapes` dans la version la plus récente en
 * vigueur, sinon la plus proche après (comme /api/trips/shape).
 */
async function loadLineMap(lineId: string): Promise<LineMapResponse> {
  const { lastDate, dates, rows, groups, slowdowns } = await cachedMeasures(lineId);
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
    directions: [...new Set([...groups, ...slowdowns].map((group) => group.direction_id))].map((directionId) => {
      const directionPatterns = patterns.rows.filter((row) => row.direction_id === directionId);
      const listed = new Set([...groups, ...slowdowns]
        .filter((group) => group.direction_id === directionId)
        .flatMap((group) => group.segments.map(sectionKey)));
      return {
        direction_id: directionId,
        sections: lineMapSections(directionPatterns, listed, rows),
        ...lineMapEnds(directionPatterns),
      };
    }),
  };
}

export const cachedLineMap = cachedByLine(loadLineMap);
