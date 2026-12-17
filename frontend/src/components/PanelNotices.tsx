import { dayOffer, formatOfferChange } from '@/lib/offer';
import type { HourlyStat } from '@/types';
import { alertCountLabel, alertIcon } from '@/lib/alerts';
import { AlertList, collectAlerts } from './AlertBadge';
import { CollectionGapList, collectGaps, formatGapDuration } from './CollectionGapBadge';
import { OfferDetail } from './OfferBadge';

interface PanelNoticesProps {
  stats: HourlyStat[];
  /** Portée des statistiques, pour la note des coupures (« ce créneau », « cette journée »). */
  scope: string;
}

/**
 * Alertes (perturbations et informations) et coupures de collecte dans un panneau latéral, repliées par défaut :
 * le bandeau donne leur nombre (et la durée totale des coupures), un clic déplie le même
 * contenu que les popovers des badges ⚠️ et ⏸️. Rien si le panneau n'en a aucune.
 */
export default function PanelNotices({ stats, scope }: PanelNoticesProps) {
  const alerts = collectAlerts(stats);
  const alertCount = alerts.count;
  const gaps = collectGaps(stats);
  const gapCount = gaps.length;
  const offer = dayOffer(stats);
  if (alertCount === 0 && gapCount === 0 && !offer.line) return null;
  const gapSeconds = gaps.reduce((total, gap) => total + gap.duration_seconds, 0);

  return (
    <div className="panel-notices">
      {offer.line ? (
        // Toujours déplié : la ponctualité du jour se lit autrement quand l'offre a été réduite.
        <div className="panel-notice offer-notice" role="note">
          <p className="panel-notice-title">
            {offer.line.removed
              ? 'Ligne retirée ce jour-là'
              : `Offre réduite ce jour-là (${formatOfferChange(offer.line.change)})`}
          </p>
          <OfferDetail offer={offer} />
        </div>
      ) : null}
      {gapCount > 0 ? (
        <details className="panel-disclosure panel-notice collection-gap-popover">
          <summary className="panel-notice-title">
            {'\u23F8\uFE0F'} {gapCount} coupure{gapCount > 1 ? 's' : ''} de collecte
            {' '}({formatGapDuration(gapSeconds)})
          </summary>
          <CollectionGapList stats={stats} scope={scope} />
        </details>
      ) : null}
      {alertCount > 0 ? (
        <details className="panel-disclosure panel-notice alert-popover">
          <summary className="panel-notice-title">
            {alertIcon(alerts)} {alertCountLabel(alerts)}
          </summary>
          <AlertList stats={stats} />
        </details>
      ) : null}
    </div>
  );
}
