import { NextResponse } from 'next/server';
import { loadWeeks } from '@/lib/network';
import { lineParam } from '@/lib/seo';

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

/** Deux semaines comparées, pour le réseau ou une ligne (doc/site.md, « Comparer deux semaines »). */
export async function GET(request: Request) {
  const params = new URL(request.url).searchParams;
  const line = params.get('line');
  const lineId = lineParam(line ?? undefined);
  if (line !== null && !lineId) {
    return NextResponse.json({ error: 'Paramètre line invalide.' }, { status: 400 });
  }
  try {
    const response = await loadWeeks(lineId, params.get('week'), params.get('other'));
    return response
      ? NextResponse.json(response)
      : NextResponse.json({ error: 'Semaine inconnue ou incomplète.' }, { status: 400 });
  } catch (error) {
    console.error('Failed to compare weeks:', error);
    return NextResponse.json({ error: 'Impossible de comparer ces semaines.' }, { status: 500 });
  }
}
