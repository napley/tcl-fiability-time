/**
 * Mesure d'audience (doc/site.md, « Mesure d’audience ») : signaux envoyés par le navigateur, comptés par
 * jour dans `site_audience`, sans cookie ni donnée sur les visiteurs. Exécuté tel quel par
 * `node --test` : aucun import d'exécution.
 */

export const AUDIENCE_KINDS = ['visite', 'ligne', 'journee', 'course', 'carte'] as const;
export type AudienceKind = (typeof AUDIENCE_KINDS)[number];

/** Signal validé : `line` vide pour une visite sans ligne, `date` null pour visite et ligne. */
export interface AudienceSignal {
  kind: AudienceKind;
  line: string;
  date: string | null;
}

/** Première journée de données du site : une journée consultée antérieure est refusée. */
export const AUDIENCE_FIRST_DATE = '2026-12-01';
/** Taille maximale du corps d'un signal (octets). */
export const AUDIENCE_MAX_BODY = 1024;
/** Signaux acceptés par adresse IP et par minute, comptés en mémoire seulement. */
export const AUDIENCE_RATE_LIMIT = 120;

const LINE_PATTERN = /^[A-Za-z0-9_-]{1,20}$/;
const DATED_KINDS: ReadonlySet<AudienceKind> = new Set(['journee', 'course', 'carte']);

function isAudienceKind(value: unknown): value is AudienceKind {
  return typeof value === 'string' && (AUDIENCE_KINDS as readonly string[]).includes(value);
}

function isCalendarDate(value: unknown): value is string {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const parsed = new Date(`${value}T00:00:00.000Z`);
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value;
}

/**
 * Signal validé, ou null : `kind` de la liste ; ligne obligatoire sauf pour une visite ;
 * journée consultée (`AAAA-MM-JJ`, du `AUDIENCE_FIRST_DATE` à `today`) obligatoire pour une
 * journée, une course ou la carte, ignorée sinon.
 */
export function parseAudienceSignal(body: unknown, today: string): AudienceSignal | null {
  if (typeof body !== 'object' || body === null || Array.isArray(body)) return null;
  const { kind, line, date } = body as Record<string, unknown>;
  if (!isAudienceKind(kind)) return null;
  const lineId = typeof line === 'string' ? line.trim() : '';
  if (line !== undefined && line !== null && !LINE_PATTERN.test(lineId)) return null;
  if (kind !== 'visite' && !lineId) return null;
  if (!DATED_KINDS.has(kind)) return { kind, line: lineId, date: null };
  if (!isCalendarDate(date) || date < AUDIENCE_FIRST_DATE || date > today) return null;
  return { kind, line: lineId, date };
}

const PARIS_DAY = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'Europe/Paris', year: 'numeric', month: '2-digit', day: '2-digit',
});

/** Jour `AAAA-MM-JJ` d'un instant, heure de Paris. */
export function parisDay(now: Date): string {
  return PARIS_DAY.format(now);
}

/**
 * Limite de débit en mémoire : `allow(clé, instant)` vrai tant que la clé a envoyé moins de
 * `limit` signaux dans la fenêtre en cours. Fenêtres expirées oubliées au passage.
 */
export function createRateLimiter(limit: number, windowMs: number) {
  const windows = new Map<string, { start: number; count: number }>();
  let lastSweep = 0;
  return function allow(key: string, nowMs: number): boolean {
    if (nowMs - lastSweep > windowMs) {
      for (const [stored, window] of windows) {
        if (nowMs - window.start >= windowMs) windows.delete(stored);
      }
      lastSweep = nowMs;
    }
    const window = windows.get(key);
    if (!window || nowMs - window.start >= windowMs) {
      windows.set(key, { start: nowMs, count: 1 });
      return true;
    }
    window.count += 1;
    return window.count <= limit;
  };
}

/** Navigateur qui demande à ne pas être suivi, ou piloté par un robot : aucun signal. */
export function shouldSendAudience(navigatorLike: {
  globalPrivacyControl?: boolean;
  doNotTrack?: string | null;
  webdriver?: boolean;
}): boolean {
  return !navigatorLike.globalPrivacyControl
    && navigatorLike.doNotTrack !== '1'
    && !navigatorLike.webdriver;
}

/**
 * Signal à envoyer pour un affichage : journée ramenée à `AAAA-MM-JJ` (l'API la renvoie
 * parfois en horodatage) ; null si la ligne manque (sauf visite) ou si la journée manque pour
 * une journée, une course ou la carte. La route refait toutes les vérifications.
 */
export function audienceSignal(kind: AudienceKind, line: string, date: string | null = null): AudienceSignal | null {
  const lineId = line.trim();
  if (kind !== 'visite' && !lineId) return null;
  if (!DATED_KINDS.has(kind)) return { kind, line: lineId, date: null };
  const day = date?.slice(0, 10) ?? '';
  return isCalendarDate(day) ? { kind, line: lineId, date: day } : null;
}

/**
 * Envoie un signal en tâche de fond (`sendBeacon`, repli `fetch` avec `keepalive`) : rien
 * n'est attendu, aucune erreur n'est affichée ; rien n'est envoyé si le navigateur refuse le
 * suivi (`shouldSendAudience`).
 */
export function sendAudienceSignal(signal: AudienceSignal | null): void {
  if (!signal || typeof window === 'undefined') return;
  try {
    if (!shouldSendAudience(navigator as Parameters<typeof shouldSendAudience>[0])) return;
    const body = JSON.stringify(signal);
    if (typeof navigator.sendBeacon === 'function'
      && navigator.sendBeacon('/api/audience', new Blob([body], { type: 'application/json' }))) {
      return;
    }
    void fetch('/api/audience', {
      method: 'POST', body, keepalive: true, headers: { 'Content-Type': 'application/json' },
    }).catch(() => undefined);
  } catch {
    // Le comptage ne doit jamais gêner l'affichage.
  }
}
