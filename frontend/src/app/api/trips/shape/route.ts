import { NextResponse } from 'next/server';
import { pool } from '@/lib/db';
import { toTripShape, type PatternShapeRow } from '@/lib/tripShape';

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
 * Tracé d'une course pour la carte (V4) : tronçons de son motif dans `pattern_shapes`, retrouvé
 * par l'empreinte de ses arrêts (`md5(array_to_string(stop_ids, '|'))`, comme
 * scripts/pattern_shapes.py). Version des tracés : la dernière en vigueur à la date, sinon la
 * plus proche après (dates antérieures aux premières archives). Sans tracé calculé :
 * `{ route: null, segments: [] }`.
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
    const result = await pool.query<PatternShapeRow & { stop_count: number }>(
      `WITH course AS (
         SELECT stop_ids
         FROM trip_stop_delays
         WHERE line_id = $1
           AND service_date = $2::date
           AND trip_id = $3
         ORDER BY hour_slot, direction_id
         LIMIT 1
       )
       SELECT motif.gid, motif.segments, cardinality(course.stop_ids)::int AS stop_count
       FROM course
       CROSS JOIN LATERAL (
         SELECT gid, segments
         FROM pattern_shapes
         WHERE stops_key = md5(array_to_string(course.stop_ids, '|'))
         ORDER BY (valid_from <= $2::date) DESC, abs(valid_from - $2::date)
         LIMIT 1
       ) AS motif`,
      [lineId, serviceDate, tripId],
    );

    const row = result.rows[0];
    return NextResponse.json(toTripShape(row, row?.stop_count ?? 0));
  } catch (error) {
    console.error('Failed to load trip shape:', error);
    return NextResponse.json({ error: 'Impossible de charger le tracé de la course.' }, { status: 500 });
  }
}
