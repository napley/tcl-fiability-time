import { NextResponse } from 'next/server';
import { loadLineSummary } from '@/lib/lines';
import { lineSummarySentences } from '@/lib/lineSummary';
import { lineParam } from '@/lib/seo';

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

// Résumé d'une ligne (mêmes phrases que la page rendue côté serveur), pour l'afficher
// quand on change de ligne sans recharger la page.
export async function GET(request: Request) {
  const lineId = lineParam(new URL(request.url).searchParams.get('line') ?? undefined);
  if (!lineId) {
    return NextResponse.json({ error: 'Paramètre line invalide.' }, { status: 400 });
  }
  try {
    const summary = await loadLineSummary(lineId);
    return NextResponse.json({ lineId, sentences: summary ? lineSummarySentences(summary) : [] });
  } catch (error) {
    console.error('Failed to load line summary:', error);
    return NextResponse.json({ error: 'Impossible de charger le résumé de la ligne.' }, { status: 500 });
  }
}
