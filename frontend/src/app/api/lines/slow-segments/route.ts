import { NextResponse } from 'next/server';
import { cachedSlowSegments } from '@/lib/slowSegmentsQuery';
import { lineParam } from '@/lib/seo';

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

/** Tronçons où la ligne perd du temps (doc/site.md, « Où la ligne perd du temps »). */
export async function GET(request: Request) {
  const lineId = lineParam(new URL(request.url).searchParams.get('line') ?? undefined);
  if (!lineId) {
    return NextResponse.json({ error: 'Paramètre line invalide.' }, { status: 400 });
  }
  try {
    return NextResponse.json(await cachedSlowSegments(lineId));
  } catch (error) {
    console.error('Failed to load slow segments:', error);
    return NextResponse.json({ error: 'Impossible de charger les tronçons de la ligne.' }, { status: 500 });
  }
}
