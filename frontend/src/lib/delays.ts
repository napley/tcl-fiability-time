/**
 * Seuils et couleurs des retards : seule définition côté frontend (grille, panneaux,
 * légende, /api/stats). Mêmes seuils que `status_color_for_duration_delta` côté
 * Python (scripts/aggregation/hourly.py) pour le champ `status_color` de l'export.
 */

export type DelayStatus = 'bleu' | 'vert' | 'orange' | 'rouge' | 'indisponible';

/** Retard (secondes) en dessous duquel on est en avance, au-dessus duquel on est en retard. */
export const EARLY_BELOW_SEC = -300;
export const ON_TIME_MAX_SEC = 300;
export const DELAYED_MAX_SEC = 900;

export function delayStatus(seconds: number | null | undefined): DelayStatus {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return 'indisponible';
  if (seconds < EARLY_BELOW_SEC) return 'bleu';
  if (seconds <= ON_TIME_MAX_SEC) return 'vert';
  return seconds <= DELAYED_MAX_SEC ? 'orange' : 'rouge';
}

export const STATUS_COLORS: Record<DelayStatus, string> = {
  bleu: '#3b82f6',
  vert: '#22c55e',
  orange: '#f97316',
  rouge: '#ef4444',
  indisponible: '#94a3b8',
};

/**
 * En dessous de cette part de courses prévues avec une arrivée estimée, la
 * couleur d'un créneau repose sur peu de données : la barre est hachurée.
 */
export const PARTIAL_ARRIVAL_COVERAGE = 0.5;

/**
 * Couleur d'une journée : part des courses (arrivée estimée) à ±ON_TIME_MAX_SEC.
 * Vert à partir de 90 %, orange à partir de 75 %, rouge en dessous (choix du 02/12/2026).
 */
export const DAY_ON_TIME_GREEN_MIN = 0.9;
export const DAY_ON_TIME_ORANGE_MIN = 0.75;

export function onTimeShareStatus(share: number | null): DelayStatus {
  if (share === null || !Number.isFinite(share)) return 'indisponible';
  if (share >= DAY_ON_TIME_GREEN_MIN) return 'vert';
  return share >= DAY_ON_TIME_ORANGE_MIN ? 'orange' : 'rouge';
}

/** Ordre de gravité, pour retenir le pire statut d'un créneau. */
export const STATUS_RANK: Record<DelayStatus, number> = {
  indisponible: -1,
  bleu: 0,
  vert: 1,
  orange: 2,
  rouge: 3,
};

/** Couleur d'un créneau : le pire statut de ses terminus (« indisponible » ne l'emporte jamais). */
export function worstStatus(statuses: DelayStatus[]): DelayStatus {
  return statuses.reduce(
    (worst, status) => (STATUS_RANK[status] > STATUS_RANK[worst] ? status : worst),
    statuses[0] ?? 'indisponible',
  );
}

/** Libellés de la légende (couleur de la grille = écart estimé à l'arrivée). */
export const STATUS_LABELS: Record<DelayStatus, string> = {
  bleu: 'Arrivée estimée avec plus de 5 min d’avance',
  vert: 'Arrivée estimée dans ±5 min',
  orange: 'Arrivée estimée avec 5 à 15 min de retard',
  rouge: 'Arrivée estimée avec plus de 15 min de retard',
  indisponible: 'Arrivée non estimable',
};

/** Classe CSS du texte d'un écart (teintes plus foncées pour la lisibilité). */
export const STATUS_TEXT_CLASS: Record<DelayStatus, string> = {
  bleu: ' is-early',
  vert: ' is-on-time',
  orange: ' is-delayed',
  rouge: ' is-late',
  indisponible: '',
};

/**
 * Dérive d'un tronçon (V3, vue d'une course) : retard à un arrêt − retard au dernier arrêt
 * précédent connu. Seuils distincts de ceux des retards (validés le 16/12/2026, à ajuster sur
 * les données réelles) : avec ±30 s à chaque arrêt, une dérive d'une minute ou moins est
 * dans le bruit de mesure. Rattrapé en dessous de −60 s, stable jusqu'à 60 s, lent jusqu'à
 * 180 s, au-delà point noir.
 */
export const DRIFT_RECOVERED_BELOW_SEC = -60;
export const DRIFT_STEADY_MAX_SEC = 60;
export const DRIFT_SLOW_MAX_SEC = 180;
