// État du réseau affiché à l'accueil (doc/site.md, « Le réseau ces 7 derniers jours ») : mêmes
// définitions que la présentation d'une ligne, sur toutes les lignes qui ont du temps réel.
import { onTimeShareStatus, ON_TIME_MAX_SEC, type DelayStatus } from './delays.ts';
import { earlyShare, earlyStatus, EARLY_SHARE_ORANGE, type PassageCounts } from './earlyPassages.ts';
import { getLineGroupId, type LineGroupId } from './lineGroups.ts';
import { formatMedianDelay, integer, SUMMARY_MIN_ARRIVALS, summaryPeriod, type LineFigure } from './lineSummary.ts';
import { addDays } from './period.ts';
import { isSchoolHoliday } from './slowSegments.ts';

export const NETWORK_DAYS = 7;
// Classement : assez d'arrivées connues, et assez de courses suivies pour représenter la ligne.
export const RANKING_MIN_ARRIVALS = 100;
export const RANKING_MIN_COVERAGE = 0.5;
/** Part minimale des arrivées mesurées par GPS : un score fait d'estimations ne se classe pas parmi des mesures. */
export const RANKING_MIN_GPS_SHARE = 0.5;
export const RANKING_SIZE = 5;
// Semaine précédente : au-delà de cet écart entre les parts mesurées par GPS, l'évolution
// viendrait en partie de la mesure (une arrivée estimée n'a pas la même précision).
export const COMPARISON_MAX_GPS_GAP = 0.1;

/** Filtre de l'accueil : mêmes familles que les liens de bas de page. `slug` : valeur dans l'adresse. */
export const NETWORK_KINDS = [
  { id: 'all', label: 'Toutes', slug: '' },
  { id: 'trams', label: 'Trams', slug: 'trams' },
  { id: 'c-lines', label: 'Lignes C', slug: 'lignes-c' },
  { id: 'others', label: 'Autres', slug: 'autres' },
] as const;
export type NetworkKind = (typeof NETWORK_KINDS)[number]['id'];

/** Paramètre du filtre de l'accueil dans l'adresse (`/?famille=trams`), absent pour toutes les lignes. */
export const KIND_PARAM = 'famille';
export const kindSlug = (kind: NetworkKind): string => NETWORK_KINDS.find(({ id }) => id === kind)?.slug ?? '';

/** Famille demandée par l'adresse ; toutes les lignes si elle est absente ou inconnue. */
export function parseKind(value: string | string[] | undefined): NetworkKind {
  const slug = Array.isArray(value) ? value[0] : value;
  return NETWORK_KINDS.find((kind) => kind.slug === slug)?.id ?? 'all';
}

export function networkKind(lineId: string): Exclude<NetworkKind, 'all'> {
  const group = getLineGroupId(lineId);
  if (group === 'tramway') return 'trams';
  return group === 'c-lines' ? 'c-lines' : 'others';
}

export type ArrivalCounts = {
  plannedTrips: number;
  arrivalTrips: number;
  onTimeTrips: number;
  lateTrips: number; // plus de ON_TIME_MAX_SEC de retard
  gpsArrivalTrips: number;
};
export type NetworkData = {
  medianEndDelaySec: number | null;
  days: (ArrivalCounts & { date: string })[]; // AAAA-MM-JJ, dans l'ordre
  previousDays: (ArrivalCounts & { date: string })[]; // les NETWORK_DAYS jours d'avant
  lines: (ArrivalCounts & { lineId: string })[]; // lignes avec au moins une arrivée connue
  early: (PassageCounts & { lineId: string })[];
};

export type NetworkDay = { date: string; label: string; percent: number | null; status: DelayStatus;
  previousPercent: number | null; // même jour de la semaine précédente, si elle est comparable
};
export type RankedLine = {
  lineId: string;
  name: string;
  percent: number;
  gpsPercent: number;
  status: DelayStatus;
  cause: string | null; // arrivées manquées : surtout en retard ou en avance, null sans aucune
};
export type EarlyLine = Pick<RankedLine, 'lineId' | 'name' | 'percent' | 'status'>;
export type NetworkCard = {
  lead: string;
  figures: LineFigure[];
  days: NetworkDay[];
  best: RankedLine[];
  worst: RankedLine[];
  all: RankedLine[]; // liste unique, à la place des deux autres, quand peu de lignes sont classées
  early: EarlyLine[];
  caution: string | null; // semaines comparées qui n'ont pas autant de vacances scolaires
  note: string;
};

const SHORT_KINDS: Partial<Record<LineGroupId, string>> = { tramway: 'Tram', 'tb-lines': 'Trolleybus', bus: 'Bus' };
export const shortName = (lineId: string) => `${SHORT_KINDS[getLineGroupId(lineId)] ?? 'Ligne'} ${lineId}`;
const WEEKDAYS = ['dim.', 'lun.', 'mar.', 'mer.', 'jeu.', 'ven.', 'sam.'];

const percent = (part: number, total: number) => Math.round((part / total) * 100);

function dayLabel(date: string): string {
  const [, month, day] = date.split('-');
  return `${WEEKDAYS[new Date(`${date}T12:00:00Z`).getUTCDay()]} ${day}/${month}`;
}

/** « Plus de 8 arrivées sur 10 sont à l'heure. » */
function leadSentence(share: number): string {
  const rounded = Math.round(share * 100);
  const tenths = Math.floor(rounded / 10);
  if (tenths === 0) return 'Moins d’une arrivée sur 10 est à l’heure.';
  if (tenths === 10) return 'Presque toutes les arrivées sont à l’heure.';
  const count = `${tenths} arrivée${tenths > 1 ? 's' : ''} sur 10`;
  return `${rounded % 10 === 0 ? count : `Plus de ${count}`} ${tenths > 1 ? 'sont' : 'est'} à l’heure.`;
}

function missedCause(earlyTrips: number, lateTrips: number): string | null {
  if (earlyTrips + lateTrips === 0) return null;
  return lateTrips >= earlyTrips ? 'surtout en retard' : 'surtout en avance';
}

/** Lignes qui passent le plus souvent en avance aux arrêts, dès EARLY_SHARE_ORANGE. */
export function rankEarlyLines(lines: NetworkData['early']): EarlyLine[] {
  return lines
    .flatMap((line) => {
      const share = earlyShare(line);
      return share !== null && share >= EARLY_SHARE_ORANGE ? [{ lineId: line.lineId, share }] : [];
    })
    .sort((a, b) => b.share - a.share)
    .slice(0, RANKING_SIZE)
    .map(({ lineId, share }) => ({
      lineId, name: shortName(lineId), percent: Math.round(share * 100), status: earlyStatus(share),
    }));
}

/**
 * Lignes les plus et les moins ponctuelles, aucune dans les deux listes ; trop peu de lignes pour
 * les remplir (trams) : une seule liste, de la plus à la moins ponctuelle.
 */
export function rankLines(
  lines: NetworkData['lines'],
  size = RANKING_SIZE,
): Pick<NetworkCard, 'best' | 'worst' | 'all'> {
  const ranked = lines
    .filter(({ plannedTrips, arrivalTrips, gpsArrivalTrips }) => (
      arrivalTrips >= RANKING_MIN_ARRIVALS
      && arrivalTrips >= plannedTrips * RANKING_MIN_COVERAGE
      && gpsArrivalTrips >= arrivalTrips * RANKING_MIN_GPS_SHARE))
    .sort((a, b) => b.onTimeTrips / b.arrivalTrips - a.onTimeTrips / a.arrivalTrips
      || b.arrivalTrips - a.arrivalTrips)
    .map(({ lineId, arrivalTrips, onTimeTrips, lateTrips, gpsArrivalTrips }) => ({
      lineId,
      name: shortName(lineId),
      percent: percent(onTimeTrips, arrivalTrips),
      gpsPercent: percent(gpsArrivalTrips, arrivalTrips),
      status: onTimeShareStatus(onTimeTrips / arrivalTrips),
      cause: missedCause(arrivalTrips - onTimeTrips - lateTrips, lateTrips),
    }));
  return ranked.length < 2 * size
    ? { best: [], worst: [], all: ranked }
    : { best: ranked.slice(0, size), worst: ranked.slice(-size).reverse(), all: [] };
}

const total = (days: ArrivalCounts[], key: keyof ArrivalCounts) => days.reduce((sum, day) => sum + day[key], 0);
const holidayCount = (days: { date: string }[]) => days.filter(({ date }) => isSchoolHoliday(date)).length;

/** Semaine précédente comparable : chaque jour a le sien, connu, et la part mesurée par GPS est proche. */
function isComparable({ days, previousDays }: NetworkData): boolean {
  const known = new Set(previousDays.filter(({ arrivalTrips }) => arrivalTrips >= SUMMARY_MIN_ARRIVALS).map(({ date }) => date));
  if (!days.every(({ date }) => known.has(addDays(date, -NETWORK_DAYS)))) return false;
  const gps = (list: ArrivalCounts[]) => total(list, 'gpsArrivalTrips') / total(list, 'arrivalTrips');
  return Math.abs(gps(days) - gps(previousDays)) <= COMPARISON_MAX_GPS_GAP;
}

/** « +3 points par rapport aux 7 jours précédents », écart des parts affichées. */
function trendText(points: number): string {
  const change = points === 0 ? 'stable' : `${points > 0 ? '+' : '−'}${Math.abs(points)} point${Math.abs(points) > 1 ? 's' : ''}`;
  return `${change} par rapport aux ${NETWORK_DAYS} jours précédents`;
}

/** Contenu du bloc, null sans assez d'arrivées connues. */
export function networkCard(data: NetworkData, kind: NetworkKind = 'all'): NetworkCard | null {
  const sum = (key: keyof ArrivalCounts) => total(data.days, key);
  const arrivals = sum('arrivalTrips');
  if (arrivals < SUMMARY_MIN_ARRIVALS) return null;
  const share = sum('onTimeTrips') / arrivals;
  const holidays = holidayCount(data.days);
  const comparable = isComparable(data);
  const previousShare = total(data.previousDays, 'onTimeTrips') / total(data.previousDays, 'arrivalTrips');
  const previousHolidays = holidayCount(data.previousDays);
  const previousByDate = new Map(comparable ? data.previousDays.map((day) => [day.date, day]) : []);
  const figures: LineFigure[] = [{
    value: `${Math.round(share * 100)} %`,
    label: 'des arrivées à l’heure',
    detail: `à ${ON_TIME_MAX_SEC / 60} min près${data.medianEndDelaySec === null
      ? '' : `, ${formatMedianDelay(data.medianEndDelaySec)} en médiane`}`,
    ...(comparable ? { trend: trendText(Math.round(share * 100) - Math.round(previousShare * 100)) } : {}),
    tone: onTimeShareStatus(share),
  }, {
    value: integer(arrivals),
    label: 'arrivées connues',
    detail: `pour ${integer(sum('plannedTrips'))} courses prévues`,
  }, {
    value: `${percent(sum('gpsArrivalTrips'), arrivals)} %`,
    label: 'des arrivées mesurées par GPS',
    detail: 'les autres sont estimées',
  }, {
    value: integer(data.lines.length),
    label: 'lignes suivies',
    ...(kind === 'all' ? { detail: 'sans le métro ni les funiculaires' } : {}),
  }];
  const period = summaryPeriod({ firstDate: data.days[0].date, lastDate: data.days[data.days.length - 1].date });
  return {
    lead: leadSentence(share),
    figures,
    days: data.days.map(({ date, arrivalTrips, onTimeTrips }) => {
      const known = arrivalTrips >= SUMMARY_MIN_ARRIVALS;
      const previous = previousByDate.get(addDays(date, -NETWORK_DAYS));
      return {
        date,
        label: dayLabel(date),
        percent: known ? percent(onTimeTrips, arrivalTrips) : null,
        status: onTimeShareStatus(known ? onTimeTrips / arrivalTrips : null),
        previousPercent: previous ? percent(previous.onTimeTrips, previous.arrivalTrips) : null,
      };
    }),
    ...rankLines(data.lines),
    early: rankEarlyLines(data.early),
    caution: comparable && holidays !== previousHolidays
      ? `Comparaison à lire avec prudence : ${holidays || 'aucun'} jour${holidays > 1 ? 's' : ''} de vacances scolaires, `
        + `contre ${previousHolidays || 'aucun'} sur les ${NETWORK_DAYS} jours précédents.`
      : null,
    note: `Journées calculées ${period}${holidays > 0 ? `, dont ${holidays} de vacances scolaires` : ''}. `
      + 'Métro, funiculaires et lignes sans temps réel non compris. '
      + `Classement : lignes ayant au moins ${RANKING_MIN_ARRIVALS} arrivées connues, `
      + `${RANKING_MIN_COVERAGE * 100} % de leurs courses suivies jusqu’à l’arrivée et `
      + `${RANKING_MIN_GPS_SHARE * 100} % de leurs arrivées mesurées par GPS. `
      + 'Souvent en avance : part des passages mesurés par GPS plus d’une minute avant l’horaire, hors premier et derniers arrêts.',
  };
}

/** Courses d'une ligne un jour donné. */
export type NetworkRow = ArrivalCounts & { lineId: string; date: string };
export type NetworkView = { kind: NetworkKind; label: string; card: NetworkCard };

export function addUp(rows: ArrivalCounts[]): ArrivalCounts {
  return {
    plannedTrips: total(rows, 'plannedTrips'),
    arrivalTrips: total(rows, 'arrivalTrips'),
    onTimeTrips: total(rows, 'onTimeTrips'),
    lateTrips: total(rows, 'lateTrips'),
    gpsArrivalTrips: total(rows, 'gpsArrivalTrips'),
  };
}

/**
 * Bloc de chaque filtre, sans ceux qui n'ont pas assez d'arrivées connues. `rows` : les deux
 * dernières semaines ; `medians` : écart médian à l'arrivée des NETWORK_DAYS derniers jours.
 */
export function networkViews(
  rows: NetworkRow[],
  medians: Map<NetworkKind, number | null>,
  early: NetworkData['early'],
): NetworkView[] {
  if (rows.length === 0) return [];
  const lastDate = rows.reduce((last, { date }) => (date > last ? date : last), '');
  const firstDate = addDays(lastDate, 1 - NETWORK_DAYS);
  return NETWORK_KINDS.flatMap(({ id, label }) => {
    const wanted = (lineId: string) => id === 'all' || networkKind(lineId) === id;
    const daysOf = (list: NetworkRow[]) => {
      // Lignes sans aucune arrivée connue (métro, scolaires…) : hors du total des courses prévues.
      const lines = [...Map.groupBy(list, ({ lineId }) => lineId)].map(([lineId, own]) => ({ lineId, ...addUp(own) }))
        .filter(({ arrivalTrips }) => arrivalTrips > 0);
      const followed = new Set(lines.map(({ lineId }) => lineId));
      const days = [...Map.groupBy(list.filter(({ lineId }) => followed.has(lineId)), ({ date }) => date)]
        .map(([date, own]) => ({ date, ...addUp(own) }))
        .sort((a, b) => a.date.localeCompare(b.date));
      return { lines, days };
    };
    const own = rows.filter(({ lineId }) => wanted(lineId));
    const { lines, days } = daysOf(own.filter(({ date }) => date >= firstDate));
    const { days: previousDays } = daysOf(own.filter(({ date }) => date < firstDate));
    const card = networkCard({
      medianEndDelaySec: medians.get(id) ?? null,
      days,
      previousDays,
      lines,
      early: early.filter(({ lineId }) => wanted(lineId)),
    }, id);
    return card ? [{ kind: id, label, card }] : [];
  });
}
