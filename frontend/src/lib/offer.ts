import type { HourlyStat, RemovedLineDay } from '@/types';

/**
 * Offre réduite : moins de 90 % des courses prévues une semaine avant pour la même date
 * (plan de transport adapté publié au dernier moment, grève du 08/12/2026 : −35 % sur le
 * réseau). Les écarts plus faibles sont des ajustements ordinaires du GTFS (±1 %).
 */
export const REDUCED_OFFER_MAX_SHARE = 0.9;

export interface OfferChange {
  planned: number;
  reference: number;
  /** Variation de l'offre (−0,35 : 35 % de courses en moins). */
  change: number;
  /** Aucune course prévue alors que la référence en prévoyait. */
  removed: boolean;
}

/** Comparaison de l'offre, ou null si elle n'est pas réduite (ou pas calculée). */
export function reducedOffer(planned: number | null, reference: number | null): OfferChange | null {
  if (planned === null || reference === null || reference <= 0) {
    return null;
  }
  if (planned >= reference * REDUCED_OFFER_MAX_SHARE) {
    return null;
  }
  return { planned, reference, change: planned / reference - 1, removed: planned === 0 };
}

/** Offre d'une journée pour une ligne, et celle du réseau, avec les dates des deux horaires. */
export interface DayOffer {
  line: OfferChange | null;
  network: OfferChange | null;
  gtfsFirstSeen: string | null;
  referenceFirstSeen: string | null;
}

/** Journée sans statistique où la ligne a été retirée (`/api/offer`). */
export function removedDayOffer(day: RemovedLineDay): DayOffer {
  return {
    line: reducedOffer(0, day.reference_trip_count),
    network: reducedOffer(day.network_planned_trip_count, day.network_reference_trip_count),
    gtfsFirstSeen: day.gtfs_first_seen,
    referenceFirstSeen: day.reference_first_seen,
  };
}

/** Offre réduite de la ligne pour une journée (valeurs identiques sur toutes les heures). */
export function dayOffer(dayStats: HourlyStat[]): DayOffer {
  const stat = dayStats.find((item) => item.offer_planned_trip_count !== null && item.offer_planned_trip_count !== undefined);
  if (!stat) {
    return { line: null, network: null, gtfsFirstSeen: null, referenceFirstSeen: null };
  }
  return {
    line: reducedOffer(stat.offer_planned_trip_count, stat.offer_reference_trip_count),
    network: reducedOffer(stat.network_planned_trip_count, stat.network_reference_trip_count),
    gtfsFirstSeen: stat.offer_gtfs_first_seen,
    referenceFirstSeen: stat.offer_reference_first_seen,
  };
}

export function formatOfferChange(change: number): string {
  return `${Math.round(change * 100).toLocaleString('fr-FR')} %`.replace('-', '−');
}
