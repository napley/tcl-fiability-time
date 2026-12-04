/**
 * Période de service affichée : une colonne par jour dans la grille, donc une largeur
 * bornée. Même limite que la vue par défaut (dernières dates), côté interface et API.
 */
export const MAX_PERIOD_DAYS = 8;

/** Date `AAAA-MM-JJ` décalée de `days` jours (calcul en UTC, sans effet d'heure d'été). */
export function addDays(value: string, days: number): string {
  const date = new Date(`${value}T00:00:00.000Z`);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}

/** Dernière date autorisée pour une période commençant le `from`. */
export function maxPeriodEnd(from: string): string {
  return addDays(from, MAX_PERIOD_DAYS - 1);
}

/** Première date autorisée pour une période finissant le `to`. */
export function minPeriodStart(to: string): string {
  return addDays(to, -(MAX_PERIOD_DAYS - 1));
}

/**
 * Bornes effectives d'une période (dates déjà validées, `from` ≤ `to`) : une borne seule
 * donne MAX_PERIOD_DAYS jours à partir d'elle (ou jusqu'à elle), une période trop longue est raccourcie
 * par la fin. Sans borne, la période reste ouverte (MAX_PERIOD_DAYS dernières dates disponibles).
 */
export function clampPeriod(from: string, to: string): { from: string; to: string } {
  if (from && to) return { from, to: to > maxPeriodEnd(from) ? maxPeriodEnd(from) : to };
  if (from) return { from, to: maxPeriodEnd(from) };
  if (to) return { from: minPeriodStart(to), to };
  return { from: '', to: '' };
}
