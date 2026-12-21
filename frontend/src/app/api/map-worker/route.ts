import { readFile } from 'node:fs/promises';
import path from 'node:path';

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

let worker: Promise<string> | null = null;

/**
 * Worker de MapLibre (carte d'une course, V4), servi depuis le site : MapLibre le cherche à côté
 * de son propre fichier, introuvable une fois empaqueté par Next ; sur le même domaine, il est
 * lancé comme module sans URL `blob:` (CSP : `worker-src 'self'`). Adresse versionnée par
 * `TripMap` (`?v=`), d'où un cache d'un an.
 */
export async function GET() {
  worker ??= readFile(path.join(process.cwd(), 'node_modules/maplibre-gl/dist/maplibre-gl-worker.mjs'), 'utf8');
  try {
    return new Response(await worker, {
      headers: {
        'Content-Type': 'text/javascript; charset=utf-8',
        'Cache-Control': 'public, max-age=31536000, immutable',
      },
    });
  } catch (error) {
    worker = null;
    console.error('Failed to read the MapLibre worker:', error);
    return new Response('Worker de carte introuvable.', { status: 500 });
  }
}
