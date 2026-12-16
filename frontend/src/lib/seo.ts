// Référencement : titres et descriptions par ligne, adresse publique du site.
// L'adresse vient de SITE_URL (.env du serveur), jamais écrite dans le dépôt : sans elle,
// ni URL canonique, ni sitemap (les URL absolues sont impossibles).

export const SITE_NAME = 'Fiabilité des lignes TCL';
export const SITE_DESCRIPTION =
  'La ponctualité des bus et trams TCL à Lyon, heure par heure, d’après les annonces temps réel et la position GPS des véhicules.';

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

export function lineTitle(lineId: string): string {
  return `Ligne ${lineId} : ponctualité heure par heure · ${SITE_NAME}`;
}

export function lineDescription(lineId: string): string {
  return `Ligne ${lineId} des TCL à Lyon : retards au départ et à l’arrivée, courses suivies, alertes trafic, heure par heure et jour par jour, d’après le temps réel.`;
}
