import { pool } from '@/lib/db';

/** Lignes présentes dans les statistiques, triées (même source que /api/lines). */
export async function listLineIds(): Promise<string[]> {
  const result = await pool.query<{ line_id: string }>(
    `SELECT DISTINCT line_id
     FROM hourly_line_stats
     WHERE btrim(line_id) <> ''
     ORDER BY line_id`,
  );
  return result.rows.map((row) => row.line_id);
}

/** Vrai si la ligne a des statistiques ; une erreur de base remonte à l'appelant. */
export async function lineExists(lineId: string): Promise<boolean> {
  const result = await pool.query(
    'SELECT 1 FROM hourly_line_stats WHERE line_id = $1 LIMIT 1',
    [lineId],
  );
  return (result.rowCount ?? 0) > 0;
}
