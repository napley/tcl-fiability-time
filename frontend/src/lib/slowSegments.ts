/**
 * Tronçons où une ligne perd du temps (doc/site.md, « Où la ligne perd du temps ») : journées
 * retenues, choix des tronçons et textes. Exécuté tel quel par `node --test` : imports
 * d'exécution relatifs avec leur extension, alias « @/ » réservé aux types.
 */
import { DRIFT_STEADY_MAX_SEC } from './delays.ts';
import { formatMedianDelay } from './lineSummary.ts';
import { addDays } from './period.ts';
import type { DayMoment, DirectionDelay, EmptyGroupReason, SectionTimes, SlowdownGroup, SlowdownSegment, SlowSegment, SlowSegmentGroup } from '@/types';

/** Quatre semaines entières : un incident isolé pèse peu, un changement d'horaires s'efface en un mois. */
export const SLOW_SEGMENTS_DAYS = 28;
/** Première journée utilisée : positions GPS incomplètes avant. */
export const SLOW_SEGMENTS_SINCE = '2026-12-09';
/** Passages mesurés nécessaires pour donner une moyenne (journée entière ou heures de pointe). */
export const SLOW_SEGMENTS_MIN_TRIPS = 30;
export const SLOW_SEGMENTS_PER_DIRECTION = 5;
/** Perte de temps bornée : une valeur extrême ne fait pas une moyenne à elle seule. */
export const SLOW_SEGMENTS_MAX_DRIFT_SEC = 900;
/** Heures de pointe : heure prévue à l'arrêt de départ du tronçon, de `from` inclus à `to` exclu. */
export const MORNING_PEAK = { from: 7, to: 9 } as const;
export const EVENING_PEAK = { from: 16, to: 19 } as const;
/** Débuts des moments comparés pour trouver le pire, après le premier (0 h) ; les pointes en font partie. */
export const MOMENT_STARTS = [MORNING_PEAK.from, MORNING_PEAK.to, 11, 14, EVENING_PEAK.from, EVENING_PEAK.to];
/** Heures calmes, référence des ralentissements : avant `before` et à partir de `from`. */
export const CALM_HOURS = { before: 7, from: 20 } as const;
/** Les heures calmes ont moins de courses : référence admise avec moins de passages. */
export const CALM_MIN_TRIPS = 20;
/** Ralentissement : au moins 45 s et 30 % de plus qu'aux heures calmes (mesure du 28/12/2026). */
export const SLOWDOWN_MIN_SEC = 45;
export const SLOWDOWN_MIN_SHARE = 0.3;
/** Au-delà de 3 minutes de plus : ralentissement fort (rouge), comme un point noir. */
export const SLOWDOWN_BAD_SEC = 180;
/** Part d'horaires ronds à la minute à partir de laquelle la ligne est dite arrondie. */
const ROUNDED_MIN_SHARE = 0.9;

/**
 * Vacances scolaires de la zone A (Lyon), du premier au dernier jour sans cours ; à compléter
 * chaque année (education.gouv.fr). Une période absente n'est simplement pas signalée.
 */
const SCHOOL_HOLIDAYS: readonly (readonly [string, string])[] = [
  ['2026-12-20', '2027-01-03'],
  ['2027-02-14', '2027-02-28'],
  ['2027-04-11', '2027-04-25'],
  ['2027-07-04', '2027-08-31'],
];

export function isSchoolHoliday(date: string): boolean {
  return SCHOOL_HOLIDAYS.some(([first, last]) => date >= first && date <= last);
}

/** Dimanche de Pâques (calendrier grégorien, algorithme de Meeus). */
function easterSunday(year: number): string {
  const a = year % 19;
  const b = Math.floor(year / 100);
  const c = year % 100;
  const h = (19 * a + b - Math.floor(b / 4) - Math.floor((b - Math.floor((b + 8) / 25) + 1) / 3) + 15) % 30;
  const l = (32 + 2 * (b % 4) + 2 * Math.floor(c / 4) - h - (c % 4)) % 7;
  const m = Math.floor((a + 11 * h + 22 * l) / 451);
  const n = h + l - 7 * m + 114;
  return `${year}-${String(Math.floor(n / 31)).padStart(2, '0')}-${String((n % 31) + 1).padStart(2, '0')}`;
}

const FIXED_HOLIDAYS = ['01-01', '05-01', '05-08', '07-14', '08-15', '11-01', '11-11', '12-25'];

/** Jour férié en France métropolitaine : TCL y applique ses horaires du dimanche. */
export function isPublicHoliday(date: string): boolean {
  if (FIXED_HOLIDAYS.includes(date.slice(5))) return true;
  const easter = easterSunday(Number(date.slice(0, 4)));
  return [1, 39, 50].some((days) => addDays(easter, days) === date);
}

/** Journées retenues : du lundi au vendredi, hors jours fériés, sur les 28 jours finissant le `lastDate`. */
export function slowSegmentDates(lastDate: string): string[] {
  return Array.from({ length: SLOW_SEGMENTS_DAYS }, (_, index) => addDays(lastDate, index + 1 - SLOW_SEGMENTS_DAYS))
    .filter((date) => {
      const weekday = new Date(`${date}T00:00:00.000Z`).getUTCDay();
      return date >= SLOW_SEGMENTS_SINCE && weekday !== 0 && weekday !== 6 && !isPublicHoliday(date);
    });
}

/** Tronçon tel que lu en base : moyennes en secondes, nulles sans aucun passage. */
export interface SegmentRow {
  /** Terminus le plus fréquent, sous lequel le tronçon est rangé. */
  direction_id: string;
  /** Tous les terminus dont les courses passent par ce tronçon. */
  direction_ids: string[];
  from_stop_id: string;
  to_stop_id: string;
  from_name: string;
  to_name: string;
  trip_count: number;
  mean_sec: number;
  morning_count: number;
  morning_sec: number | null;
  evening_count: number;
  evening_sec: number | null;
  /** Au pire moment de la ligne, hors heures de pointe. */
  worst_count: number;
  worst_sec: number | null;
  /** Passages dont l'horaire prévu est rond à la minute. */
  rounded_count: number;
  /** Temps de parcours réels médians, arrêt compris. */
  calm_count: number;
  calm_run_sec: number | null;
  morning_run_sec: number | null;
  evening_run_sec: number | null;
}

/** Retards médians des courses mesurées, par moment (rang dans la journée) ; `direction_id` null : toute la ligne. */
export interface DelayRow {
  direction_id: string | null;
  moment: number;
  trip_count: number;
  start_sec: number;
  end_sec: number;
}

/** Moment où la ligne arrive le plus en retard ; null si elle n'a jamais plus d'une minute de retard. */
export function worstMoment(rows: DelayRow[]): DayMoment | null {
  const late = rows.filter((row) => (
    row.direction_id === null && row.trip_count >= SLOW_SEGMENTS_MIN_TRIPS && row.end_sec > DRIFT_STEADY_MAX_SEC));
  if (late.length === 0) return null;
  const { moment } = late.reduce((a, b) => (b.end_sec > a.end_sec ? b : a));
  return { from: MOMENT_STARTS[moment - 1] ?? 0, to: MOMENT_STARTS[moment] ?? 24 };
}

/** Vrai si le moment est une heure de pointe, déjà donnée par sa propre colonne. */
export function isPeak(moment: DayMoment): boolean {
  return [MORNING_PEAK, EVENING_PEAK].some(({ from, to }) => from === moment.from && to === moment.to);
}

/** Retards des terminus principaux à ce moment. */
export function delaysAt(rows: DelayRow[], moment: DayMoment | null, directions: string[]): DirectionDelay[] {
  if (!moment) return [];
  return rows
    .flatMap(({ direction_id, moment: rank, trip_count, start_sec, end_sec }) => (
      direction_id !== null && directions.includes(direction_id) && trip_count >= SLOW_SEGMENTS_MIN_TRIPS
        && (MOMENT_STARTS[rank - 1] ?? 0) === moment.from
        ? [{ direction_id, start_sec, end_sec }] : []))
    .sort((a, b) => a.direction_id.localeCompare(b.direction_id, 'fr', { numeric: true }));
}

/** « 5,3 min de retard au départ, 8,8 min de retard à l'arrivée. Le retard s'accumule tout au long du trajet. » */
export function delayText(delay: DirectionDelay, group: SlowSegmentGroup | undefined): string {
  const text = `${formatMedianDelay(delay.start_sec)} au départ, ${formatMedianDelay(delay.end_sec)} à l’arrivée.`;
  if (delay.end_sec - delay.start_sec > DRIFT_STEADY_MAX_SEC) {
    return group?.empty?.kind === 'none' ? `${text} Le retard s’accumule tout au long du trajet.` : text;
  }
  return delay.start_sec > DRIFT_STEADY_MAX_SEC ? `${text} L’essentiel du retard est déjà là au départ.` : text;
}

/** Pire moyenne du tronçon : journée entière, une des heures de pointe ou le pire moment de la ligne. */
export function worstMean(segment: SlowSegment): number {
  return Math.max(segment.mean_sec, ...[segment.morning_sec, segment.evening_sec, segment.worst_sec]
    .map((seconds) => seconds ?? -Infinity));
}

/**
 * Tronçons à afficher, par terminus : ceux qui perdent plus d'une minute en moyenne (au-delà du
 * bruit de mesure) sur la journée, à une heure de pointe ou au pire moment, les pires d'abord.
 */
export function groupSlowSegments(rows: SegmentRow[]): SlowSegmentGroup[] {
  const groups = new Map<string, SlowSegment[]>();
  for (const row of rows) {
    if (row.trip_count < SLOW_SEGMENTS_MIN_TRIPS) continue;
    const segment: SlowSegment = {
      from_stop_id: row.from_stop_id,
      to_stop_id: row.to_stop_id,
      from_name: row.from_name,
      to_name: row.to_name,
      trip_count: row.trip_count,
      mean_sec: row.mean_sec,
      morning_sec: row.morning_count >= SLOW_SEGMENTS_MIN_TRIPS ? row.morning_sec : null,
      evening_sec: row.evening_count >= SLOW_SEGMENTS_MIN_TRIPS ? row.evening_sec : null,
      worst_sec: row.worst_count >= SLOW_SEGMENTS_MIN_TRIPS ? row.worst_sec : null,
    };
    if (worstMean(segment) <= DRIFT_STEADY_MAX_SEC) continue;
    groups.set(row.direction_id, [...(groups.get(row.direction_id) ?? []), segment]);
  }
  return worstFirst(groups, worstMean);
}

/** Groupes par terminus dans l'ordre alphabétique, leurs pires tronçons d'abord. */
function worstFirst<T>(groups: Map<string, T[]>, score: (segment: T) => number) {
  return [...groups]
    .sort(([a], [b]) => a.localeCompare(b, 'fr', { numeric: true }))
    .map(([direction_id, segments]) => ({
      direction_id,
      segments: segments.sort((a, b) => score(b) - score(a)).slice(0, SLOW_SEGMENTS_PER_DIRECTION),
    }));
}

/** Temps de parcours d'un tronçon, chacun nul sans assez de passages. */
export function sectionTimes(row: SegmentRow): SectionTimes {
  return {
    from_name: row.from_name,
    to_name: row.to_name,
    calm_sec: row.calm_count >= CALM_MIN_TRIPS ? row.calm_run_sec : null,
    morning_sec: row.morning_count >= SLOW_SEGMENTS_MIN_TRIPS ? row.morning_run_sec : null,
    evening_sec: row.evening_count >= SLOW_SEGMENTS_MIN_TRIPS ? row.evening_run_sec : null,
  };
}

export type SlowdownLevel = 'is-steady' | 'is-slow' | 'is-bad' | 'is-unknown';

/** Temps de pointe comparé aux heures calmes : stable, ralenti, fortement ralenti. */
export function slowdownLevel(calmSec: number, seconds: number | null): SlowdownLevel {
  if (seconds === null) return 'is-unknown';
  const extra = seconds - calmSec;
  if (extra < SLOWDOWN_MIN_SEC || extra < calmSec * SLOWDOWN_MIN_SHARE) return 'is-steady';
  return extra > SLOWDOWN_BAD_SEC ? 'is-bad' : 'is-slow';
}

const isSlowdown = (level: SlowdownLevel) => level === 'is-slow' || level === 'is-bad';

/** Temps en plus au pire moment de pointe. */
function extraTime(segment: SlowdownSegment): number {
  return Math.max(segment.morning_sec ?? -Infinity, segment.evening_sec ?? -Infinity) - segment.calm_sec;
}

/** Ralentissements par terminus, les plus longs d'abord. */
export function groupSlowdowns(rows: SegmentRow[]): SlowdownGroup[] {
  const groups = new Map<string, SlowdownSegment[]>();
  for (const row of rows) {
    const times = sectionTimes(row);
    const calm = times.calm_sec;
    if (calm === null || calm <= 0) continue;
    if (![times.morning_sec, times.evening_sec].some((seconds) => isSlowdown(slowdownLevel(calm, seconds)))) continue;
    const segment = { ...times, calm_sec: calm, from_stop_id: row.from_stop_id, to_stop_id: row.to_stop_id };
    groups.set(row.direction_id, [...(groups.get(row.direction_id) ?? []), segment]);
  }
  return worstFirst(groups, extraTime);
}

/** Terminus principal : au moins cette part des courses mesurées ; les services partiels rares sont omis. */
export const MAIN_DIRECTION_MIN_SHARE = 0.1;

export function mainDirections(counts: { direction_id: string; trip_count: number }[]): string[] {
  const total = counts.reduce((sum, item) => sum + item.trip_count, 0);
  return counts.filter((item) => item.trip_count >= total * MAIN_DIRECTION_MIN_SHARE).map((item) => item.direction_id);
}

/** Vrai si le tronçon peut être comparé aux heures calmes. */
export function isComparable(row: SegmentRow): boolean {
  const { calm_sec, morning_sec, evening_sec } = sectionTimes(row);
  return calm_sec !== null && (morning_sec !== null || evening_sec !== null);
}

/**
 * Ajoute les terminus principaux sans tronçon retenu, avec la raison : sans eux, le lecteur
 * croirait à un oubli et n'aurait pas la carte de ce sens. `usable` : tronçon assez mesuré.
 */
export function withMainDirections<S extends { from_stop_id: string; to_stop_id: string }>(
  groups: { direction_id: string; segments: S[] }[],
  directions: string[],
  rows: SegmentRow[],
  usable: (row: SegmentRow) => boolean,
): { direction_id: string; segments: S[]; empty?: EmptyGroupReason }[] {
  const reason = (directionId: string): EmptyGroupReason => {
    const served = rows.filter((row) => row.direction_ids.includes(directionId));
    const shared = groups.find((group) => group.segments.some((segment) => served.some((row) => (
      row.from_stop_id === segment.from_stop_id && row.to_stop_id === segment.to_stop_id))));
    if (shared) return { kind: 'shared', direction_id: shared.direction_id };
    return { kind: served.some(usable) ? 'none' : 'insufficient' };
  };
  const missing = directions.filter((directionId) => !groups.some((group) => group.direction_id === directionId));
  return [...groups, ...missing.map((directionId) => ({ direction_id: directionId, segments: [], empty: reason(directionId) }))]
    .sort((a, b) => a.direction_id.localeCompare(b.direction_id, 'fr', { numeric: true }));
}

/** Horaires de la ligne ronds à la minute (bus), et non à la seconde (tram). */
export function hasRoundedSchedule(rows: SegmentRow[]): boolean {
  const total = rows.reduce((sum, row) => sum + row.trip_count, 0);
  return total > 0 && rows.reduce((sum, row) => sum + row.rounded_count, 0) >= total * ROUNDED_MIN_SHARE;
}

/** « de 11 h à 14 h », « avant 7 h », « après 19 h ». */
export function peakHours({ from, to }: DayMoment): string {
  if (from === 0) return `avant ${to} h`;
  return to === 24 ? `après ${from} h` : `de ${from} h à ${to} h`;
}

/** Temps de parcours à 10 s près : « 2 min 20 », « 7 min », « 50 s » ; « — » sans mesure. */
export function formatRunTime(seconds: number | null): string {
  if (seconds === null) return '—';
  const rounded = Math.round(seconds / 10) * 10;
  if (rounded < 60) return `${rounded} s`;
  const rest = rounded % 60;
  return `${Math.floor(rounded / 60)} min${rest ? ` ${rest} s` : ''}`;
}

/** Temps en plus qu'aux heures calmes, entre les deux temps tels qu'ils sont affichés : « +1 min 10 s ». */
export function formatExtraTime(calmSec: number, seconds: number): string {
  const rounded = (value: number) => Math.round(value / 10) * 10;
  return `+${formatRunTime(rounded(seconds) - rounded(calmSec))}`;
}

/**
 * Pire ralentissement de la ligne : « La Villette → Rouget de Lisle, 7 min 30 s de 16 h à 19 h
 * au lieu de 2 min 20 s ». Null sans ralentissement.
 */
export function slowdownsHeadline(groups: SlowdownGroup[]): string | null {
  const segments = groups.flatMap((group) => group.segments);
  if (segments.length === 0) return null;
  const worst = segments.reduce((a, b) => (extraTime(b) > extraTime(a) ? b : a));
  const evening = (worst.evening_sec ?? -Infinity) >= (worst.morning_sec ?? -Infinity);
  return `${worst.from_name} → ${worst.to_name}, `
    + `${formatRunTime(evening ? worst.evening_sec : worst.morning_sec)} ${peakHours(evening ? EVENING_PEAK : MORNING_PEAK)} `
    + `au lieu de ${formatRunTime(worst.calm_sec)}`;
}

/**
 * Pire tronçon de la ligne et son moment, pour le haut de l'encart : « La Villette → Rouget de Lisle,
 * +4,2 min de 16 h à 19 h ». Null sans tronçon lent.
 */
export function slowSegmentsHeadline(groups: SlowSegmentGroup[], moment: DayMoment | null = null): string | null {
  const segments = groups.flatMap((group) => group.segments);
  if (segments.length === 0) return null;
  const worst = segments.reduce((a, b) => (worstMean(b) > worstMean(a) ? b : a));
  const seconds = worstMean(worst);
  let when = 'sur la journée';
  if (seconds === worst.evening_sec) when = peakHours(EVENING_PEAK);
  else if (seconds === worst.morning_sec) when = peakHours(MORNING_PEAK);
  else if (moment && seconds === worst.worst_sec) when = peakHours(moment);
  return `${worst.from_name} → ${worst.to_name}, ${formatLostTime(seconds)} ${when}`;
}

/** Phrase de tête sans tronçon retenu : les arrêts en avance, s'il y en a, restent un point noir pour le voyageur. */
export function quietHeadline(earlyStopCount: number): string {
  if (earlyStopCount === 0) return 'Aucun point noir marqué.';
  return `Aucun tronçon lent, mais elle passe souvent en avance à ${earlyStopCount} arrêt${earlyStopCount > 1 ? 's' : ''}.`;
}

/** Temps perdu en moyenne : « +1,9 min », « −0,4 min », « — » sans assez de passages. */
export function formatLostTime(seconds: number | null): string {
  if (seconds === null) return '—';
  const tenths = Math.round(seconds / 6);
  const text = (Math.abs(tenths) / 10).toLocaleString('fr-FR', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  return `${tenths > 0 ? '+' : tenths < 0 ? '−' : ''}${text} min`;
}
