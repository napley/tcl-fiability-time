/**
 * Comparaison de deux semaines au choix (doc/site.md, « Comparer deux semaines »), pour le réseau ou
 * une ligne : écart de ponctualité, et ce qui empêche de le lire tel quel.
 */
import { onTimeShareStatus, type DelayStatus } from './delays.ts';
import { SUMMARY_MIN_ARRIVALS, summaryPeriod } from './lineSummary.ts';
import {
  addUp,
  COMPARISON_MAX_GPS_GAP,
  NETWORK_KINDS,
  networkKind,
  RANKING_MIN_ARRIVALS,
  RANKING_MIN_COVERAGE,
  RANKING_SIZE,
  shortName,
  type ArrivalCounts,
  type NetworkKind,
  type NetworkRow,
} from './networkSummary.ts';
import { addDays, daysBetween } from './period.ts';
import { linePath } from './seo.ts';
import { isPublicHoliday, isSchoolHoliday } from './slowSegments.ts';

/** Écart d'une ligne cité : au moins 5 points, et plus que ce que le hasard explique (2 écarts types). */
export const CHANGE_MIN_POINTS = 5;
const CHANGE_MIN_DEVIATIONS = 2;
/** Offre signalée : au moins 10 % de courses prévues en plus ou en moins. */
const PLANNED_GAP = 0.1;
const WEEKDAYS = ['Lundi', 'Mardi', 'Mercredi', 'Jeudi', 'Vendredi', 'Samedi', 'Dimanche'];

export type WeekSide = { percent: number | null; status: DelayStatus; arrivals: number; planned: number };
export type LineChange = { lineId: string; name: string; before: number; after: number; points: number };
export type WeekComparison = {
  week: WeekSide;
  other: WeekSide;
  /** Écart en points de `week` par rapport à `other`, null si les deux semaines ne se comparent pas. */
  points: number | null;
  days: { label: string; week: number | null; other: number | null; points: number | null }[];
  warnings: string[];
  better: LineChange[];
  worse: LineChange[];
};
export type WeekChoice = { monday: string; label: string };
export type WeeksResponse = {
  /** Semaines entièrement calculées, la plus récente d'abord. */
  weeks: WeekChoice[];
  week: string | null;
  other: string | null;
  /** Une comparaison par famille de lignes ; seulement `all` pour une ligne. */
  comparisons: Partial<Record<NetworkKind, WeekComparison>>;
};

/** « du 21 au 27 décembre 2026 ». */
export const weekLabel = (monday: string) => summaryPeriod({ firstDate: monday, lastDate: addDays(monday, 6) });

export type WeekPair = { week: string; other: string };

/** Lundi `AAAA-MM-JJ` d'une adresse. */
const isMonday = (value: string | null): value is string => (
  value !== null && /^\d{4}-\d{2}-\d{2}$/.test(value) && new Date(`${value}T00:00:00.000Z`).getUTCDay() === 1);

/** Semaines comparées dans l'adresse (`week=2026-12-21&other=2026-12-14`), null si elles manquent ou sont invalides. */
export function parseWeekPair(search: string): WeekPair | null {
  const params = new URLSearchParams(search);
  const [week, other] = [params.get('week'), params.get('other')];
  return isMonday(week) && isMonday(other) && week !== other ? { week, other } : null;
}

/**
 * Page d'une ligne sur les deux semaines comparées : encart rempli, et grille heure par heure sur la
 * semaine la plus récente, comparée à l'autre (la grille ne se compare qu'à une période antérieure).
 */
export function lineWeeksPath(lineId: string, { week, other }: WeekPair): string {
  const [earlier, later] = week < other ? [week, other] : [other, week];
  const params = new URLSearchParams({
    week, other, from: later, to: addDays(later, 6), compare: String(daysBetween(later, earlier)),
  });
  return `${linePath(lineId)}&${params}`;
}

const share = ({ onTimeTrips, arrivalTrips }: ArrivalCounts) => onTimeTrips / arrivalTrips;
const gpsShare = ({ gpsArrivalTrips, arrivalTrips }: ArrivalCounts) => gpsArrivalTrips / arrivalTrips;
const isKnown = ({ arrivalTrips }: ArrivalCounts) => arrivalTrips >= SUMMARY_MIN_ARRIVALS;
const sameMeasure = (a: ArrivalCounts, b: ArrivalCounts) => Math.abs(gpsShare(a) - gpsShare(b)) <= COMPARISON_MAX_GPS_GAP;
const percentOf = (counts: ArrivalCounts) => (isKnown(counts) ? Math.round(share(counts) * 100) : null);
const difference = (a: number | null, b: number | null) => (a === null || b === null ? null : a - b);

/** « +3 », « −1 », « 0 » : tableaux et listes, où l'unité se répéterait à chaque ligne. */
export const signedPoints = (points: number) => `${points > 0 ? '+' : points < 0 ? '−' : ''}${Math.abs(points)}`;

/** « +3 points », « −1 point », « stable ». */
export function formatPoints(points: number): string {
  if (points === 0) return 'stable';
  return `${signedPoints(points)} point${Math.abs(points) > 1 ? 's' : ''}`;
}

function side(counts: ArrivalCounts): WeekSide {
  return {
    percent: percentOf(counts),
    status: onTimeShareStatus(isKnown(counts) ? share(counts) : null),
    arrivals: counts.arrivalTrips,
    planned: counts.plannedTrips,
  };
}

/** Jours particuliers en nombre différent : « Vacances scolaires : 7 jours, contre 2. » */
function dayWarning(name: string, isSpecial: (date: string) => boolean, week: string, other: string): string[] {
  const count = (monday: string) => WEEKDAYS.filter((_, index) => isSpecial(addDays(monday, index))).length;
  const [own, reference] = [count(week), count(other)];
  return own === reference ? []
    : [`${name} : ${own === 0 ? 'aucun jour' : `${own} jour${own > 1 ? 's' : ''}`}, contre ${reference || 'aucun'}.`];
}

/** Lignes dont la ponctualité change nettement, les plus fortes évolutions d'abord. */
function lineChanges(week: NetworkRow[], other: NetworkRow[]): Pick<WeekComparison, 'better' | 'worse'> {
  const byLine = (rows: NetworkRow[]) => new Map(
    [...Map.groupBy(rows, ({ lineId }) => lineId)].map(([lineId, own]) => [lineId, addUp(own)]));
  const isRanked = ({ arrivalTrips, plannedTrips }: ArrivalCounts) => (
    arrivalTrips >= RANKING_MIN_ARRIVALS && arrivalTrips >= plannedTrips * RANKING_MIN_COVERAGE);
  const reference = byLine(other);
  const changes = [...byLine(week)].flatMap(([lineId, after]) => {
    const before = reference.get(lineId);
    if (!before || !isRanked(after) || !isRanked(before) || !sameMeasure(after, before)) return [];
    const variance = (counts: ArrivalCounts) => (share(counts) * (1 - share(counts))) / counts.arrivalTrips;
    if (Math.abs(share(after) - share(before)) <= CHANGE_MIN_DEVIATIONS * Math.sqrt(variance(after) + variance(before))) return [];
    const [from, to] = [Math.round(share(before) * 100), Math.round(share(after) * 100)];
    return Math.abs(to - from) < CHANGE_MIN_POINTS ? []
      : [{ lineId, name: shortName(lineId), before: from, after: to, points: to - from }];
  }).sort((a, b) => b.points - a.points);
  return {
    better: changes.filter(({ points }) => points > 0).slice(0, RANKING_SIZE),
    worse: changes.filter(({ points }) => points < 0).reverse().slice(0, RANKING_SIZE),
  };
}

/** `weekRows`, `otherRows` : courses par ligne et par jour des semaines qui commencent à ces lundis. */
export function compareWeeks(week: string, weekRows: NetworkRow[], other: string, otherRows: NetworkRow[]): WeekComparison {
  // Lignes sans aucune arrivée connue (métro, scolaires…) : hors du total des courses prévues.
  const followed = (rows: NetworkRow[]) => {
    const lines = new Set(rows.filter(({ arrivalTrips }) => arrivalTrips > 0).map(({ lineId }) => lineId));
    return rows.filter(({ lineId }) => lines.has(lineId));
  };
  const [ownRows, referenceRows] = [followed(weekRows), followed(otherRows)];
  const [own, reference] = [addUp(ownRows), addUp(referenceRows)];
  const known = isKnown(own) && isKnown(reference);
  const comparable = known && sameMeasure(own, reference);
  const warnings: string[] = [];
  if (!known) {
    warnings.push('Trop peu d’arrivées connues sur l’une des deux semaines pour les comparer.');
  } else if (!comparable) {
    warnings.push(`Arrivées mesurées par GPS : ${Math.round(gpsShare(own) * 100)} %, contre ${Math.round(gpsShare(reference) * 100)} %. `
      + 'L’écart viendrait en partie de la mesure : il n’est pas affiché.');
  }
  warnings.push(...dayWarning('Vacances scolaires', isSchoolHoliday, week, other));
  warnings.push(...dayWarning('Jours fériés', isPublicHoliday, week, other));
  const offer = reference.plannedTrips > 0 ? own.plannedTrips / reference.plannedTrips - 1 : 0;
  if (Math.abs(offer) >= PLANNED_GAP) {
    warnings.push(`Courses prévues : ${Math.round(Math.abs(offer) * 100)} % de ${offer > 0 ? 'plus' : 'moins'}.`);
  }
  const days = WEEKDAYS.map((label, index) => {
    const on = (rows: NetworkRow[], monday: string) => addUp(rows.filter(({ date }) => date === addDays(monday, index)));
    const [ownDay, referenceDay] = [on(ownRows, week), on(referenceRows, other)];
    const values = { week: percentOf(ownDay), other: percentOf(referenceDay) };
    return { label, ...values, points: comparable ? difference(values.week, values.other) : null };
  });
  return {
    week: side(own),
    other: side(reference),
    points: comparable ? difference(percentOf(own), percentOf(reference)) : null,
    days,
    warnings,
    ...(comparable ? lineChanges(ownRows, referenceRows) : { better: [], worse: [] }),
  };
}

/** Une comparaison par filtre de l'accueil. */
export function compareWeeksByKind(
  week: string, weekRows: NetworkRow[], other: string, otherRows: NetworkRow[],
): WeeksResponse['comparisons'] {
  return Object.fromEntries(NETWORK_KINDS.map(({ id }) => {
    const wanted = ({ lineId }: NetworkRow) => id === 'all' || networkKind(lineId) === id;
    return [id, compareWeeks(week, weekRows.filter(wanted), other, otherRows.filter(wanted))];
  }));
}
