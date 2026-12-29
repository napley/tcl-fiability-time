// Présentation d'une ligne rendue côté serveur (référencement) : terminus, arrêts, temps de trajet,
// ponctualité et suivi sur les dernières journées calculées ; chaque page de ligne a un contenu propre.
import { ON_TIME_MAX_SEC } from './delays.ts';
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
  directions: LineDirectionSummary[];
};

const MONTHS = ['janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août',
  'septembre', 'octobre', 'novembre', 'décembre'];

export function frenchDate(isoDate: string): string {
  const [year, month, day] = isoDate.split('-').map(Number);
  return `${day === 1 ? '1er' : day} ${MONTHS[month - 1]} ${year}`;
}

const integer = (value: number) => value.toLocaleString('fr-FR').replace(/ | /g, ' ');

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

const LINE_KINDS: Partial<Record<LineGroupId, string>> = {
  tramway: 'de tramway ',
  'tb-lines': 'de trolleybus ',
  bus: 'de bus ',
  metro: 'de métro ',
  funicular: 'de funiculaire ',
};

const joinNames = (names: string[]) => (
  names.length > 1 ? `${names.slice(0, -1).join(', ')} et ${names[names.length - 1]}` : names[0] ?? ''
);

/** « 29 », ou « 28 à 29 » quand la valeur dépend du sens. */
function range(values: number[]): string {
  const [min, max] = [Math.min(...values), Math.max(...values)];
  return min === max ? integer(min) : `${integer(min)} à ${integer(max)}`;
}

const inMinutes = (seconds: number[]) => range(seconds.map((value) => Math.round(value / 60)));

/** Terminus, arrêts, temps de trajet, nombre de courses. */
function presentation(data: LineSummaryData): string {
  const name = `La ligne ${LINE_KINDS[getLineGroupId(data.lineId)] ?? ''}${data.lineId}`;
  const directions = [...data.directions].sort((a, b) => b.plannedTrips - a.plannedTrips);
  const frequent = directions.filter(({ plannedTrips }) => plannedTrips >= data.plannedTrips * MAIN_TERMINUS_MIN_SHARE);
  const main = frequent.length > 0 ? frequent : directions;
  const others = directions.filter((direction) => !main.includes(direction));
  const names = main.map(({ directionId }) => directionId);
  const sentences: string[] = [];
  if (names.length === 2) sentences.push(`${name} relie ${joinNames(names)}.`);
  else if (names.length > 0) sentences.push(`${name} a pour terminus ${joinNames(names)}.`);

  // Tous les bouts de la ligne ou rien : une valeur d'un seul sens passerait pour celle de la ligne.
  const routes = main.flatMap(({ route }) => (route ? [route] : []));
  if (routes.length > 0 && routes.length === main.length) {
    const stops = range(routes.map(({ stopCount }) => stopCount));
    const scheduled = routes.flatMap(({ scheduledSec }) => (scheduledSec === null ? [] : [scheduledSec]));
    const measured = routes.flatMap(({ measuredSec, measuredTrips }) => (
      measuredSec === null || measuredTrips < SUMMARY_MIN_MEASURED_RUNS ? [] : [measuredSec]
    ));
    let text = `Un trajet dessert ${stops} arrêts`;
    if (scheduled.length === routes.length) {
      text += measured.length === routes.length
        ? ` et dure ${inMinutes(measured)} min en réalité, pour ${inMinutes(scheduled)} min prévues`
        : ` et dure ${inMinutes(scheduled)} min d’après l’horaire`;
    }
    sentences.push(`${text}.`);
  }

  const perDay = Math.round(data.plannedTrips / data.dayCount);
  let trips = `${sentences.length > 0 ? 'Elle' : name} compte ${integer(perDay)} course${perDay > 1 ? 's' : ''} par jour en moyenne`;
  if (others.length > MAX_LISTED_TERMINUS) trips += ', dont certaines vers d’autres terminus';
  else if (others.length > 0) trips += `, dont certaines vers ${joinNames(others.map(({ directionId }) => directionId))}`;
  sentences.push(`${trips}.`);
  return sentences.join(' ');
}

function punctuality(data: LineSummaryData): string {
  const days = data.dayCount > 1
    ? `Sur les ${data.dayCount} dernières journées calculées`
    : 'Sur la dernière journée calculée';
  const share = onTimeShare(data);
  const start = `${days} (${summaryPeriod(data)})`;
  if (share === null) return `${start}, trop peu d’arrivées sont connues pour donner une ponctualité.`;
  const median = data.medianEndDelaySec === null ? '' : ` ; en médiane, ${formatMedianDelay(data.medianEndDelaySec)}`;
  return `${start}, ${Math.round(share * 100)} % des arrivées sont à l’heure, à ${ON_TIME_MAX_SEC / 60} min près${median}.`;
}

function tracking(data: LineSummaryData): string | null {
  if (data.arrivalTrips === 0) return null;
  const known = `${integer(data.arrivalTrips)} arrivées connues pour ${integer(data.plannedTrips)} courses prévues`;
  if (data.gpsArrivalTrips === 0) return `Pas de suivi GPS sur cette période : ${known}, toutes estimées d’après le temps réel.`;
  const share = Math.round((data.gpsArrivalTrips / data.arrivalTrips) * 100);
  return `Ligne suivie par GPS : ${known}, dont ${share} % mesurées par GPS${share < 100 ? ' et les autres estimées' : ''}.`;
}

/** Phrases de la présentation, dans l'ordre d'affichage : la ligne, sa ponctualité, son suivi. */
export function lineSummarySentences(data: LineSummaryData): string[] {
  return [presentation(data), punctuality(data), tracking(data)].filter((text) => text !== null);
}

/** Fin de la meta description d'une ligne, ou null sans ponctualité. */
export function summaryDescription(data: LineSummaryData): string | null {
  const share = onTimeShare(data);
  if (share === null) return null;
  const days = data.dayCount > 1 ? `les ${data.dayCount} dernières journées` : 'la dernière journée';
  return `${Math.round(share * 100)} % des arrivées à ±${ON_TIME_MAX_SEC / 60} min sur ${days}.`;
}
