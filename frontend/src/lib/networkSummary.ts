// État du réseau affiché à l'accueil (doc/site.md, « Le réseau ces 7 derniers jours ») : mêmes
// définitions que la présentation d'une ligne, sur toutes les lignes qui ont du temps réel.
import { onTimeShareStatus, ON_TIME_MAX_SEC, type DelayStatus } from './delays.ts';
import { earlyShare, earlyStatus, EARLY_SHARE_ORANGE, type PassageCounts } from './earlyPassages.ts';
import { getLineGroupId, type LineGroupId } from './lineGroups.ts';
import { formatMedianDelay, integer, SUMMARY_MIN_ARRIVALS, summaryPeriod, type LineFigure } from './lineSummary.ts';
import { isSchoolHoliday } from './slowSegments.ts';

export const NETWORK_DAYS = 7;
// Classement : assez d'arrivées connues, et assez de courses suivies pour représenter la ligne.
export const RANKING_MIN_ARRIVALS = 100;
export const RANKING_MIN_COVERAGE = 0.5;
export const RANKING_SIZE = 5;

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
  lines: (ArrivalCounts & { lineId: string })[]; // lignes avec au moins une arrivée connue
  early: (PassageCounts & { lineId: string })[];
};

export type NetworkDay = { date: string; label: string; percent: number | null; status: DelayStatus };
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
  early: EarlyLine[];
  note: string;
};

const SHORT_KINDS: Partial<Record<LineGroupId, string>> = { tramway: 'Tram', 'tb-lines': 'Trolleybus', bus: 'Bus' };
const shortName = (lineId: string) => `${SHORT_KINDS[getLineGroupId(lineId)] ?? 'Ligne'} ${lineId}`;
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

/** Lignes classées de la plus à la moins ponctuelle ; aucune n'est dans les deux listes. */
export function rankLines(lines: NetworkData['lines']): { best: RankedLine[]; worst: RankedLine[] } {
  const ranked = lines
    .filter(({ plannedTrips, arrivalTrips }) => (
      arrivalTrips >= RANKING_MIN_ARRIVALS && arrivalTrips >= plannedTrips * RANKING_MIN_COVERAGE))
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
  const size = Math.min(RANKING_SIZE, Math.floor(ranked.length / 2));
  return { best: ranked.slice(0, size), worst: size === 0 ? [] : ranked.slice(-size).reverse() };
}

/** Contenu du bloc, null sans assez d'arrivées connues. */
export function networkCard(data: NetworkData): NetworkCard | null {
  const sum = (key: keyof ArrivalCounts) => data.days.reduce((total, day) => total + day[key], 0);
  const arrivals = sum('arrivalTrips');
  if (arrivals < SUMMARY_MIN_ARRIVALS) return null;
  const share = sum('onTimeTrips') / arrivals;
  const holidays = data.days.filter(({ date }) => isSchoolHoliday(date)).length;
  const figures: LineFigure[] = [{
    value: `${Math.round(share * 100)} %`,
    label: 'des arrivées à l’heure',
    detail: `à ${ON_TIME_MAX_SEC / 60} min près${data.medianEndDelaySec === null
      ? '' : `, ${formatMedianDelay(data.medianEndDelaySec)} en médiane`}`,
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
    detail: 'sans le métro ni les funiculaires',
  }];
  const period = summaryPeriod({ firstDate: data.days[0].date, lastDate: data.days[data.days.length - 1].date });
  return {
    lead: leadSentence(share),
    figures,
    days: data.days.map(({ date, arrivalTrips, onTimeTrips }) => {
      const known = arrivalTrips >= SUMMARY_MIN_ARRIVALS;
      return {
        date,
        label: dayLabel(date),
        percent: known ? percent(onTimeTrips, arrivalTrips) : null,
        status: onTimeShareStatus(known ? onTimeTrips / arrivalTrips : null),
      };
    }),
    ...rankLines(data.lines),
    early: rankEarlyLines(data.early),
    note: `Journées calculées ${period}${holidays > 0 ? `, dont ${holidays} de vacances scolaires` : ''}. `
      + 'Métro, funiculaires et lignes sans temps réel non compris. '
      + `Classement : lignes ayant au moins ${RANKING_MIN_ARRIVALS} arrivées connues et `
      + `${RANKING_MIN_COVERAGE * 100} % de leurs courses suivies jusqu’à l’arrivée. `
      + 'Souvent en avance : part des passages mesurés par GPS plus d’une minute avant l’horaire, hors premier et derniers arrêts.',
  };
}
