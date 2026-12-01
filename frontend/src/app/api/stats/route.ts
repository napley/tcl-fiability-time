import { NextResponse } from 'next/server';
import { pool } from '@/lib/db';

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

const RECENT_DAYS = 15;

function isValidDate(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) {
    return false;
  }

  const parsed = new Date(`${value}T00:00:00.000Z`);
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value;
}

export async function GET(request: Request) {
  const { searchParams } = new URL(request.url);
  const lineId = searchParams.get('line')?.trim();
  const legacyDate = searchParams.get('date')?.trim() || null;
  const fromDate = searchParams.get('from')?.trim() || null;
  const toDate = searchParams.get('to')?.trim() || null;

  if (!lineId) {
    return NextResponse.json({ error: 'Le paramètre line est obligatoire.' }, { status: 400 });
  }

  if (legacyDate && (fromDate || toDate)) {
    return NextResponse.json({ error: 'Utilisez date ou les paramètres from/to, mais pas les deux.' }, { status: 400 });
  }

  if (legacyDate && !isValidDate(legacyDate)) {
    return NextResponse.json({ error: 'Le paramètre date doit être au format YYYY-MM-DD.' }, { status: 400 });
  }

  if (fromDate && !isValidDate(fromDate)) {
    return NextResponse.json({ error: 'Le paramètre from doit être au format YYYY-MM-DD.' }, { status: 400 });
  }

  if (toDate && !isValidDate(toDate)) {
    return NextResponse.json({ error: 'Le paramètre to doit être au format YYYY-MM-DD.' }, { status: 400 });
  }

  if (fromDate && toDate && fromDate > toDate) {
    return NextResponse.json({ error: 'La date de début doit être antérieure ou égale à la date de fin.' }, { status: 400 });
  }

  const startDate = legacyDate ?? fromDate;
  const endDate = legacyDate ?? toDate;

  try {
    const result = await pool.query(
      `WITH selected_dates AS (
         SELECT DISTINCT service_date
         FROM hourly_line_stats
         WHERE line_id = $1
           AND ($2::date IS NULL OR service_date >= $2::date)
           AND ($3::date IS NULL OR service_date <= $3::date)
         ORDER BY service_date DESC
         LIMIT CASE WHEN $2::date IS NULL AND $3::date IS NULL THEN $4::int ELSE NULL END
       )
       SELECT
         stats.service_date,
         stats.line_id,
         stats.direction_id,
         stats.hour_slot,
         stats.trip_count,
         stats.scheduled_trip_count,
         duration_metrics.median_duration_delta_sec,
         duration_metrics.median_end_delay_sec,
         duration_metrics.estimated_trip_count,
         duration_metrics.arrival_estimated_trip_count,
         CASE
           WHEN duration_metrics.median_end_delay_sec IS NULL THEN 'indisponible'
           WHEN duration_metrics.median_end_delay_sec < -300 THEN 'bleu'
           WHEN duration_metrics.median_end_delay_sec <= 300 THEN 'vert'
           WHEN duration_metrics.median_end_delay_sec <= 900 THEN 'orange'
           ELSE 'rouge'
         END AS arrival_status_color,
         stats.has_alert,
         stats.alert_label,
         COALESCE(alert_matches.alerts, '[]'::json) AS alerts,
         COALESCE(collection_gap_matches.gaps, '[]'::json) AS collection_gaps
       FROM hourly_line_stats AS stats
       INNER JOIN selected_dates USING (service_date)
       LEFT JOIN LATERAL (
         SELECT ARRAY[
           stats.service_date::timestamp + (stats.hour_slot * INTERVAL '1 hour')
             + CASE WHEN stats.hour_slot < 3 THEN INTERVAL '1 day' ELSE INTERVAL '0' END,
           CASE WHEN stats.hour_slot = 3 THEN
             stats.service_date::timestamp + INTERVAL '1 day'
               + (stats.hour_slot * INTERVAL '1 hour')
           END
         ] AS starts_at
       ) AS service_hour_windows ON TRUE
       LEFT JOIN LATERAL (
         SELECT
           percentile_cont(0.5) WITHIN GROUP (ORDER BY journeys.duration_delta_sec)
             FILTER (WHERE journeys.duration_delta_sec IS NOT NULL) AS median_duration_delta_sec,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY journeys.end_delay_sec)
             FILTER (WHERE journeys.end_delay_sec IS NOT NULL) AS median_end_delay_sec,
           count(journeys.duration_delta_sec)::int AS estimated_trip_count,
           count(journeys.end_delay_sec)::int AS arrival_estimated_trip_count
         FROM trip_journeys AS journeys
         WHERE journeys.service_date = stats.service_date
           AND journeys.line_id = stats.line_id
           AND journeys.direction_id = stats.direction_id
           AND journeys.hour_slot = stats.hour_slot
       ) AS duration_metrics ON TRUE
       LEFT JOIN LATERAL (
         SELECT json_agg(
           json_build_object(
             'alert_id', alerts.alert_id,
             'title', alerts.title,
             'cause', alerts.cause,
             'severity', alerts.severity,
             'starts_at', alerts.starts_at,
             'ends_at', alerts.ends_at
           ) ORDER BY alerts.starts_at NULLS FIRST, alerts.alert_id
         ) AS alerts
         FROM service_alerts AS alerts
         WHERE alerts.affected_lines @> ARRAY[stats.line_id]::text[]
           AND EXISTS (
             SELECT 1
             FROM unnest(service_hour_windows.starts_at) AS windows(hour_start)
             WHERE (alerts.starts_at IS NULL OR alerts.starts_at < windows.hour_start + INTERVAL '1 hour')
               AND (alerts.ends_at IS NULL OR alerts.ends_at >= windows.hour_start)
           )
       ) AS alert_matches ON TRUE
       LEFT JOIN LATERAL (
         SELECT json_agg(
           json_build_object(
             'gap_start_at', gaps.gap_start_at,
             'gap_end_at', gaps.gap_end_at,
             'duration_seconds', gaps.duration_seconds,
             'cause', gaps.cause
           ) ORDER BY gaps.gap_start_at
         ) AS gaps
         FROM collection_gaps AS gaps
         WHERE EXISTS (
           SELECT 1
           FROM unnest(service_hour_windows.starts_at) AS windows(hour_start)
           WHERE gaps.gap_end_at > (windows.hour_start AT TIME ZONE 'Europe/Paris')
             AND gaps.gap_start_at < ((windows.hour_start + INTERVAL '1 hour') AT TIME ZONE 'Europe/Paris')
         )
       ) AS collection_gap_matches ON TRUE
       WHERE stats.line_id = $1
       ORDER BY stats.service_date DESC, stats.hour_slot, stats.direction_id`,
      [lineId, startDate, endDate, RECENT_DAYS],
    );

    return NextResponse.json(result.rows);
  } catch (error) {
    console.error('Failed to load hourly statistics:', error);
    return NextResponse.json({ error: 'Impossible de charger les statistiques.' }, { status: 500 });
  }
}
