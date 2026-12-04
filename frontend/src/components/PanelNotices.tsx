import type { HourlyStat } from '@/types';
import { AlertList, collectAlerts } from './AlertBadge';
import { CollectionGapList, collectGaps } from './CollectionGapBadge';

interface PanelNoticesProps {
  stats: HourlyStat[];
  /** Portée des statistiques, pour la note des coupures (« ce créneau », « cette journée »). */
  scope: string;
}

/**
 * Alertes trafic et coupures de collecte dans un panneau latéral : même contenu que les
 * popovers des badges ⚠️ et ⏸️, affiché d'emblée. Rien si le panneau n'en a aucune.
 */
export default function PanelNotices({ stats, scope }: PanelNoticesProps) {
  const alertCount = collectAlerts(stats).count;
  const gapCount = collectGaps(stats).length;
  if (alertCount === 0 && gapCount === 0) return null;

  return (
    <div className="panel-notices">
      {gapCount > 0 ? (
        <section className="panel-notice collection-gap-popover" aria-label="Coupures de collecte">
          <h3 className="panel-notice-title">
            {'\u23F8\uFE0F'} {gapCount} coupure{gapCount > 1 ? 's' : ''} de collecte
          </h3>
          <CollectionGapList stats={stats} scope={scope} />
        </section>
      ) : null}
      {alertCount > 0 ? (
        <section className="panel-notice alert-popover" aria-label="Alertes trafic">
          <h3 className="panel-notice-title">
            {'\u26A0\uFE0F'} {alertCount} alerte{alertCount > 1 ? 's' : ''} trafic
          </h3>
          <AlertList stats={stats} />
        </section>
      ) : null}
    </div>
  );
}
