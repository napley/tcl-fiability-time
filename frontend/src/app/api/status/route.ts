import { NextResponse } from 'next/server';
import { pool } from '@/lib/db';
import type { TaskRun } from '@/lib/taskStatus';
import type { StatusResponse } from '@/types';

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

const CACHE_MS = 30 * 1000;

let cache: { at: number; body: StatusResponse } | null = null;

interface TaskRunRow {
  task: TaskRun['task'];
  last_success_at: Date | null;
  last_attempt_at: Date | null;
  last_attempt_ok: boolean | null;
}

export async function GET() {
  if (cache && Date.now() - cache.at < CACHE_MS) {
    return NextResponse.json(cache.body);
  }

  try {
    const result = await pool.query<TaskRunRow>(
      'SELECT task, last_success_at, last_attempt_at, last_attempt_ok FROM task_runs',
    );
    const body: StatusResponse = {
      tasks: result.rows.map((row) => ({
        task: row.task,
        last_success_at: row.last_success_at?.toISOString() ?? null,
        last_attempt_at: row.last_attempt_at?.toISOString() ?? null,
        last_attempt_ok: row.last_attempt_ok,
      })),
    };
    cache = { at: Date.now(), body };
    return NextResponse.json(body);
  } catch (error) {
    // Table absente (migration pas passée) ou base arrêtée : pas de détail côté public, pas de cache.
    console.error('Failed to load task runs:', error);
    return NextResponse.json({ tasks: null } satisfies StatusResponse);
  }
}
