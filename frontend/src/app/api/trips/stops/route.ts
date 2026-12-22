import { NextResponse } from 'next/server';
import { pool } from '@/lib/db';
import { toDetours, withDrifts, type TripStopRow } from '@/lib/tripStops';
import type { TripStopsResponse } from '@/types';

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

/** Longueur maximale d'un identifiant GTFS de course (`31_31B-024AT_00702008`). */
const TRIP_ID_MAX_LENGTH = 200;

function isValidDate(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) {
    return false;
  }

  const parsed = new Date(`${value}T00:00:00.000Z`);
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value;
}

/**
 * Arrêts d'une course (V3) : tableaux de `trip_stop_delays` dépliés dans l'ordre de la course,
 * noms et coordonnées du référentiel `stops`, dérive de chaque tronçon calculée ici
 * (`withDrifts`), écarts au tracé officiel relevés par GPS (`toDetours`). Sans ligne pour la
 * course : `{ source: null, stops: [], detours: [] }`.
 */
export async function GET(request: Request) {
  const { searchParams } = new URL(request.url);
  const lineId = searchParams.get('line')?.trim();
  const serviceDate = searchParams.get('date');
  const tripId = searchParams.get('trip')?.trim();

  if (!lineId || !serviceDate || !isValidDate(serviceDate)) {
    return NextResponse.json(
      { error: 'Les paramètres line et date sont obligatoires et date doit être au format YYYY-MM-DD.' },
      { status: 400 },
    );
  }

  if (!tripId || tripId.length > TRIP_ID_MAX_LENGTH) {
    return NextResponse.json({ error: 'Le paramètre trip est obligatoire.' }, { status: 400 });
  }

  try {
    const result = await pool.query<TripStopRow & { source: 'mesure' | 'estimation'; detours: unknown }>(
      `WITH course AS (
         SELECT source, stop_ids, scheduled_sec, delay_sec, detours
         FROM trip_stop_delays
         WHERE line_id = $1
           AND service_date = $2::date
           AND trip_id = $3
         ORDER BY hour_slot, direction_id
         LIMIT 1
       )
       SELECT
         course.source,
         -- Écarts au tracé : une fois, sur le premier arrêt (trace GPS de quelques Ko).
         CASE WHEN arret.rang = 1 THEN course.detours END AS detours,
         (arret.rang - 1)::int AS position,
         arret.stop_id,
         COALESCE(stops.stop_name, arret.stop_id) AS stop_name,
         stops.stop_lat,
         stops.stop_lon,
         arret.scheduled_sec,
         arret.delay_sec
       FROM course
       CROSS JOIN LATERAL unnest(course.stop_ids, course.scheduled_sec, course.delay_sec)
         WITH ORDINALITY AS arret(stop_id, scheduled_sec, delay_sec, rang)
       LEFT JOIN stops ON stops.stop_id = arret.stop_id
       ORDER BY arret.rang`,
      [lineId, serviceDate, tripId],
    );

    const rows = result.rows;
    const response: TripStopsResponse = {
      source: rows.length > 0 ? rows[0].source : null,
      stops: withDrifts(rows.map((row) => ({
        position: row.position,
        stop_id: row.stop_id,
        stop_name: row.stop_name,
        stop_lat: row.stop_lat,
        stop_lon: row.stop_lon,
        scheduled_sec: row.scheduled_sec,
        delay_sec: row.delay_sec,
      }))),
      detours: rows.length > 0 ? toDetours(rows[0].detours, rows.length) : [],
    };
    return NextResponse.json(response);
  } catch (error) {
    console.error('Failed to load trip stops:', error);
    return NextResponse.json({ error: 'Impossible de charger les arrêts de la course.' }, { status: 500 });
  }
}
