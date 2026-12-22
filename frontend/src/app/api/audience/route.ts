import { NextResponse } from 'next/server';
import {
  AUDIENCE_MAX_BODY,
  AUDIENCE_RATE_LIMIT,
  createRateLimiter,
  parisDay,
  parseAudienceSignal,
  type AudienceSignal,
} from '@/lib/audience';
import { pool } from '@/lib/db';
import { listLineIds } from '@/lib/lines';

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

// Abus : au plus AUDIENCE_RATE_LIMIT signaux par minute et par adresse IP, comptés en
// mémoire seulement (l'adresse n'est jamais écrite).
const allow = createRateLimiter(AUDIENCE_RATE_LIMIT, 60_000);

// Lignes connues (mêmes que /api/lines), relues toutes les 10 minutes : une ligne inventée
// n'ajoute pas de compteur.
const KNOWN_LINES_TTL_MS = 10 * 60_000;
let knownLines: { loadedAt: number; lines: Set<string> } | null = null;

async function isKnownLine(lineId: string, nowMs: number): Promise<boolean> {
  if (!lineId) return true;
  if (!knownLines || nowMs - knownLines.loadedAt > KNOWN_LINES_TTL_MS) {
    knownLines = { loadedAt: nowMs, lines: new Set(await listLineIds()) };
  }
  return knownLines.lines.has(lineId);
}

/** Adresse du visiteur transmise par le proxy HTTPS ; sans elle, pas de limite de débit. */
function clientAddress(request: Request): string | null {
  const forwarded = request.headers.get('x-forwarded-for')?.split(',')[0]?.trim();
  return forwarded || request.headers.get('x-real-ip')?.trim() || null;
}

async function readSignal(request: Request, today: string): Promise<AudienceSignal | null> {
  const text = await request.text();
  if (text.length > AUDIENCE_MAX_BODY) return null;
  try {
    return parseAudienceSignal(JSON.parse(text), today);
  } catch {
    return null;
  }
}

const AUDIENCE_UPSERT = `
  INSERT INTO site_audience (day, kind, line_id, consulted_date, count)
  VALUES ($1::date, $2, $3, $4::date, 1)
  ON CONFLICT (day, kind, line_id, consulted_date)
  DO UPDATE SET count = site_audience.count + 1`;

/**
 * Mesure d'audience (doc/site.md, « Mesure d’audience ») : compte un signal du navigateur. Réponse toujours
 * 204, même pour un signal refusé ou si la base est indisponible : le site n'attend rien.
 */
export async function POST(request: Request) {
  const now = new Date();
  try {
    const address = clientAddress(request);
    if (address === null || allow(address, now.getTime())) {
      const day = parisDay(now);
      const signal = await readSignal(request, day);
      if (signal && await isKnownLine(signal.line, now.getTime())) {
        await pool.query(AUDIENCE_UPSERT, [day, signal.kind, signal.line, signal.date]);
      }
    }
  } catch (error) {
    console.error('Failed to count an audience signal:', error);
  }
  return new NextResponse(null, { status: 204 });
}
