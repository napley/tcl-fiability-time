// Référencement : titres et descriptions par ligne, adresse publique du site.
// L'adresse vient de SITE_URL (.env du serveur), jamais écrite dans le dépôt : sans elle,
// ni URL canonique, ni sitemap (les URL absolues sont impossibles).

export const SITE_NAME = 'Fiabilité des lignes TCL à Lyon';
export const SITE_DESCRIPTION =
  'Ponctualité des transports en commun lyonnais (TCL), bus et trams : état du réseau, comparaison des semaines, ralentissements et vitesse réelle de chaque ligne, d’après le temps réel et le GPS des véhicules.';

// Identifiant de ligne tel qu'il figure dans les statistiques (T1, C13, JD808, NAVI1…).
const LINE_ID_PATTERN = /^[A-Za-z0-9]{1,12}$/;

/** Adresse publique du site, sans barre finale ; null si absente ou invalide. */
export function siteUrl(value: string | undefined = process.env.SITE_URL): string | null {
  const trimmed = value?.trim();
  if (!trimmed) return null;
  try {
    const url = new URL(trimmed);
    if (url.protocol !== 'https:' && url.protocol !== 'http:') return null;
    return `${url.origin}${url.pathname.replace(/\/+$/, '')}`;
  } catch {
    return null;
  }
}

/** Paramètre `line` utilisable dans les métadonnées, ou null. */
export function lineParam(value: string | string[] | undefined): string | null {
  const first = Array.isArray(value) ? value[0] : value;
  const trimmed = first?.trim() ?? '';
  return LINE_ID_PATTERN.test(trimmed) ? trimmed : null;
}

/** Chemin canonique d'une ligne (ou de l'accueil) : les autres paramètres (date, sens, comparaison) en sont exclus. */
export function linePath(lineId: string | null): string {
  return lineId ? `/?line=${encodeURIComponent(lineId)}` : '/';
}

/** Ancre du « Détail heure par heure » sur la page d'une ligne. */
export const HOURLY_DETAIL_ID = 'detail';

export function lineTitle(lineId: string): string {
  return `Ligne ${lineId} : ponctualité heure par heure · ${SITE_NAME}`;
}

/** Meta description d'une ligne : sa ponctualité (`summaryDescription`) d'abord, les moteurs coupent la fin. */
export function lineDescription(lineId: string, punctuality: string | null = null): string {
  const content = 'onctualité heure par heure, ralentissements, passages en avance et vitesse réelle, d’après le temps réel et le GPS des véhicules.';
  return `Ligne ${lineId} des transports en commun lyonnais (TCL) : ${punctuality ? `${punctuality} P` : 'p'}${content}`;
}

/** Titre principal de la page (`h1`) : propre à chaque ligne. */
export function pageHeading(lineId: string | null): string {
  return lineId ? `Ligne ${lineId} à Lyon : est-elle à l’heure ?` : 'À Lyon, votre ligne est-elle à l’heure ?';
}

/** Ligne choisie sans rechargement (`detail` : identifiant, vide sans ligne) : `Dashboard` → `PageHeading`. */
export const LINE_CHANGE_EVENT = 'tcl:line-change';

export interface LineGroup {
  label: string;
  lineIds: string[];
}

/** Lignes des liens de bas de page : trams, lignes C, puis les autres, en ordre numérique. */
export function groupLines(lineIds: string[]): LineGroup[] {
  const sorted = [...lineIds].sort((a, b) => a.localeCompare(b, 'fr', { numeric: true, sensitivity: 'base' }));
  const isTram = (lineId: string) => /^T\d+$/.test(lineId);
  const isC = (lineId: string) => /^C\d/.test(lineId);
  return [
    { label: 'Trams', lineIds: sorted.filter(isTram) },
    { label: 'Lignes C', lineIds: sorted.filter(isC) },
    { label: 'Autres lignes', lineIds: sorted.filter((lineId) => !isTram(lineId) && !isC(lineId)) },
  ].filter((group) => group.lineIds.length > 0);
}
