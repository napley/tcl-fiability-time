import type { MetadataRoute } from 'next';
import { siteUrl } from '@/lib/seo';

// Lu à chaque requête : SITE_URL vient de l'environnement du serveur, pas du build.
export const dynamic = 'force-dynamic';

export default function robots(): MetadataRoute.Robots {
  const base = siteUrl();
  return {
    rules: { userAgent: '*', allow: '/', disallow: ['/api/', '/audience'] },
    ...(base ? { sitemap: `${base}/sitemap.xml` } : {}),
  };
}
