/**
 * Mise en forme des alertes trafic TCL (champs bruts de l'API Grand Lyon, voir
 * doc/api-donnees-grand-lyon.md) : titre, nature, cause et période lisibles.
 */
import type { ServiceAlert } from '@/types';

/**
 * Nature de l'alerte d'après `typeseverite` (effet GTFS-RT). Le flux n'utilise que
 * SIGNIFICANT_DELAYS (type « Perturbation ») et OTHER_EFFECT (« Information ») ;
 * les autres effets GTFS-RT sont traduits au cas où.
 */
const SEVERITY_LABELS: Record<string, string> = {
  SIGNIFICANT_DELAYS: 'Perturbation',
  OTHER_EFFECT: 'Information',
  NO_SERVICE: 'Service interrompu',
  REDUCED_SERVICE: 'Service réduit',
  DETOUR: 'Déviation',
  ADDITIONAL_SERVICE: 'Service renforcé',
  MODIFIED_SERVICE: 'Service modifié',
  STOP_MOVED: 'Arrêt déplacé',
  UNKNOWN_EFFECT: 'Information',
};

export function alertSeverityLabel(severity: string): string {
  return SEVERITY_LABELS[severity.trim()] ?? (severity.trim() || 'Information');
}

/** Perturbation (en rouge) ou simple information (en neutre). */
export function isDisruption(severity: string): boolean {
  return severity.trim() !== 'OTHER_EFFECT' && severity.trim() !== 'UNKNOWN_EFFECT';
}

/** Nombre de perturbations et d'informations, chaque nature comptée à part. */
export interface AlertCounts {
  disruptions: number;
  informations: number;
}

/**
 * Libellé des alertes (« 1 perturbation · 2 informations ») : une information (tarification
 * de la Rhônexpress, valable de 2025 à 2100) n'est pas une alerte trafic.
 */
export function alertCountLabel({ disruptions, informations }: AlertCounts): string {
  return [
    disruptions ? `${disruptions} perturbation${disruptions > 1 ? 's' : ''}` : '',
    informations ? `${informations} information${informations > 1 ? 's' : ''}` : '',
  ].filter(Boolean).join(' · ');
}

/** Pictogramme d'un groupe d'alertes : ⚠️ dès qu'il y a une perturbation, ℹ️ sinon. */
export function alertIcon({ disruptions }: AlertCounts): string {
  return disruptions > 0 ? '\u26A0\uFE0F' : '\u2139\uFE0F';
}

/**
 * Titre sans le tiret final que TCL ajoute à la plupart des titres (« Déviée deux sens - ») ;
 * le tiret qui précède une précision devient un point médian
 * (« Travaux de voirie -  jusqu'au 04/01/27 » → « Travaux de voirie · jusqu'au 04/01/27 »).
 */
export function cleanAlertTitle(title: string): string {
  return title
    .replace(/\s+/g, ' ')
    .replace(/\s*-\s*$/, '')
    .replace(/\s+-\s+/g, ' · ')
    .trim();
}

/** Cause avec une majuscule (« travaux de voirie » → « Travaux de voirie »). */
export function formatAlertCause(cause: string): string {
  const text = cause.trim();
  return text ? `${text.charAt(0).toLocaleUpperCase('fr')}${text.slice(1)}` : '';
}

interface LocalDateTime {
  date: string;
  time: string;
}

/** Horodatage sans fuseau (heure de Paris, « 2026-11-16T04:30:00 » ou « 2026-11-16 04:30:00 »). */
function parseLocalDateTime(value: string | null): LocalDateTime | null {
  const match = value?.match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/);
  if (!match) return null;
  const [, year, month, day, hours, minutes] = match;
  return { date: `${day}/${month}/${year}`, time: `${hours}:${minutes}` };
}

/** Période lisible : « Le 02/12/2026 de 10:31 à 15:30 », « Du 16/11/2026 04:30 au 01/03/2027 01:30 ». */
export function formatAlertPeriod(startsAt: string | null, endsAt: string | null): string {
  const start = parseLocalDateTime(startsAt);
  const end = parseLocalDateTime(endsAt);
  if (start && end) {
    return start.date === end.date
      ? `Le ${start.date} de ${start.time} à ${end.time}`
      : `Du ${start.date} ${start.time} au ${end.date} ${end.time}`;
  }
  if (start) return `À partir du ${start.date} ${start.time}`;
  if (end) return `Jusqu’au ${end.date} ${end.time}`;
  return '';
}

/** Ligne de détail sous le titre : cause et période. */
export function alertDetailLine(alert: ServiceAlert): string {
  return [formatAlertCause(alert.cause), formatAlertPeriod(alert.starts_at, alert.ends_at)]
    .filter(Boolean)
    .join(' · ');
}
