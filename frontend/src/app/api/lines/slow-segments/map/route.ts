import { NextResponse } from 'next/server';
import { cachedLineMap } from '@/lib/slowSegmentsQuery';
import { lineParam } from '@/lib/seo';

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

/** Tracé officiel de la ligne et de ses tronçons lents, pour la carte (doc/site.md). */
export async function GET(request: Request) {
  const lineId = lineParam(new URL(request.url).searchParams.get('line') ?? undefined);
  if (!lineId) {
    return NextResponse.json({ error: 'Paramètre line invalide.' }, { status: 400 });
  }
  try {
    return NextResponse.json(await cachedLineMap(lineId));
  } catch (error) {
    console.error('Failed to load line map:', error);
    return NextResponse.json({ error: 'Impossible de charger le tracé de la ligne.' }, { status: 500 });
  }
}
