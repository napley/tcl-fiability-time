// Règles d'affichage du bloc « Statut » : état et prochaine exécution de chaque tâche
// (doc/archives/plan-statut.md, section 4). Aucun import d'exécution ni alias « @/ » : le fichier
// est exécuté tel quel par `node --test`.

export type TaskId = 'collect' | 'collect-vehicles' | 'aggregate';

export interface TaskRun {
  task: TaskId;
  last_success_at: string | null;
  last_attempt_at: string | null;
  last_attempt_ok: boolean | null;
}

// Identiques à deployment/run.sh (--interval) et deployment/tcl-aggregate.timer (OnCalendar) :
// tests/test_deployment.py vérifie la concordance.
export const COLLECT_INTERVAL_SEC = 120;
export const VEHICLES_INTERVAL_SEC = 30;
export const AGGREGATE_TIMES = ['05:30', '12:00'];

export type TaskState = 'ok' | 'late' | 'stopped' | 'running' | 'failed' | 'unknown';

// Seuils : annonces « en retard » au-delà de 600 s, positions de 300 s, « interrompue » de 1 800 s.
const COLLECT_LATE_SEC = 600;
const VEHICLES_LATE_SEC = 300;
const STOPPED_SEC = 1800;
// Calcul « en cours » pendant 6 h après la tentative, puis « en échec » ; en retard au-delà de 30 h.
const RUNNING_MAX_SEC = 6 * 3600;
const AGGREGATE_LATE_SEC = 30 * 3600;

const parisFormat = new Intl.DateTimeFormat('fr-FR', {
  timeZone: 'Europe/Paris',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
});

interface ParisTime {
  day: string;
  hour: number;
  minute: number;
}

function parisTime(date: Date): ParisTime {
  const parts: Record<string, string> = {};
  for (const part of parisFormat.formatToParts(date)) parts[part.type] = part.value;
  return { day: `${parts.year}-${parts.month}-${parts.day}`, hour: Number(parts.hour), minute: Number(parts.minute) };
}

const dayNumber = (day: string) => Date.parse(`${day}T00:00:00Z`) / 86_400_000;

/** Instant correspondant à `time` (HH:MM) le jour de Paris `day`, changements d'heure compris. */
function parisInstant(day: string, time: string): Date {
  const wall = Date.parse(`${day}T${time}:00Z`);
  let instant = wall;
  for (let i = 0; i < 2; i += 1) {
    const shown = parisTime(new Date(instant));
    const shownWall = Date.parse(`${shown.day}T${String(shown.hour).padStart(2, '0')}:${String(shown.minute).padStart(2, '0')}:00Z`);
    instant += wall - shownWall;
  }
  return new Date(instant);
}

const addDays = (day: string, days: number) => new Date((dayNumber(day) + days) * 86_400_000).toISOString().slice(0, 10);
const label = (time: string) => time.replace(':', 'h');

/** Créneaux de calcul autour de `now`, du plus ancien au plus récent (hier, aujourd'hui, demain). */
function slots(now: Date): { at: Date; time: string; day: string }[] {
  const today = parisTime(now).day;
  return [-1, 0, 1].flatMap((offset) => {
    const day = addDays(today, offset);
    return AGGREGATE_TIMES.map((time) => ({ at: parisInstant(day, time), time, day }));
  });
}

function dayWord(day: string, now: Date): string {
  return day === parisTime(now).day ? 'aujourd’hui' : 'demain';
}

function describeAggregate(run: TaskRun | undefined, now: Date): { state: TaskState; next: string } {
  const all = slots(now);
  const upcoming = all.find((slot) => slot.at.getTime() > now.getTime())!;
  const first = AGGREGATE_TIMES[0];
  const nextFirst = all.find((slot) => slot.time === first && slot.at.getTime() > now.getTime())!;
  const at = (slot: { time: string; day: string }) => `${dayWord(slot.day, now)} à ${label(slot.time)}`;

  const success = run?.last_success_at ? new Date(run.last_success_at) : null;
  const attempt = run?.last_attempt_at ? new Date(run.last_attempt_at) : null;

  if (run && run.last_attempt_ok === false) {
    const retry = upcoming.day === parisTime(now).day ? `nouvel essai à ${label(upcoming.time)}` : `prochain essai ${at(upcoming)}`;
    return { state: 'failed', next: retry };
  }
  if (run && run.last_attempt_ok === null && attempt) {
    const elapsed = (now.getTime() - attempt.getTime()) / 1000;
    if (elapsed > RUNNING_MAX_SEC) {
      const retry = upcoming.day === parisTime(now).day ? `nouvel essai à ${label(upcoming.time)}` : `prochain essai ${at(upcoming)}`;
      return { state: 'failed', next: retry };
    }
    return { state: 'running', next: at(nextFirst) };
  }
  if (!success) return { state: 'unknown', next: at(nextFirst) };

  // Réussite postérieure au dernier créneau principal : prochaine exécution = prochain créneau
  // principal ; sinon le rattrapage de 12h00 reste à venir.
  const lastFirst = [...all].reverse().find((slot) => slot.time === first && slot.at.getTime() <= now.getTime())!;
  const next = success.getTime() >= lastFirst.at.getTime() ? nextFirst : upcoming;
  const late = (now.getTime() - success.getTime()) / 1000 > AGGREGATE_LATE_SEC;
  return { state: late ? 'late' : 'ok', next: at(next) };
}

function describeContinuous(
  run: TaskRun | undefined,
  now: Date,
  lateSec: number,
  intervalSec: number,
): { state: TaskState; next: string } {
  const unit = intervalSec % 60 === 0 ? `${intervalSec / 60} min` : `${intervalSec} s`;
  const next = `en continu, toutes les ${unit}`;
  if (!run?.last_success_at) return { state: 'unknown', next };
  const age = (now.getTime() - new Date(run.last_success_at).getTime()) / 1000;
  if (age > STOPPED_SEC) return { state: 'stopped', next };
  return { state: age > lateSec ? 'late' : 'ok', next };
}

export function describeTask(task: TaskId, run: TaskRun | undefined, now: Date): { state: TaskState; next: string } {
  if (task === 'collect') return describeContinuous(run, now, COLLECT_LATE_SEC, COLLECT_INTERVAL_SEC);
  if (task === 'collect-vehicles') return describeContinuous(run, now, VEHICLES_LATE_SEC, VEHICLES_INTERVAL_SEC);
  return describeAggregate(run, now);
}

export function formatAge(seconds: number): string {
  if (seconds < 60) return `il y a ${Math.floor(seconds)} s`;
  if (seconds < 3600) return `il y a ${Math.floor(seconds / 60)} min`;
  if (seconds < 86_400) {
    const hours = Math.floor(seconds / 3600);
    const minutes = Math.floor((seconds % 3600) / 60);
    return `il y a ${hours} h ${String(minutes).padStart(2, '0')}`;
  }
  const days = Math.floor(seconds / 86_400);
  return `il y a ${days} jour${days > 1 ? 's' : ''}`;
}
