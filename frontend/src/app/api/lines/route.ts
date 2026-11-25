import { NextResponse } from 'next/server';
import { pool } from '@/lib/db';

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

export async function GET() {
  try {
    const result = await pool.query<{ line_id: string }>(
      `SELECT DISTINCT line_id
       FROM hourly_line_stats
       WHERE btrim(line_id) <> ''
       ORDER BY line_id`,
    );

    return NextResponse.json({ lines: result.rows });
  } catch (error) {
    console.error('Failed to load transit lines:', error);
    return NextResponse.json({ error: 'Impossible de charger les lignes.' }, { status: 500 });
  }
}