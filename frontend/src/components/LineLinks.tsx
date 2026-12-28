import { cachedRealtimeLineIds } from '@/lib/lines';
import { groupLines, linePath } from '@/lib/seo';

/**
 * Liens vers la page de chaque ligne avec temps réel (doc/site.md, « Référencement ») : le
 * sélecteur n'est pas un lien, les moteurs ne trouveraient ces pages que par le sitemap.
 */
export default async function LineLinks() {
  let lineIds: string[] = [];
  try {
    lineIds = await cachedRealtimeLineIds();
  } catch (error) {
    console.error('Failed to load line links:', error);
  }
  if (lineIds.length === 0) return null;
  return (
    <details className="page-help line-links">
      <summary>Toutes les lignes</summary>
      <nav aria-label="Toutes les lignes">
        {groupLines(lineIds).map((group) => (
          <div key={group.label} className="line-links-group">
            <h2>{group.label}</h2>
            <ul>
              {group.lineIds.map((lineId) => (
                <li key={lineId}><a href={linePath(lineId)} aria-label={`Ligne ${lineId}`}>{lineId}</a></li>
              ))}
            </ul>
          </div>
        ))}
      </nav>
    </details>
  );
}
