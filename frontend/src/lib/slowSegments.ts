/**
 * Tronçons où une ligne perd du temps (doc/site.md, « Où la ligne perd du temps ») : journées
 * retenues, choix des tronçons et textes. Exécuté tel quel par `node --test` : imports
 * d'exécution relatifs avec leur extension, alias « @/ » réservé aux types.
 */
import { DRIFT_STEADY_MAX_SEC } from './delays.ts';
import { addDays } from './period.ts';
import type { SlowSegment, SlowSegmentGroup } from '@/types';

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
  direction_id: string;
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
}

/** Pire moyenne du tronçon : journée entière ou une des heures de pointe. */
export function worstMean(segment: SlowSegment): number {
  return Math.max(segment.mean_sec, segment.morning_sec ?? -Infinity, segment.evening_sec ?? -Infinity);
}

/**
 * Tronçons à afficher, par terminus : ceux qui perdent plus d'une minute en moyenne (au-delà du
 * bruit de mesure) sur la journée ou à une heure de pointe, les pires d'abord.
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
    };
    if (worstMean(segment) <= DRIFT_STEADY_MAX_SEC) continue;
    groups.set(row.direction_id, [...(groups.get(row.direction_id) ?? []), segment]);
  }
  return [...groups]
    .sort(([a], [b]) => a.localeCompare(b, 'fr', { numeric: true }))
    .map(([direction_id, segments]) => ({
      direction_id,
      segments: segments
        .sort((a, b) => worstMean(b) - worstMean(a))
        .slice(0, SLOW_SEGMENTS_PER_DIRECTION),
    }));
}

/**
 * Pire tronçon de la ligne et son moment, pour l'encart replié : « La Villette → Rouget de Lisle,
 * +4,2 min de 16 h à 19 h ». Null sans tronçon lent.
 */
export function slowSegmentsHeadline(groups: SlowSegmentGroup[]): string | null {
  const segments = groups.flatMap((group) => group.segments);
  if (segments.length === 0) return null;
  const worst = segments.reduce((a, b) => (worstMean(b) > worstMean(a) ? b : a));
  const seconds = worstMean(worst);
  const hours = (peak: { from: number; to: number }) => `de ${peak.from} h à ${peak.to} h`;
  let moment = 'sur la journée';
  if (seconds === worst.evening_sec) moment = hours(EVENING_PEAK);
  else if (seconds === worst.morning_sec) moment = hours(MORNING_PEAK);
  return `${worst.from_name} → ${worst.to_name}, ${formatLostTime(seconds)} ${moment}`;
}

/** Temps perdu en moyenne : « +1,9 min », « −0,4 min », « — » sans assez de passages. */
export function formatLostTime(seconds: number | null): string {
  if (seconds === null) return '—';
  const tenths = Math.round(seconds / 6);
  const text = (Math.abs(tenths) / 10).toLocaleString('fr-FR', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  return `${tenths > 0 ? '+' : tenths < 0 ? '−' : ''}${text} min`;
}
