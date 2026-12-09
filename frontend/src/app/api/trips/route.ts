import { NextResponse } from 'next/server';
import { pool } from '@/lib/db';

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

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
  const serviceDate = searchParams.get('date');
  const hour = searchParams.get('hour');
  const directionId = searchParams.get('direction')?.trim() || null;

  if (!lineId || !serviceDate || !isValidDate(serviceDate)) {
    return NextResponse.json(
      { error: 'Les paramètres line et date sont obligatoires et date doit être au format YYYY-MM-DD.' },
      { status: 400 },
    );
  }

  if (hour === null || !/^\d{1,2}$/.test(hour) || Number(hour) > 23) {
    return NextResponse.json({ error: 'Le paramètre hour doit être compris entre 0 et 23.' }, { status: 400 });
  }

  try {
    const result = await pool.query(
      `SELECT
         direction_id,
         departure_time_sec,
         -- Trajet modifié : heures prévues et réelles aux arrêts desservis.
         departure_time_sec + served_start_offset_sec AS scheduled_departure_time_sec,
         CASE
           WHEN departure_time_sec IS NOT NULL AND start_delay_sec IS NOT NULL
           THEN departure_time_sec + served_start_offset_sec + start_delay_sec
         END AS effective_departure_time_sec,
         CASE
           WHEN departure_time_sec IS NOT NULL AND scheduled_duration_sec IS NOT NULL
           THEN departure_time_sec + served_start_offset_sec + scheduled_duration_sec
         END AS scheduled_arrival_time_sec,
         CASE
           WHEN departure_time_sec IS NOT NULL
             AND scheduled_duration_sec IS NOT NULL
             AND end_delay_sec IS NOT NULL
           THEN departure_time_sec + served_start_offset_sec + scheduled_duration_sec + end_delay_sec
         END AS effective_arrival_time_sec,
         trip_id,
         vehicle_label,
         start_stop_id,
         end_stop_id,
         scheduled_duration_sec,
         effective_duration_sec,
         duration_delta_sec,
         start_delay_sec,
         end_delay_sec,
         start_delay_stop_id,
         end_delay_stop_id,
         end_delay_lead_sec,
         is_suspect,
         is_observed,
         start_delay_source,
         end_delay_source,
         route_modified,
         served_start_offset_sec
       FROM trip_journeys
       WHERE line_id = $1
         AND service_date = $2::date
         AND hour_slot = $3
         AND ($4::text IS NULL OR direction_id = $4)
       ORDER BY departure_time_sec NULLS LAST, direction_id, vehicle_label, trip_id`,
      [lineId, serviceDate, Number(hour), directionId],
    );

    return NextResponse.json(result.rows);
  } catch (error) {
    console.error('Failed to load trip journeys:', error);
    return NextResponse.json({ error: 'Impossible de charger les détails des courses.' }, { status: 500 });
  }
}