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

function shortDate(isoDate: string): string {
  const serviceDate = new Date(`${isoDate.slice(0, 10)}T12:00:00`);
  if (!Number.isFinite(serviceDate.getTime())) return isoDate;
  return new Intl.DateTimeFormat('fr-FR', { weekday: 'short', day: '2-digit', month: '2-digit' }).format(serviceDate);
}

/**
 * Offre réduite de la journée (plan de transport adapté publié au dernier moment) :
 * étiquette « Offre −32 % » sous la date ; au survol, même présentation que la pastille du
 * jour (date, baisse, barre, chiffres). Rien si l'offre est normale.
 */
export default function OfferBadge({
  offer, serviceDate, tooltipsEnabled,
}: { offer: DayOffer; serviceDate: string; tooltipsEnabled: boolean }) {
  const { line, network } = offer;
  if (!line) {
    return null;
  }
  const label = offerLabel(offer);
  return (
    <HoverPopover
      triggerClassName={`offer-badge${line.removed ? ' is-removed' : ''}`}
      triggerLabel={`${label} ce jour-là, afficher le détail`}
      triggerContent={label}
      popoverClassName="offer-popover"
      tooltipsEnabled={tooltipsEnabled}
      preventDefaultClick
    >
      <div className="hour-tooltip-heading">
        <div>
          <span className="hour-tooltip-kicker">{line.removed ? 'Ligne retirée' : 'Offre réduite'}</span>
          <strong>{shortDate(serviceDate)}</strong>
        </div>
        <span className="offer-popover-change">{formatOfferChange(line.change)}</span>
      </div>
      <div className="offer-bar" aria-hidden="true">
        <span style={{ width: `${Math.round((line.planned / line.reference) * 100)}%` }} />
      </div>
      <div className="hour-tooltip-metrics">
        <div className="hour-tooltip-metric">
          <span>Prévues ce jour-là</span>
          <strong>{numberFormat.format(line.planned)} courses</strong>
          <span>horaire du {frenchDate(offer.gtfsFirstSeen)}</span>
        </div>
        <div className="hour-tooltip-metric">
          <span>Prévues une semaine avant</span>
          <strong>{numberFormat.format(line.reference)} courses</strong>
          <span>horaire du {frenchDate(offer.referenceFirstSeen)}</span>
        </div>
      </div>
      <p className="offer-popover-network">
        {network
          ? <>Tout le réseau : <strong>{formatOfferChange(network.change)}</strong> ({numberFormat.format(network.planned)} courses au lieu de {numberFormat.format(network.reference)})</>
          : <>Reste du réseau : offre normale</>}
      </p>
      <span className="offer-note">
        Plan de transport modifié au dernier moment (grève, perturbation).
        {line.removed ? ' Aucune course de la ligne ce jour-là.' : ' La ponctualité porte sur les courses maintenues.'}
      </span>
    </HoverPopover>
  );
}
