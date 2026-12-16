import type { MetadataRoute } from 'next';
import { listRealtimeLineIds } from '@/lib/lines';
import { linePath, siteUrl } from '@/lib/seo';

// Lu à chaque requête : SITE_URL de l'environnement du serveur et lignes avec temps réel
// (`listRealtimeLineIds`) ; une page de ligne sans temps réel reste accessible, hors sitemap.
export const dynamic = 'force-dynamic';

export default async function sitemap(): Promise<MetadataRoute.Sitemap> {
  const base = siteUrl();
  // Sans adresse publique, pas d'URL absolue possible : sitemap vide.
  if (!base) return [];
  let lineIds: string[] = [];
  try {
    lineIds = await listRealtimeLineIds();
  } catch (error) {
    console.error('Failed to load lines for sitemap:', error);
  }
  return [
    { url: `${base}/`, changeFrequency: 'daily', priority: 1 },
    ...lineIds.map((lineId) => ({
      url: `${base}${linePath(lineId)}`,
      changeFrequency: 'daily' as const,
      priority: 0.8,
    })),
  ];
}
