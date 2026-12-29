// Présentation d'une ligne rendue côté serveur (référencement) : terminus, arrêts, temps de trajet,
// ponctualité et suivi sur les dernières journées calculées ; chaque page de ligne a un contenu propre.
import { DAY_ON_TIME_GREEN_MIN, DAY_ON_TIME_ORANGE_MIN, onTimeShareStatus, ON_TIME_MAX_SEC, type DelayStatus } from './delays.ts';
import { earlyShare, earlyStatus, EARLY_SHARE_ORANGE, formatEarlyShare, type PassageCounts } from './earlyPassages.ts';
import { getLineGroupId, type LineGroupId } from './lineGroups.ts';

export const SUMMARY_DAYS = 7;
// En dessous, la part à l'heure n'est pas donnée (trop peu d'arrivées connues).
export const SUMMARY_MIN_ARRIVALS = 20;
// Trajets mesurés de bout en bout par GPS à partir desquels le temps réel est donné.
export const SUMMARY_MIN_MEASURED_RUNS = 20;
// Part des courses à partir de laquelle un terminus est un bout de la ligne, et non celui de courses partielles.
const MAIN_TERMINUS_MIN_SHARE = 0.2;
const MAX_LISTED_TERMINUS = 4;

/** Courses vers un terminus, et leur trajet le plus courant (null sans course suivie). */
export type LineDirectionSummary = {
  directionId: string;
  plannedTrips: number;
  route: {
    stopCount: number;
    scheduledSec: number | null; // médiane
    measuredSec: number | null; // médiane des trajets mesurés par GPS aux deux bouts
    measuredTrips: number;
  } | null;
};

export type LineSummaryData = {
  lineId: string;
  firstDate: string; // AAAA-MM-JJ
  lastDate: string;
  dayCount: number;
  plannedTrips: number;
  arrivalTrips: number; // arrivées mesurées ou estimées, annonces incohérentes exclues
  onTimeTrips: number; // dont à ±ON_TIME_MAX_SEC
  gpsArrivalTrips: number; // dont mesurées par GPS
  medianEndDelaySec: number | null;
  early: PassageCounts; // passages mesurés aux arrêts intermédiaires, dont en avance
  directions: LineDirectionSummary[];
};

const MONTHS = ['janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août',
  'septembre', 'octobre', 'novembre', 'décembre'];

export function frenchDate(isoDate: string): string {
  const [year, month, day] = isoDate.split('-').map(Number);
  return `${day === 1 ? '1er' : day} ${MONTHS[month - 1]} ${year}`;
}

export const integer = (value: number) => value.toLocaleString('fr-FR').replace(/ | /g, ' ');

export function onTimeShare(data: LineSummaryData): number | null {
  return data.arrivalTrips >= SUMMARY_MIN_ARRIVALS ? data.onTimeTrips / data.arrivalTrips : null;
}

export function formatMedianDelay(seconds: number): string {
  const minutes = Math.round(seconds / 6) / 10;
  if (minutes === 0) return 'à l’heure';
  const text = Math.abs(minutes).toLocaleString('fr-FR', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  return minutes > 0 ? `${text} min de retard` : `${text} min d’avance`;
}

/** Période couverte : « du 9 au 15 décembre 2026 » ou « le 15 décembre 2026 ». */
export function summaryPeriod(data: Pick<LineSummaryData, 'firstDate' | 'lastDate'>): string {
  if (data.firstDate === data.lastDate) return `le ${frenchDate(data.lastDate)}`;
  const [first, last] = [frenchDate(data.firstDate), frenchDate(data.lastDate)];
  const firstParts = first.split(' ');
  const lastParts = last.split(' ');
  const sameYear = firstParts[2] === lastParts[2];
  const sameMonth = sameYear && firstParts[1] === lastParts[1];
  const start = sameMonth ? firstParts[0] : sameYear ? `${firstParts[0]} ${firstParts[1]}` : first;
  return `du ${start} au ${last}`;
}

/** Présentation affichée : une phrase d'accroche, des chiffres clés, une ligne de précisions. */
export type LineFigure = {
  value: string;
  label: string;
  detail?: string;
  /** Évolution par rapport à la période précédente. */
  trend?: string;
  tone?: DelayStatus;
};
export type LineCard = { lineId: string; lead: string; figures: LineFigure[]; note: string };

const LINE_KINDS: Partial<Record<LineGroupId, string>> = {
  tramway: 'Le tramway',
  'tb-lines': 'Le trolleybus',
  bus: 'Le bus',
  metro: 'Le métro',
  funicular: 'Le funiculaire',
};

const joinNames = (names: string[]) => (
  names.length > 1 ? `${names.slice(0, -1).join(', ')} et ${names[names.length - 1]}` : names[0] ?? ''
);

/** « 29 », ou « 28 à 29 » quand la valeur dépend du sens. */
function range(values: number[]): string {
  const [min, max] = [Math.min(...values), Math.max(...values)];
  return min === max ? integer(min) : `${integer(min)} à ${integer(max)}`;
}

const inMinutes = (seconds: number[]) => `${range(seconds.map((value) => Math.round(value / 60)))} min`;

/** Bouts de la ligne et terminus des courses partielles, les plus desservis d'abord. */
function terminusGroups(data: LineSummaryData) {
  const directions = [...data.directions].sort((a, b) => b.plannedTrips - a.plannedTrips);
  const frequent = directions.filter(({ plannedTrips }) => plannedTrips >= data.plannedTrips * MAIN_TERMINUS_MIN_SHARE);
  const main = frequent.length > 0 ? frequent : directions;
  return { main, others: directions.filter((direction) => !main.includes(direction)) };
}

function punctualityClause(share: number): string {
  if (share >= DAY_ON_TIME_GREEN_MIN) return 'arrive presque toujours à l’heure';
  if (share >= DAY_ON_TIME_ORANGE_MIN) return 'arrive le plus souvent à l’heure';
  return share >= 0.5 ? 'n’arrive pas toujours à l’heure' : 'arrive rarement à l’heure';
}

/** « Le bus 88 relie A et B, et arrive presque toujours à l'heure. » */
function leadSentence(data: LineSummaryData, main: LineDirectionSummary[]): string {
  const name = `${LINE_KINDS[getLineGroupId(data.lineId)] ?? 'La ligne'} ${data.lineId}`;
  const names = main.map(({ directionId }) => directionId);
  const share = onTimeShare(data);
  const clause = share === null ? null : punctualityClause(share);
  if (names.length === 0) return clause ? `${name} ${clause}.` : `${name}.`;
  const route = `${name} ${names.length === 2 ? 'relie' : 'dessert'} ${joinNames(names)}`;
  if (share === null || !clause) return `${route}.`;
  return `${route}${share >= DAY_ON_TIME_ORANGE_MIN ? ', et' : ', mais'} ${clause}.`;
}

/** Durée et arrêts : tous les bouts de la ligne ou rien, un seul sens passerait pour la ligne entière. */
function routeFigures(main: LineDirectionSummary[]): LineFigure[] {
  const routes = main.flatMap(({ route }) => (route ? [route] : []));
  if (routes.length === 0 || routes.length < main.length) return [];
  const scheduled = routes.flatMap(({ scheduledSec }) => (scheduledSec === null ? [] : [scheduledSec]));
  const measured = routes.flatMap(({ measuredSec, measuredTrips }) => (
    measuredSec === null || measuredTrips < SUMMARY_MIN_MEASURED_RUNS ? [] : [measuredSec]
  ));
  const figures: LineFigure[] = [];
  if (scheduled.length === routes.length) {
    figures.push({
      value: inMinutes(scheduled),
      label: 'de trajet prévu',
      detail: measured.length === routes.length
        ? `${inMinutes(measured)} via GPS, hors abords des terminus` : undefined,
    });
  }
  figures.push({ value: range(routes.map(({ stopCount }) => stopCount)), label: 'arrêts par trajet' });
  return figures;
}

export function lineCard(data: LineSummaryData): LineCard {
  const { main, others } = terminusGroups(data);
  const share = onTimeShare(data);
  const figures: LineFigure[] = [];
  if (share !== null) {
    const median = data.medianEndDelaySec === null ? '' : `, ${formatMedianDelay(data.medianEndDelaySec)} en médiane`;
    figures.push({
      value: `${Math.round(share * 100)} %`,
      label: 'des arrivées à l’heure',
      detail: `à ${ON_TIME_MAX_SEC / 60} min près${median}`,
      tone: onTimeShareStatus(share),
    });
  }
  const early = earlyShare(data.early);
  if (early !== null) {
    figures.push({
      value: formatEarlyShare(early),
      label: 'des passages en avance aux arrêts',
      detail: 'de plus d’1 min',
      tone: earlyStatus(early),
    });
  }
  figures.push(...routeFigures(main));
  const perDay = Math.round(data.plannedTrips / data.dayCount);
  figures.push({ value: integer(perDay), label: perDay > 1 ? 'courses par jour' : 'course par jour', detail: 'en moyenne' });
  if (data.arrivalTrips > 0) {
    figures.push({
      value: `${Math.round((data.gpsArrivalTrips / data.arrivalTrips) * 100)} %`,
      label: 'des arrivées mesurées par GPS',
      detail: data.gpsArrivalTrips < data.arrivalTrips ? 'les autres sont estimées' : undefined,
    });
  }

  const days = data.dayCount > 1
    ? `Sur les ${data.dayCount} dernières journées calculées, ${summaryPeriod(data)}`
    : `Sur la dernière journée calculée, ${summaryPeriod(data)}`;
  const known = share === null
    ? 'trop peu d’arrivées connues pour donner une ponctualité'
    : `${integer(data.arrivalTrips)} arrivées connues pour ${integer(data.plannedTrips)} courses prévues`;
  let note = `${days} : ${known}.`;
  if (others.length > MAX_LISTED_TERMINUS) note += ' Certaines courses ont un autre terminus.';
  else if (others.length > 0) note += ` Autres terminus de certaines courses : ${joinNames(others.map(({ directionId }) => directionId))}.`;
  const warning = early !== null && early >= EARLY_SHARE_ORANGE
    ? ` Attention, environ un passage sur ${Math.round(1 / early)} est en avance.` : '';
  return { lineId: data.lineId, lead: `${leadSentence(data, main)}${warning}`, figures, note };
}

/** Ponctualité dans la meta description d'une ligne, ou null si elle est inconnue. */
export function summaryDescription(data: LineSummaryData): string | null {
  const share = onTimeShare(data);
  if (share === null) return null;
  const days = data.dayCount > 1 ? `les ${data.dayCount} dernières journées` : 'la dernière journée';
  return `${Math.round(share * 100)} % des arrivées à l’heure, à ${ON_TIME_MAX_SEC / 60} min près, sur ${days}.`;
}
