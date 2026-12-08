/**
 * Formatage et statut des courses, partagés par la barre d'un créneau (HourlyBar),
 * le tableau compact (TripTable), le détail d'une course (TripDetail) et le panneau
 * latéral (TripsPanel).
 */
import { delayStatus, PARTIAL_ARRIVAL_COVERAGE, STATUS_TEXT_CLASS } from '@/lib/delays';
import type { HourlyStat, TripJourney } from '@/types';

export function formatDuration(seconds: number | null): string {
  return seconds === null
    ? 'indisponible'
    : `${new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 1 }).format(seconds / 60)} min`;
}

export function formatDurationDelta(seconds: number | null): string {
  if (seconds === null) {
    return 'non estimé';
  }

  const sign = seconds > 0 ? '+' : seconds < 0 ? '−' : '';
  return `${sign}${new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 1 }).format(Math.abs(seconds) / 60)} min`;
}

/** Durée compacte pour le tableau : minutes arrondies (« 36 min »), « — » sans durée. */
export function formatCompactDuration(seconds: number | null): string {
  return seconds === null ? '—' : `${Math.round(seconds / 60)} min`;
}

export type DeltaSubject = 'departure' | 'arrival' | 'duration';

const DELTA_SUBJECTS: Record<DeltaSubject, { missing: string; onTime: string }> = {
  departure: { missing: 'Départ non estimé', onTime: 'Départ estimé à l’heure prévue' },
  arrival: { missing: 'Arrivée non estimée', onTime: 'Arrivée estimée à l’heure prévue' },
  duration: { missing: 'Durée non estimée', onTime: 'Trajet estimé de la durée prévue' },
};

/**
 * Infobulle d'un écart du tableau : sens de l'écart en toutes lettres, rappel qu'il s'agit
 * d'une estimation (« Arrivée estimée 3 min après l’heure prévue »).
 */
export function describeDelta(subject: DeltaSubject, seconds: number | null, isSuspect = false): string {
  const prefix = isSuspect ? 'Annonce incohérente, hors statistiques. ' : '';
  if (seconds === null) return prefix + DELTA_SUBJECTS[subject].missing;
  const minutes = Math.round(seconds / 60);
  if (minutes === 0) return prefix + DELTA_SUBJECTS[subject].onTime;
  const amount = `${Math.abs(minutes)} min`;
  if (subject === 'duration') {
    return `${prefix}Trajet estimé ${amount} plus ${minutes > 0 ? 'long' : 'court'} que prévu`;
  }
  const label = subject === 'departure' ? 'Départ estimé' : 'Arrivée estimée';
  return `${prefix}${label} ${amount} ${minutes > 0 ? 'après' : 'avant'} l’heure prévue`;
}

/** Écart compact pour le tableau : minutes arrondies et signées (« +3 », « −91 », « 0 »), « — » sans estimation. */
export function formatCompactDelta(seconds: number | null): string {
  if (seconds === null) return '—';
  const minutes = Math.round(seconds / 60);
  if (minutes === 0) return '0';
  return minutes > 0 ? `+${minutes}` : `−${Math.abs(minutes)}`;
}

export function getDifferenceClass(seconds: number | null): string {
  return STATUS_TEXT_CLASS[delayStatus(seconds)];
}

export function formatJourneyTime(seconds: number | null): string {
  if (seconds === null) {
    return '—';
  }

  const totalMinutes = Math.round(seconds / 60);
  const dayOffset = Math.floor(totalMinutes / (24 * 60));
  const minutesInDay = ((totalMinutes % (24 * 60)) + (24 * 60)) % (24 * 60);
  const hours = Math.floor(minutesInDay / 60);
  const minutes = minutesInDay % 60;
  const time = `${String(hours).padStart(2, '0')}:${String(minutes).padStart(2, '0')}`;
  return dayOffset === 0 ? time : `J${dayOffset > 0 ? '+' : ''}${dayOffset} ${time}`;
}

export type JourneyDataKind = 'complete' | 'start-only' | 'end-only' | 'theoretical' | 'missing' | 'suspect';

/**
 * Ce qu'on sait d'une course. « Vue dans le flux » ne suffit pas : une course peut n'y
 * figurer qu'avec l'horaire théorique (type T), sans aucune donnée temps réel.
 */
export function journeyDataKind(journey: TripJourney): JourneyDataKind {
  if (!journey.is_observed) return 'missing';
  if (journey.is_suspect) return 'suspect';
  const hasStart = journey.start_delay_sec !== null;
  const hasEnd = journey.end_delay_sec !== null;
  if (hasStart && hasEnd) return 'complete';
  if (hasStart) return 'start-only';
  if (hasEnd) return 'end-only';
  return 'theoretical';
}

export const JOURNEY_DATA_LABELS: Record<JourneyDataKind, string> = {
  complete: 'Départ et arrivée estimés',
  'start-only': 'Départ estimé seulement',
  'end-only': 'Arrivée estimée seulement',
  theoretical: 'Sans temps réel',
  missing: 'Non collectée',
  suspect: 'Annonce incohérente',
};

export function journeyDataStatus(journey: TripJourney): string {
  return JOURNEY_DATA_LABELS[journeyDataKind(journey)];
}

/** Où le retard a été estimé : au terminus même ou à un arrêt voisin (voir README, « Calculs »). */
export function measurementPlace(
  measuredAt: string | null,
  endpoint: string | null,
  atEndpoint: string,
  nearby: string,
): string | null {
  if (measuredAt === null) return null;
  return measuredAt === endpoint ? atEndpoint : nearby;
}

/** « mardi 1 décembre » (titre des panneaux). */
export function formatLongServiceDate(value: string): string {
  const serviceDate = new Date(`${value.slice(0, 10)}T12:00:00`);
  if (!Number.isFinite(serviceDate.getTime())) return value;
  return new Intl.DateTimeFormat('fr-FR', { weekday: 'long', day: 'numeric', month: 'long' }).format(serviceDate);
}

/** Courses prévues (GTFS), ou vues dans le flux s'il n'y a pas d'horaire rapproché. */
export function plannedTrips(stat: HourlyStat): number {
  const scheduled = Number(stat.scheduled_trip_count);
  return scheduled > 0 ? scheduled : Number(stat.trip_count);
}

/**
 * Note d'un créneau dont la couleur repose sur peu d'arrivées estimées (barre hachurée),
 * ou `null` si la couleur est fiable ou absente.
 */
export function partialColorNote(stats: HourlyStat[]): string | null {
  const arrivalEstimated = stats.reduce(
    (total, stat) => total + Number(stat.arrival_estimated_trip_count), 0,
  );
  const planned = stats.reduce((total, stat) => total + plannedTrips(stat), 0);
  if (arrivalEstimated === 0 || arrivalEstimated >= planned * PARTIAL_ARRIVAL_COVERAGE) return null;
  return `Couleur fondée sur ${arrivalEstimated} arrivée(s) estimée(s) `
    + `sur ${planned} course(s) prévue(s).`;
}

/** Ordre d'affichage : départ prévu, puis terminus, puis libellé. */
export function sortJourneys(journeys: TripJourney[]): TripJourney[] {
  return [...journeys].sort((first, second) => {
    if (first.departure_time_sec === null && second.departure_time_sec !== null) return 1;
    if (first.departure_time_sec !== null && second.departure_time_sec === null) return -1;
    return (first.departure_time_sec ?? 0) - (second.departure_time_sec ?? 0)
      || first.direction_id.localeCompare(second.direction_id, 'fr')
      || first.vehicle_label.localeCompare(second.vehicle_label, 'fr');
  });
}

/** Courses d'un créneau (route /api/trips). */
export async function fetchTrips(
  params: { lineId: string; serviceDate: string; hour: number; directionId?: string },
  signal: AbortSignal,
): Promise<TripJourney[]> {
  const query = new URLSearchParams({
    line: params.lineId,
    date: params.serviceDate.slice(0, 10),
    hour: String(params.hour),
  });
  if (params.directionId) {
    query.set('direction', params.directionId);
  }
  const response = await fetch(`/api/trips?${query.toString()}`, { signal });
  const data = await response.json() as TripJourney[] | { error?: string };
  if (!response.ok || !Array.isArray(data)) {
    throw new Error(!Array.isArray(data) ? data.error ?? 'Impossible de charger les courses.' : 'Réponse API invalide.');
  }
  return data;
}
