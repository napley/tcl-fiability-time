/**
 * Arrêts d'une course (V3) : dérive des tronçons, couleurs, partie desservie d'un trajet
 * modifié. Exécuté tel quel par `node --test` : imports d'exécution relatifs avec leur
 * extension (`./delays.ts`), alias « @/ » réservé aux types.
 */
import {
  DRIFT_RECOVERED_BELOW_SEC,
  DRIFT_SLOW_MAX_SEC,
  DRIFT_STEADY_MAX_SEC,
} from './delays.ts';
import type { TripDetour, TripJourney, TripStop, TripStopsResponse } from '@/types';

export type TripStopsSource = TripStopsResponse['source'];

/** Arrêt tel que lu en base, avant le calcul des dérives. */
export type TripStopRow = Omit<TripStop, 'drift_sec'>;

/**
 * Dérive de chaque tronçon : retard à l'arrêt − retard au dernier arrêt précédent connu
 * (`doc/archives/plan-v3.md`, § 1). Null au premier arrêt connu et aux arrêts au retard inconnu ; un arrêt
 * inconnu au milieu ne coupe pas la chaîne, la dérive suivante part du dernier arrêt connu.
 */
export function withDrifts(stops: TripStopRow[]): TripStop[] {
  let previousDelay: number | null = null;
  return stops.map((stop) => {
    if (stop.delay_sec === null) return { ...stop, drift_sec: null };
    const drift = previousDelay === null ? null : stop.delay_sec - previousDelay;
    previousDelay = stop.delay_sec;
    return { ...stop, drift_sec: drift };
  });
}

export type DriftClass = 'is-recovered' | 'is-steady' | 'is-slow' | 'is-bad' | 'is-unknown';

/** Classe d'une dérive (seuils de `lib/delays.ts`) : rattrapée, stable, lente, point noir. */
export function driftClass(driftSec: number | null): DriftClass {
  if (driftSec === null || !Number.isFinite(driftSec)) return 'is-unknown';
  if (driftSec < DRIFT_RECOVERED_BELOW_SEC) return 'is-recovered';
  if (driftSec <= DRIFT_STEADY_MAX_SEC) return 'is-steady';
  return driftSec <= DRIFT_SLOW_MAX_SEC ? 'is-slow' : 'is-bad';
}

/**
 * Dérive en clair, seulement hors du bruit de mesure (au-delà d'une minute) :
 * « ▲ +3 min », « ▼ −2 min rattrapées » ; null sinon.
 */
export function driftLabel(driftSec: number | null): string | null {
  if (driftSec === null || Math.abs(driftSec) <= DRIFT_STEADY_MAX_SEC) return null;
  const minutes = Math.max(1, Math.round(Math.abs(driftSec) / 60));
  return driftSec > 0
    ? `▲ +${minutes} min`
    : `▼ −${minutes} min rattrapée${minutes > 1 ? 's' : ''}`;
}

/**
 * Premier tronçon d'une course mesurée par GPS : le départ est daté à la sortie d'un rayon de
 * 250 m autour du premier arrêt (environ 30 s ou plus après le départ réel), les arrêts
 * suivants par interpolation à leur passage. La dérive de ce tronçon penche vers un faux
 * rattrapage : affichée sans couleur ni texte, avec cette explication au survol.
 */
export const DEPARTURE_SEGMENT_NOTE = 'Dérive non colorée : le départ mesuré par GPS est daté '
  + 'à la sortie d’un rayon de 250 m autour du premier arrêt, environ 30 s ou plus après le '
  + 'départ réel, alors que les arrêts suivants sont datés à leur passage ; ce premier tronçon '
  + 'paraîtrait rattrapé à tort.';

export interface StopDrift {
  /** Rang du dernier arrêt précédent connu, point de départ de la dérive (null sans dérive). */
  from: number | null;
  className: DriftClass;
  /** Texte de la dérive au-delà d'une minute, null sinon (ou tronçon biaisé). */
  label: string | null;
  /** Premier tronçon d'une course `mesure`, compté depuis le départ mesuré : neutre. */
  biased: boolean;
}

/**
 * Dérive affichée à chaque arrêt (classe, texte, tronçon de départ biaisé d'une course `mesure`).
 * `departureIndex` : rang du premier arrêt desservi (`servedRange`), où le départ est mesuré
 * (0, sauf départ en cours de route d'un trajet modifié).
 */
export function stopDrifts(stops: TripStop[], source: TripStopsSource, departureIndex = 0): StopDrift[] {
  let previousKnown: number | null = null;
  return stops.map((stop, index) => {
    const from = stop.drift_sec === null ? null : previousKnown;
    if (stop.delay_sec !== null) previousKnown = index;
    // En `mesure`, le retard au premier arrêt desservi est toujours le départ mesuré (rayon de 250 m).
    const biased = source === 'mesure' && from === departureIndex;
    return {
      from,
      biased,
      className: biased ? 'is-unknown' : driftClass(stop.drift_sec),
      label: biased ? null : driftLabel(stop.drift_sec),
    };
  });
}

/**
 * Couleur du trait qui mène à chaque arrêt (élément 0 : null) : celle de la dérive de l'arrêt
 * connu suivant, sur tout le tronçon depuis le dernier arrêt connu (arrêts inconnus traversés
 * compris) ; `is-unknown` avant le premier arrêt connu et après le dernier.
 */
export function segmentClasses(drifts: StopDrift[], stops: TripStop[]): (DriftClass | null)[] {
  const classes: (DriftClass | null)[] = stops.map(() => null);
  let next: number | null = null;
  for (let index = stops.length - 1; index >= 1; index -= 1) {
    if (stops[index].delay_sec !== null) next = index;
    const drift = next === null ? null : drifts[next];
    classes[index] = drift && drift.from !== null && drift.from < index ? drift.className : 'is-unknown';
  }
  return classes;
}

type RouteFields = Pick<
  TripJourney,
  'route_modified' | 'served_start_offset_sec' | 'start_delay_stop_id' | 'end_delay_stop_id'
  | 'end_stop_id' | 'end_delay_source'
>;

/**
 * Côtés modifiés d'un trajet (doc/calculs.md) : départ en cours de route (premier arrêt
 * desservi après le premier arrêt prévu), fin avant le terminus (dernier arrêt desservi,
 * mesuré ou non, avant le terminus ; une estimation près du terminus, annonce `E` ou repli
 * GPS, n'en est pas une).
 */
export function routeModification(journey: RouteFields): { start: boolean; end: boolean } {
  if (!journey.route_modified) return { start: false, end: false };
  return {
    start: journey.served_start_offset_sec > 0,
    end: journey.end_delay_stop_id !== null
      && journey.end_delay_stop_id !== journey.end_stop_id
      && journey.end_delay_source !== 'estimation'
      && journey.end_delay_source !== 'repli_gps',
  };
}

/**
 * Rangs du premier et du dernier arrêt desservis (inclus) ; hors de cet intervalle, arrêts
 * prévus mais non desservis d'un trajet modifié (`start_delay_stop_id`, `end_delay_stop_id`
 * de la fiche, décidés par les positions). Boucle (même arrêt à deux rangs) : le rang qui
 * garde tous les retards connus dans la partie desservie.
 */
export function servedRange(
  stops: Pick<TripStop, 'stop_id' | 'delay_sec'>[],
  journey: RouteFields,
): { first: number; last: number } {
  let first = 0;
  let last = stops.length - 1;
  const modified = routeModification(journey);
  const known = stops.flatMap((stop, index) => (stop.delay_sec === null ? [] : [index]));
  const firstKnown = known.length > 0 ? known[0] : null;
  const lastKnown = known.length > 0 ? known[known.length - 1] : null;
  const ranksOf = (stopId: string | null, from: number, to: number) => {
    const ranks: number[] = [];
    for (let index = from; index <= to; index += 1) {
      if (stops[index].stop_id === stopId) ranks.push(index);
    }
    return ranks;
  };

  if (modified.start) {
    const ranks = ranksOf(journey.start_delay_stop_id, 1, firstKnown ?? stops.length - 1);
    if (ranks.length > 0) first = firstKnown === null ? ranks[0] : ranks[ranks.length - 1];
  }
  if (modified.end) {
    const ranks = ranksOf(journey.end_delay_stop_id, Math.max(first, lastKnown ?? first), stops.length - 2);
    if (ranks.length > 0) last = lastKnown === null ? ranks[ranks.length - 1] : ranks[0];
  }
  return { first, last };
}

/** Heure prévue d'un arrêt (« 08:04 ») ; au-delà de minuit (course de nuit), l'heure du jour. */
export function formatStopTime(seconds: number): string {
  const minutesInDay = ((Math.round(seconds / 60) % 1440) + 1440) % 1440;
  return `${String(Math.floor(minutesInDay / 60)).padStart(2, '0')}:${String(minutesInDay % 60).padStart(2, '0')}`;
}

/**
 * Durée d'un trajet arrondie à la minute (« 44 min », « 1 h 05 ») ; « — » sans durée. Les
 * dixièmes de minute (« 22,7 min ») donnaient une précision que les mesures n'ont pas.
 */
export function formatTripDuration(seconds: number | null): string {
  if (seconds === null) return '—';
  const minutes = Math.round(Math.abs(seconds) / 60);
  const sign = seconds < 0 && minutes > 0 ? '−' : '';
  if (minutes < 60) return `${sign}${minutes} min`;
  return `${sign}${Math.floor(minutes / 60)} h ${String(minutes % 60).padStart(2, '0')}`;
}

function isLonLat(value: unknown): value is [number, number] {
  return Array.isArray(value) && value.length === 2
    && typeof value[0] === 'number' && typeof value[1] === 'number'
    && Number.isFinite(value[0]) && Number.isFinite(value[1])
    && Math.abs(value[0]) <= 180 && Math.abs(value[1]) <= 90;
}

/**
 * Écarts au tracé d'une course (colonne `detours`, JSONB décodé par le pilote) pour
 * `stopCount` arrêts : un écart mal formé (rangs hors de la course ou dans le désordre, moins
 * de deux points valides) est écarté seul ; jamais d'erreur.
 */
export function toDetours(value: unknown, stopCount: number): TripDetour[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item: unknown): TripDetour[] => {
    if (typeof item !== 'object' || item === null) return [];
    const { from, to, points } = item as Record<string, unknown>;
    if (!Number.isInteger(from) || !Number.isInteger(to)) return [];
    const first = from as number;
    const last = to as number;
    if (first < 0 || first >= last || last >= stopCount) return [];
    if (!Array.isArray(points) || points.length < 2 || !points.every(isLonLat)) return [];
    return [{ from: first, to: last, points: points.map(([lon, lat]) => [lon, lat] as [number, number]) }];
  });
}

/** Arrêts d'une course (route /api/trips/stops). */
export async function fetchTripStops(
  params: { lineId: string; serviceDate: string; tripId: string },
  signal: AbortSignal,
): Promise<TripStopsResponse> {
  const query = new URLSearchParams({
    line: params.lineId,
    date: params.serviceDate.slice(0, 10),
    trip: params.tripId,
  });
  const response = await fetch(`/api/trips/stops?${query.toString()}`, { signal });
  const data = await response.json() as TripStopsResponse | { error?: string };
  if (!response.ok || !('stops' in data) || !Array.isArray(data.stops)) {
    throw new Error('error' in data && data.error ? data.error : 'Impossible de charger les arrêts de la course.');
  }
  return { ...data, detours: Array.isArray(data.detours) ? data.detours : [] };
}
