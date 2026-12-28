// Résumé d'une ligne rendu côté serveur (référencement) : quelques chiffres des dernières
// journées calculées, pour que chaque page de ligne ait un contenu propre.
import { ON_TIME_MAX_SEC } from './delays.ts';

export const SUMMARY_DAYS = 7;
// En dessous, la part à l'heure n'est pas donnée (trop peu d'arrivées connues).
export const SUMMARY_MIN_ARRIVALS = 20;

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
  directions: string[];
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

/** Phrases du résumé, dans l'ordre d'affichage. */
export function lineSummarySentences(data: LineSummaryData): string[] {
  const days = data.dayCount > 1
    ? `Sur les ${data.dayCount} dernières journées calculées`
    : 'Sur la dernière journée calculée';
  const sentences = [
    `${days} (${summaryPeriod(data)}) : ${integer(data.plannedTrips)} courses prévues, `
      + `${integer(data.arrivalTrips)} avec une arrivée mesurée ou estimée.`,
  ];
  const share = onTimeShare(data);
  if (share === null) {
    sentences.push('Trop peu d’arrivées connues pour donner une ponctualité.');
  } else {
    let text = `${Math.round(share * 100)} % des arrivées à ±${ON_TIME_MAX_SEC / 60} min de l’horaire prévu`;
    if (data.medianEndDelaySec !== null) text += `, ${formatMedianDelay(data.medianEndDelaySec)} en médiane`;
    if (data.gpsArrivalTrips > 0) {
      text += ` ; ${Math.round((data.gpsArrivalTrips / data.arrivalTrips) * 100)} % de ces arrivées mesurées par GPS`;
    }
    sentences.push(`${text}.`);
  }
  if (data.directions.length > 0) {
    sentences.push(`Terminus : ${data.directions.join(', ')}.`);
  }
  return sentences;
}

/** Fin de la meta description d'une ligne, ou null sans ponctualité. */
export function summaryDescription(data: LineSummaryData): string | null {
  const share = onTimeShare(data);
  if (share === null) return null;
  const days = data.dayCount > 1 ? `les ${data.dayCount} dernières journées` : 'la dernière journée';
  return `${Math.round(share * 100)} % des arrivées à ±${ON_TIME_MAX_SEC / 60} min sur ${days}.`;
}
