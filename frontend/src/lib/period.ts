/**
 * Période de service affichée : une colonne par jour dans la grille, donc une largeur
 * bornée. Même limite que la vue par défaut (dernières dates), côté interface et API.
 */
export const MAX_PERIOD_DAYS = 8;

/**
 * Date `AAAA-MM-JJ` décalée de `days` jours (calcul en UTC, sans effet d'heure d'été).
 * Accepte aussi l'horodatage renvoyé par l'API (`2026-12-03T00:00:00.000Z`).
 */
export function addDays(value: string, days: number): string {
  const date = new Date(`${value.slice(0, 10)}T00:00:00.000Z`);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}

/** Nombre de jours de `from` à `to` (négatif si `to` est antérieure). */
export function daysBetween(from: string, to: string): number {
  return Math.round(
    (Date.parse(`${to.slice(0, 10)}T00:00:00.000Z`) - Date.parse(`${from.slice(0, 10)}T00:00:00.000Z`))
      / 86_400_000,
  );
}

/**
 * Décalages proposés pour la période de comparaison : semaines entières, pour comparer
 * chaque jour au même jour de la semaine.
 */
export const COMPARE_PRESETS = [
  { offset: -7, label: 'Semaine précédente (−7 j)' },
  { offset: -14, label: '2 semaines avant (−14 j)' },
  { offset: -28, label: '4 semaines avant (−28 j)' },
] as const;

/** Décalage de comparaison lu dans l'URL (`compare=-7`) : entier négatif, au plus un an. */
export function parseCompareOffset(value: string | null): number {
  const offset = Number(value);
  return /^-\d{1,3}$/.test(value ?? '') && offset >= -366 && offset < 0 ? offset : 0;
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
