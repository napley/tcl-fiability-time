/**
 * Passages en avance aux arrêts (doc/calculs.md, « Passages en avance ») : règle commune à la
 * présentation d'une ligne, à « Où la ligne perd du temps » et au classement de l'accueil.
 */
import type { DelayStatus } from './delays.ts';

/** Avance à partir de laquelle un voyageur arrivé à l'heure rate son bus : au-delà de la précision GPS et de l'arrondi. */
export const EARLY_PASSAGE_SEC = 60;
/** Avance rattrapée d'un coup entre deux arrêts : véhicule placé sur la mauvaise branche d'une boucle, course écartée. */
const MAX_CATCH_UP_SEC = 300;
/** Passages nécessaires pour donner la part d'une ligne. */
export const EARLY_MIN_PASSAGES = 300;
/** Part de passages en avance signalée (orange), puis forte (rouge). */
export const EARLY_SHARE_ORANGE = 0.05;
export const EARLY_SHARE_RED = 0.1;
/** Arrêts cités : au moins 30 passages mesurés, dont 10 % en avance, 5 au plus par terminus. */
export const EARLY_STOP_MIN_PASSAGES = 30;
export const EARLY_STOP_MIN_SHARE = 0.1;
export const EARLY_STOPS_PER_DIRECTION = 5;

/**
 * Passages mesurés par GPS aux arrêts intermédiaires, un par ligne : `early` si le véhicule a plus
 * d'une minute d'avance et l'a encore à l'arrêt suivant (sinon il a attendu son heure). `where`
 * porte sur `arrets` (trip_stop_delays).
 */
export const earlyPassagesSql = (where: string) => `
  SELECT arrets.line_id, arrets.direction_id, passage.stop_id, passage.delay_sec,
         (passage.delay_sec < -${EARLY_PASSAGE_SEC} AND passage.next_delay_sec < -${EARLY_PASSAGE_SEC}) AS early
  FROM trip_stop_delays AS arrets
  CROSS JOIN LATERAL unnest(
    arrets.stop_ids[2:cardinality(arrets.stop_ids) - 2],
    arrets.delay_sec[2:cardinality(arrets.delay_sec) - 2],
    arrets.delay_sec[3:cardinality(arrets.delay_sec) - 1]
  ) AS passage(stop_id, delay_sec, next_delay_sec)
  WHERE ${where}
    AND arrets.source = 'mesure'
    AND passage.delay_sec IS NOT NULL
    AND passage.next_delay_sec IS NOT NULL
    AND NOT EXISTS (
      SELECT 1
      FROM unnest(
        arrets.delay_sec[2:cardinality(arrets.delay_sec) - 2],
        arrets.delay_sec[3:cardinality(arrets.delay_sec) - 1]
      ) AS suite(avant, apres)
      WHERE suite.avant < -${EARLY_PASSAGE_SEC} AND suite.apres - suite.avant > ${MAX_CATCH_UP_SEC})`;

export type PassageCounts = { passages: number; earlyPassages: number };

/** Part des passages en avance, null sans assez de passages mesurés. */
export function earlyShare({ passages, earlyPassages }: PassageCounts): number | null {
  return passages >= EARLY_MIN_PASSAGES ? earlyPassages / passages : null;
}

export function earlyStatus(share: number): DelayStatus {
  if (share >= EARLY_SHARE_RED) return 'rouge';
  return share >= EARLY_SHARE_ORANGE ? 'orange' : 'vert';
}

/** « 9 % », « < 1 % » plutôt qu'un « 0 % » trompeur, « 0 % » s'il n'y en a aucun. */
export function formatEarlyShare(share: number): string {
  return share > 0 && share < 0.01 ? '< 1 %' : `${Math.round(share * 100)} %`;
}

/** « 2,8 min » : avance médiane des passages en avance. */
export function formatAdvance(delaySec: number): string {
  return `${(Math.round(-delaySec / 6) / 10).toLocaleString('fr-FR', { minimumFractionDigits: 1 })} min`;
}

export type EarlyStop = { stop_id: string; stop_name: string; share: number; delay_sec: number };
export type EarlyStopRow = {
  direction_id: string; stop_id: string; stop_name: string; passages: number; early_passages: number; delay_sec: number | null;
};

/** Arrêts où la ligne passe souvent en avance, par terminus, les plus touchés d'abord. */
export function groupEarlyStops(rows: EarlyStopRow[]): { direction_id: string; stops: EarlyStop[] }[] {
  const groups = new Map<string, EarlyStop[]>();
  for (const { direction_id, stop_id, stop_name, passages, early_passages, delay_sec } of rows) {
    if (passages < EARLY_STOP_MIN_PASSAGES || delay_sec === null) continue;
    const share = early_passages / passages;
    if (share < EARLY_STOP_MIN_SHARE) continue;
    groups.set(direction_id, [...(groups.get(direction_id) ?? []), { stop_id, stop_name, share, delay_sec }]);
  }
  return [...groups]
    .sort(([a], [b]) => a.localeCompare(b, 'fr', { numeric: true }))
    .map(([direction_id, stops]) => ({
      direction_id, stops: stops.sort((a, b) => b.share - a.share).slice(0, EARLY_STOPS_PER_DIRECTION),
    }));
}
