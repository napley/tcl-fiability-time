'use client';

import { useEffect, useState } from 'react';
import { LINE_CHANGE_EVENT, pageHeading } from '@/lib/seo';

/** Titre principal : ligne de l'URL côté serveur, puis ligne choisie sans rechargement. */
export default function PageHeading({ initialLine }: { initialLine: string | null }) {
  const [lineId, setLineId] = useState(initialLine);

  useEffect(() => {
    const onLineChange = (event: Event) => setLineId((event as CustomEvent<string>).detail || null);
    window.addEventListener(LINE_CHANGE_EVENT, onLineChange);
    return () => window.removeEventListener(LINE_CHANGE_EVENT, onLineChange);
  }, []);

  // `data-line` : ligne choisie, les étapes d’accueil se masquent sur mobile (globals.css).
  return <h1 data-line={lineId || undefined}>{pageHeading(lineId)}</h1>;
}
