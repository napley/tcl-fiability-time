import { NextResponse } from 'next/server';
import { pool } from '@/lib/db';
import { delayStatus, ON_TIME_MAX_SEC } from '@/lib/delays';
import { clampPeriod, MAX_PERIOD_DAYS } from '@/lib/period';

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

// Sans période : les MAX_PERIOD_DAYS dernières dates disponibles.
const RECENT_DAYS = MAX_PERIOD_DAYS;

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

  // Une colonne par jour dans la grille : période limitée à MAX_PERIOD_DAYS jours.
  const period = clampPeriod(fromDate ?? '', toDate ?? '');
  const startDate = legacyDate ?? (period.from || null);
  const endDate = legacyDate ?? (period.to || null);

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
       ), network_offer AS (
         -- Offre prévue de tout le réseau (scripts/planned_offer.py), pour situer celle de la ligne.
         SELECT offer.service_date,
                sum(offer.planned_trip_count)::int AS planned_trip_count,
                sum(offer.reference_trip_count)::int AS reference_trip_count
         FROM planned_offer AS offer
         INNER JOIN selected_dates USING (service_date)
         GROUP BY offer.service_date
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
         duration_metrics.arrival_on_time_trip_count,
         duration_metrics.suspect_trip_count,
         duration_metrics.modified_trip_count,
         stats.has_alert,
         stats.alert_label,
         COALESCE(alert_matches.alerts, '[]'::json) AS alerts,
         COALESCE(collection_gap_matches.gaps, '[]'::json) AS collection_gaps,
         line_offer.planned_trip_count AS offer_planned_trip_count,
         line_offer.reference_trip_count AS offer_reference_trip_count,
         to_char(line_offer.gtfs_first_seen, 'YYYY-MM-DD') AS offer_gtfs_first_seen,
         to_char(line_offer.reference_first_seen, 'YYYY-MM-DD') AS offer_reference_first_seen,
         network_offer.planned_trip_count AS network_planned_trip_count,
         network_offer.reference_trip_count AS network_reference_trip_count
       FROM hourly_line_stats AS stats
       INNER JOIN selected_dates USING (service_date)
       LEFT JOIN planned_offer AS line_offer
         ON line_offer.service_date = stats.service_date AND line_offer.line_id = stats.line_id
       LEFT JOIN network_offer ON network_offer.service_date = stats.service_date
       -- Créneau horaire : date de service (jour civil) + heure de départ, heure de Paris.
       CROSS JOIN LATERAL (
         SELECT stats.service_date::timestamp + (stats.hour_slot * INTERVAL '1 hour') AS hour_start
       ) AS slot
       LEFT JOIN LATERAL (
         -- Les annonces incohérentes (is_suspect : avance de plus de 20 min) restent
         -- visibles dans le détail des courses mais n'entrent dans aucune statistique.
         SELECT
           percentile_cont(0.5) WITHIN GROUP (ORDER BY journeys.duration_delta_sec)
             FILTER (WHERE journeys.duration_delta_sec IS NOT NULL AND NOT journeys.is_suspect)
             AS median_duration_delta_sec,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY journeys.end_delay_sec)
             FILTER (WHERE journeys.end_delay_sec IS NOT NULL AND NOT journeys.is_suspect)
             AS median_end_delay_sec,
           count(journeys.duration_delta_sec) FILTER (WHERE NOT journeys.is_suspect)::int
             AS estimated_trip_count,
           count(journeys.end_delay_sec) FILTER (WHERE NOT journeys.is_suspect)::int
             AS arrival_estimated_trip_count,
           count(*) FILTER (WHERE journeys.is_suspect)::int AS suspect_trip_count,
           -- Trajets modifiés (V2) : demi-tour avant le terminus ou départ en cours de route.
           count(*) FILTER (WHERE journeys.route_modified)::int AS modified_trip_count,
           -- Arrivées estimées à l'heure : même seuil que la grille (ON_TIME_MAX_SEC).
           count(*) FILTER (WHERE abs(journeys.end_delay_sec) <= $5 AND NOT journeys.is_suspect)::int
             AS arrival_on_time_trip_count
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
             -- Via to_jsonb : vide (et pas d'erreur) tant que l'import n'a pas ajouté la colonne.
             'message', COALESCE(to_jsonb(alerts) ->> 'message', ''),
             'starts_at', alerts.starts_at,
             'ends_at', alerts.ends_at
           ) ORDER BY alerts.starts_at NULLS FIRST, alerts.alert_id
         ) AS alerts
         FROM service_alerts AS alerts
         WHERE alerts.affected_lines @> ARRAY[stats.line_id]::text[]
           AND (alerts.starts_at IS NULL OR alerts.starts_at < slot.hour_start + INTERVAL '1 hour')
           AND (alerts.ends_at IS NULL OR alerts.ends_at >= slot.hour_start)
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
         WHERE gaps.gap_end_at > (slot.hour_start AT TIME ZONE 'Europe/Paris')
           AND gaps.gap_start_at < ((slot.hour_start + INTERVAL '1 hour') AT TIME ZONE 'Europe/Paris')
       ) AS collection_gap_matches ON TRUE
       WHERE stats.line_id = $1
       ORDER BY stats.service_date DESC, stats.hour_slot, stats.direction_id`,
      [lineId, startDate, endDate, RECENT_DAYS, ON_TIME_MAX_SEC],
    );

    return NextResponse.json(result.rows.map((row) => ({
      ...row,
      arrival_status_color: delayStatus(row.median_end_delay_sec),
    })));
  } catch (error) {
    console.error('Failed to load hourly statistics:', error);
    return NextResponse.json({ error: 'Impossible de charger les statistiques.' }, { status: 500 });
  }
}
