'use client';

import { formatOfferChange, type DayOffer } from '@/lib/offer';
import HoverPopover from './HoverPopover';

const numberFormat = new Intl.NumberFormat('fr-FR');

function frenchDate(isoDate: string | null): string {
  if (!isoDate) return '?';
  const [, month, day] = isoDate.split('-');
  return `${day}/${month}`;
}

/** Libellé court : « Offre −32 % » ou « Ligne retirée ». */
export function offerLabel(offer: DayOffer): string {
  if (!offer.line) return '';
  return offer.line.removed ? 'Ligne retirée' : `Offre ${formatOfferChange(offer.line.change)}`;
}

/** Détail de l'offre réduite (popover du badge et bandeau des panneaux). */
export function OfferDetail({ offer }: { offer: DayOffer }) {
  const { line, network } = offer;
  if (!line) return null;
  return (
    <>
      <span>
        {line.removed
          ? <>Aucune course prévue par l’horaire du {frenchDate(offer.gtfsFirstSeen)}, </>
          : <>{numberFormat.format(line.planned)} courses prévues par l’horaire du {frenchDate(offer.gtfsFirstSeen)}, </>}
        au lieu de {numberFormat.format(line.reference)} dans celui du {frenchDate(offer.referenceFirstSeen)}.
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
            + 'les courses maintenues ; les courses retirées n’apparaissent pas.'}
      </span>
    </>
  );
}

/**
 * Offre réduite de la journée (plan de transport adapté publié au dernier moment) :
 * étiquette « Offre −32 % » sous la date, détail au survol ; rien si l'offre est normale.
 */
export default function OfferBadge({ offer, tooltipsEnabled }: { offer: DayOffer; tooltipsEnabled: boolean }) {
  if (!offer.line) {
    return null;
  }
  const label = offerLabel(offer);
  return (
    <HoverPopover
      triggerClassName={`offer-badge${offer.line.removed ? ' is-removed' : ''}`}
      triggerLabel={`${label} ce jour-là, afficher le détail`}
      triggerContent={label}
      popoverClassName="offer-popover"
      tooltipsEnabled={tooltipsEnabled}
      preventDefaultClick
    >
      <div className="hour-tooltip-heading">
        <div>
          <span className="hour-tooltip-kicker">Offre prévue</span>
          <strong>{offer.line.removed ? 'Ligne retirée ce jour-là' : 'Offre réduite ce jour-là'}</strong>
        </div>
        <span className="offer-popover-change">{formatOfferChange(offer.line.change)}</span>
      </div>
      <OfferDetail offer={offer} />
    </HoverPopover>
  );
}
