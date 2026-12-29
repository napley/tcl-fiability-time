'use client';

import { useEffect, useRef, useState } from 'react';
import type { NetworkKind } from '@/lib/networkSummary';
import {
  formatPoints, lineWeeksPath, parseWeekPair, signedPoints, type LineChange, type WeekPair, type WeeksResponse,
} from '@/lib/weekComparison';

const pointsClass = (points: number | null) => (points === null || points === 0 ? '' : points > 0 ? 'is-vert' : 'is-rouge');
const percentText = (percent: number | null) => (percent === null ? '—' : `${percent} %`);

/** Semaines choisies gardées dans l'adresse de la ligne : lien partageable, conservées au rechargement. */
function updateWeeksInUrl({ week, other }: WeekPair) {
  const url = new URL(window.location.href);
  url.searchParams.set('week', week);
  url.searchParams.set('other', other);
  window.history.replaceState(window.history.state, '', url);
}

function Changes({ title, lines, weeks }: { title: string; lines: LineChange[]; weeks: WeekPair }) {
  return (
    <div className="network-ranking">
      <h3>{title}</h3>
      <ol>
        {lines.map(({ lineId, name, before, after, points }) => (
          <li key={lineId}>
            <a href={lineWeeksPath(lineId, weeks)}>
              <span className="network-ranking-name">{name}</span>
              <small>{before} % → {after} %</small>
              <strong className={pointsClass(points)}>{signedPoints(points)}</strong>
            </a>
          </li>
        ))}
      </ol>
    </div>
  );
}

interface WeekComparisonProps {
  /** Ligne comparée ; absente : tout le réseau. */
  lineId?: string;
  /** Famille de lignes choisie à l'accueil. */
  kind?: NetworkKind;
}

/**
 * Deux semaines au choix, repliées : rien n'est demandé au serveur avant l'ouverture. Sur la page d'une
 * ligne (montée dans le navigateur seulement), ouvertes d'emblée si l'adresse donne les semaines.
 */
export default function WeekComparison({ lineId, kind = 'all' }: WeekComparisonProps) {
  const [linked] = useState(() => (lineId ? parseWeekPair(window.location.search) : null));
  const [open, setOpen] = useState(linked !== null);
  const [choice, setChoice] = useState<Partial<WeekPair>>(linked ?? {});
  const [data, setData] = useState<WeeksResponse | null>(null);
  const [error, setError] = useState('');
  const blockRef = useRef<HTMLDetailsElement>(null);
  const scrolled = useRef(linked === null);

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    const params = new URLSearchParams({ ...(lineId ? { line: lineId } : {}), ...choice });
    fetch(`/api/weeks?${params}`, { signal: controller.signal })
      .then(async (response) => {
        const body = await response.json() as WeeksResponse & { error?: string };
        // Semaines d'un lien qui ne sont pas (ou plus) calculées : celles par défaut.
        if (response.status === 400 && linked !== null && choice === linked) {
          setChoice({});
          return;
        }
        if (!response.ok) throw new Error(body.error);
        setData(body);
        setError('');
      })
      .catch(() => {
        if (!controller.signal.aborted) setError('Impossible de comparer ces semaines.');
      });
    return () => controller.abort();
  }, [open, lineId, choice, linked]);

  // Arrivée par un lien : l'encart, sous le résumé et les ralentissements, est amené à l'écran une fois rempli.
  useEffect(() => {
    if (scrolled.current || !data) return;
    scrolled.current = true;
    blockRef.current?.scrollIntoView({ block: 'start' });
  }, [data]);

  const choose = (weeks: WeekPair) => {
    setChoice(weeks);
    if (lineId) updateWeeksInUrl(weeks);
  };

  const week = choice.week ?? data?.week ?? '';
  const other = choice.other ?? data?.other ?? '';
  const pending = data !== null && !error && (week !== data.week || other !== data.other);
  const comparison = data?.comparisons[kind];
  // Semaines des chiffres affichés, pas celles d'un choix en cours de chargement.
  const shown = { week: data?.week ?? '', other: data?.other ?? '' };
  const select = (label: string, value: string, taken: string, onChange: (monday: string) => void) => (
    <label className="field">
      {label}
      <select value={value} onChange={(event) => onChange(event.target.value)}>
        {data?.weeks.map((item) => (
          <option key={item.monday} value={item.monday} disabled={item.monday === taken}>{item.label}</option>
        ))}
      </select>
    </label>
  );

  return (
    <details
      ref={blockRef}
      className="week-comparison panel-disclosure"
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>Comparer deux semaines</summary>
      {error ? <p className="status-message status-error" role="alert">{error}</p> : null}
      {!data && !error ? <p className="status-message" role="status">Chargement des semaines…</p> : null}
      {data && data.week === null ? (
        <p className="status-message">Il faut au moins deux semaines entièrement calculées.</p>
      ) : null}
      {data && data.week !== null ? (
        <div className="week-comparison-choice">
          {select('Semaine', week, other, (monday) => choose({ week: monday, other }))}
          {select('Comparée à la semaine', other, week, (monday) => choose({ week, other: monday }))}
        </div>
      ) : null}
      {comparison ? (
        <div className={pending ? 'is-pending' : undefined} aria-busy={pending}>
          <p className="week-comparison-lead">
            {percentText(comparison.week.percent)} des arrivées à l’heure, contre {percentText(comparison.other.percent)}
            {comparison.points === null ? null : (
              <> : <strong className={pointsClass(comparison.points)}>{formatPoints(comparison.points)}</strong></>
            )}
          </p>
          {comparison.warnings.length > 0 ? (
            <div className="week-comparison-warnings">
              <strong>À savoir avant de comparer</strong>
              <ul>{comparison.warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul>
            </div>
          ) : null}
          <table className="week-comparison-days">
            <caption className="visually-hidden">Arrivées à l’heure, jour par jour</caption>
            <thead>
              <tr>
                <th scope="col">Jour</th>
                <th scope="col">Semaine</th>
                <th scope="col">Comparée à</th>
                <th scope="col">Écart</th>
              </tr>
            </thead>
            <tbody>
              {comparison.days.map((day) => (
                <tr key={day.label}>
                  <th scope="row">{day.label}</th>
                  <td>{percentText(day.week)}</td>
                  <td>{percentText(day.other)}</td>
                  <td className={pointsClass(day.points)}>{day.points === null ? '—' : signedPoints(day.points)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {!lineId && comparison.better.length + comparison.worse.length > 0 ? (
            <div className="network-rankings">
              {comparison.better.length > 0 ? <Changes title="En progrès" lines={comparison.better} weeks={shown} /> : null}
              {comparison.worse.length > 0 ? <Changes title="En recul" lines={comparison.worse} weeks={shown} /> : null}
            </div>
          ) : null}
        </div>
      ) : null}
    </details>
  );
}
