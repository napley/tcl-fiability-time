import { NextResponse } from 'next/server';
import { loadWeeks } from '@/lib/network';

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

/** Deux semaines comparées, pour le réseau (doc/site.md, « Comparer deux semaines »). */
export async function GET(request: Request) {
  const params = new URL(request.url).searchParams;
  try {
    const response = await loadWeeks(params.get('week'), params.get('other'));
    return response
      ? NextResponse.json(response)
      : NextResponse.json({ error: 'Semaine inconnue ou incomplète.' }, { status: 400 });
  } catch (error) {
    console.error('Failed to compare weeks:', error);
    return NextResponse.json({ error: 'Impossible de comparer ces semaines.' }, { status: 500 });
  }
}
