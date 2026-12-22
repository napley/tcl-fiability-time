/**
 * Chiffres de la page privée `/audience` à partir des lignes de `site_audience`
 * (doc/site.md, « Mesure d'audience »). Exécuté tel quel par `node --test` : aucun import
 * d'exécution.
 */
import { AUDIENCE_KINDS, type AudienceKind } from './audience.ts';

/** Ligne de `site_audience`, dates en `AAAA-MM-JJ`. */
export interface AudienceRow {
  day: string;
  kind: AudienceKind;
  line_id: string;
  consulted_date: string | null;
  count: number;
}

/** Contenu consulté : tout sauf la visite. */
type ContentKind = Exclude<AudienceKind, 'visite'>;
export const CONTENT_KINDS: readonly ContentKind[] = ['ligne', 'journee', 'course', 'carte'];

export interface AudienceSummary {
  /** Visites par jour, du plus ancien à `today`, jours sans visite à 0. */
  visitsByDay: { day: string; count: number }[];
  /** Totaux de chaque type sur les 7 et les `days` derniers jours. */
  totals: { kind: AudienceKind; last7: number; lastPeriod: number }[];
  /** Lignes les plus consultées sur la période (somme du contenu consulté). */
  topLines: ({ line: string; total: number } & Record<ContentKind, number>)[];
  /** Journées de service les plus consultées (journée, course, carte). */
  topDates: { date: string; count: number }[];
}

export const AUDIENCE_PERIOD_DAYS = 30;
export const AUDIENCE_TOP_LINES = 15;
export const AUDIENCE_TOP_DATES = 10;

/** `AAAA-MM-JJ` décalé de `offset` jours (calendrier, sans fuseau). */
export function shiftDay(day: string, offset: number): string {
  const date = new Date(`${day}T00:00:00.000Z`);
  date.setUTCDate(date.getUTCDate() + offset);
  return date.toISOString().slice(0, 10);
}

/** Plus grand d'abord, puis ordre alphabétique : classement stable d'un rendu à l'autre. */
function byCountThenName<T>(count: (item: T) => number, name: (item: T) => string) {
  return (first: T, second: T) => count(second) - count(first) || name(first).localeCompare(name(second));
}

export function audienceSummary(rows: AudienceRow[], today: string, days = AUDIENCE_PERIOD_DAYS): AudienceSummary {
  const periodStart = shiftDay(today, -(days - 1));
  const weekStart = shiftDay(today, -6);
  const inPeriod = rows.filter((row) => row.day >= periodStart && row.day <= today);

  const visits = new Map<string, number>();
  const totals = new Map<AudienceKind, { last7: number; lastPeriod: number }>(
    AUDIENCE_KINDS.map((kind) => [kind, { last7: 0, lastPeriod: 0 }]),
  );
  const lines = new Map<string, Record<ContentKind, number>>();
  const dates = new Map<string, number>();

  for (const row of inPeriod) {
    const total = totals.get(row.kind);
    if (!total) continue;
    total.lastPeriod += row.count;
    if (row.day >= weekStart) total.last7 += row.count;
    if (row.kind === 'visite') {
      visits.set(row.day, (visits.get(row.day) ?? 0) + row.count);
      continue;
    }
    if (row.line_id) {
      const line = lines.get(row.line_id) ?? { ligne: 0, journee: 0, course: 0, carte: 0 };
      line[row.kind] += row.count;
      lines.set(row.line_id, line);
    }
    if (row.kind !== 'ligne' && row.consulted_date) {
      dates.set(row.consulted_date, (dates.get(row.consulted_date) ?? 0) + row.count);
    }
  }

  return {
    visitsByDay: Array.from({ length: days }, (_, index) => {
      const day = shiftDay(periodStart, index);
      return { day, count: visits.get(day) ?? 0 };
    }),
    totals: AUDIENCE_KINDS.map((kind) => ({ kind, ...totals.get(kind)! })),
    topLines: [...lines.entries()]
      .map(([line, counts]) => ({
        line, ...counts, total: CONTENT_KINDS.reduce((sum, kind) => sum + counts[kind], 0),
      }))
      .sort(byCountThenName((item) => item.total, (item) => item.line))
      .slice(0, AUDIENCE_TOP_LINES),
    topDates: [...dates.entries()]
      .map(([date, count]) => ({ date, count }))
      .sort(byCountThenName((item) => item.count, (item) => item.date))
      .slice(0, AUDIENCE_TOP_DATES),
  };
}
