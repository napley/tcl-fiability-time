import { NextResponse } from 'next/server';
import { listLineIds } from '@/lib/lines';

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

export async function GET() {
  try {
    const lineIds = await listLineIds();
    return NextResponse.json({ lines: lineIds.map((line_id) => ({ line_id })) });
  } catch (error) {
    console.error('Failed to load transit lines:', error);
    return NextResponse.json({ error: 'Impossible de charger les lignes.' }, { status: 500 });
  }
}