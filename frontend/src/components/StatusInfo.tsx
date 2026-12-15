'use client';

import { useEffect, useState } from 'react';
import { describeTask, formatAge, type TaskId, type TaskRun, type TaskState } from '@/lib/taskStatus';
import type { StatusResponse } from '@/types';

const REFRESH_MS = 60_000;

const TASKS: { id: TaskId; title: string }[] = [
  { id: 'collect', title: 'Horaires temps réel aux arrêts' },
  { id: 'collect-vehicles', title: 'Positions GPS' },
  { id: 'aggregate', title: 'Calcul de la veille' },
];

const STATE_LABELS: Record<TaskState, string> = {
  ok: 'à jour',
  late: 'en retard',
  stopped: 'interrompue',
  running: 'en cours',
  failed: 'en échec',
  unknown: 'inconnu',
};

const parisFormat = new Intl.DateTimeFormat('fr-FR', {
  timeZone: 'Europe/Paris',
  day: '2-digit',
  month: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
});

/** « 15/12 à 16h02 », en heure de Paris. */
function parisStamp(date: Date): string {
  const parts: Record<string, string> = {};
  for (const part of parisFormat.formatToParts(date)) parts[part.type] = part.value;
  return `${parts.day}/${parts.month} à ${parts.hour}h${parts.minute}`;
}

function lastSuccess(run: TaskRun | undefined, now: Date): string {
  if (!run?.last_success_at) {
    return 'aucune pour l’instant';
  }
  const at = new Date(run.last_success_at);
  const seconds = Math.max(0, (now.getTime() - at.getTime()) / 1000);
  return `${formatAge(seconds)} (${parisStamp(at)})`;
}

/** Encart replié « Statut : collecte et calcul » : dernière réussite et prochaine exécution de chaque tâche. */
export default function StatusInfo() {
  const [open, setOpen] = useState(false);
  const [tasks, setTasks] = useState<TaskRun[] | null>(null);
  const [state, setState] = useState<'loading' | 'idle' | 'error'>('loading');
  const [now, setNow] = useState(() => new Date());

  useEffect(() => {
    if (!open) {
      return undefined;
    }
    let active = true;
    const load = () => {
      fetch('/api/status')
        .then((response) => {
          if (!response.ok) {
            throw new Error(`HTTP ${response.status}`);
          }
          return response.json() as Promise<StatusResponse>;
        })
        .then((body) => {
          if (!active) return;
          setTasks(body.tasks);
          setState(body.tasks ? 'idle' : 'error');
          setNow(new Date());
        })
        .catch(() => {
          if (!active) return;
          setTasks(null);
          setState('error');
        });
    };
    load();
    const timer = window.setInterval(load, REFRESH_MS);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [open]);

  return (
    <details
      className="page-help project-info status-info"
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>Statut : collecte et calcul</summary>
      {state === 'loading' && !tasks ? <p className="project-info-note">Chargement…</p> : null}
      {state === 'error' ? <p className="project-info-note">Statut indisponible pour le moment.</p> : null}
      {tasks ? (
        <div className="project-info-body">
          {TASKS.map(({ id, title }) => {
            const run = tasks.find((candidate) => candidate.task === id);
            const { state: taskState, next } = describeTask(id, run, now);
            return (
              <section key={id} className="project-info-row">
                <h3>{title}</h3>
                <div>
                  <p className="project-info-line">
                    <span className={`status-pill is-${taskState}`}>{STATE_LABELS[taskState]}</span>
                  </p>
                  <p className="project-info-meta">dernière réussite : {lastSuccess(run, now)}</p>
                  <p className="project-info-meta">prochaine : {next}</p>
                </div>
              </section>
            );
          })}
        </div>
      ) : null}
    </details>
  );
}
