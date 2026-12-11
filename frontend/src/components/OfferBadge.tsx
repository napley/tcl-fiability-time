'use client';

import { formatOfferChange, type DayOffer } from '@/lib/offer';
import HoverPopover from './HoverPopover';

const numberFormat = new Intl.NumberFormat('fr-FR');

function frenchDate(isoDate: string | null): string {
  if (!isoDate) return '?';
  const [year, month, day] = isoDate.split('-');
  return `${day}/${month}/${year}`;
}

/**
 * Offre réduite de la journée (plan de transport adapté publié au dernier moment) : courses
 * prévues par l'horaire du jour face à celui publié une semaine avant ; rien sinon.
 */
export default function OfferBadge({ offer, tooltipsEnabled }: { offer: DayOffer; tooltipsEnabled: boolean }) {
  if (!offer.line) {
    return null;
  }
  const { line, network } = offer;
  const label = line.removed ? 'Ligne retirée' : `Offre ${formatOfferChange(line.change)}`;
  return (
    <HoverPopover
      triggerClassName="offer-badge"
      triggerLabel={`${label} : ${line.planned} courses prévues au lieu de ${line.reference}, afficher le détail`}
      triggerContent={<>↓ {line.removed ? 'retirée' : formatOfferChange(line.change)}</>}
      popoverClassName="offer-popover"
      tooltipsEnabled={tooltipsEnabled}
      preventDefaultClick
    >
      <div className="hour-tooltip-heading">
        <div>
          <span className="hour-tooltip-kicker">Offre prévue</span>
          <strong>{line.removed ? 'Ligne retirée ce jour-là' : 'Offre réduite ce jour-là'}</strong>
        </div>
        <span className="offer-popover-change">{formatOfferChange(line.change)}</span>
      </div>
      <span>
        {numberFormat.format(line.planned)} courses prévues par l’horaire du {frenchDate(offer.gtfsFirstSeen)},
        {' '}au lieu de {numberFormat.format(line.reference)} dans celui du {frenchDate(offer.referenceFirstSeen)}.
      </span>
      {network ? (
        <span>
          Tout le réseau : {numberFormat.format(network.planned)} courses au lieu
          de {numberFormat.format(network.reference)} ({formatOfferChange(network.change)}).
        </span>
      ) : null}
      <span className="offer-note">
        {line.removed
          ? 'Plan de transport modifié au dernier moment (grève, perturbation) : aucune course de la ligne ce jour-là.'
          : 'Plan de transport modifié au dernier moment (grève, perturbation) : la ponctualité porte sur '
            + 'les courses maintenues, les courses retirées n’apparaissent pas.'}
      </span>
    </HoverPopover>
  );
}
