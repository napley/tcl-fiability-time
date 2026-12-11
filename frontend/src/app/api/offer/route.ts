import { NextResponse } from 'next/server';
import { pool } from '@/lib/db';
import type { RemovedLineDay } from '@/types';

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

const DATE_PATTERN = /^\d{4}-\d{2}-\d{2}$/;

/**
 * Journées où la ligne n'a aucune course prévue alors que l'horaire publié une semaine avant
 * en prévoyait (plan de transport adapté, `scripts/planned_offer.py`). Ces journées n'ont
 * aucune statistique : la grille les affiche à part. `from` obligatoire, `to` facultatif.
 */
export async function GET(request: Request) {
  const { searchParams } = new URL(request.url);
  const lineId = searchParams.get('line')?.trim();
  const fromDate = searchParams.get('from')?.trim() ?? '';
  const toDate = searchParams.get('to')?.trim() || null;

  if (!lineId || !DATE_PATTERN.test(fromDate) || (toDate && !DATE_PATTERN.test(toDate))) {
    return NextResponse.json(
      { error: 'Paramètres attendus : line, from (YYYY-MM-DD) et to facultatif.' }, { status: 400 },
    );
  }

  try {
    const result = await pool.query<RemovedLineDay>(
      `SELECT to_char(line_offer.service_date, 'YYYY-MM-DD') AS service_date,
              line_offer.reference_trip_count,
              to_char(line_offer.gtfs_first_seen, 'YYYY-MM-DD') AS gtfs_first_seen,
              to_char(line_offer.reference_first_seen, 'YYYY-MM-DD') AS reference_first_seen,
              network.planned_trip_count AS network_planned_trip_count,
              network.reference_trip_count AS network_reference_trip_count
       FROM planned_offer AS line_offer
       CROSS JOIN LATERAL (
         SELECT sum(offer.planned_trip_count)::int AS planned_trip_count,
                sum(offer.reference_trip_count)::int AS reference_trip_count
         FROM planned_offer AS offer
         WHERE offer.service_date = line_offer.service_date
       ) AS network
       WHERE line_offer.line_id = $1
         AND line_offer.service_date >= $2::date
         AND ($3::date IS NULL OR line_offer.service_date <= $3::date)
         AND line_offer.planned_trip_count = 0
         AND line_offer.reference_trip_count > 0
       ORDER BY line_offer.service_date`,
      [lineId, fromDate, toDate],
    );
    return NextResponse.json(result.rows);
  } catch (error) {
    console.error('Failed to load planned offer:', error);
    return NextResponse.json({ error: 'Impossible de charger l’offre prévue.' }, { status: 500 });
  }
}
