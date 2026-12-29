'use client';

import { useState } from 'react';
import type { EarlyLine, NetworkKind, NetworkView, RankedLine } from '@/lib/networkSummary';
import { linePath } from '@/lib/seo';
import LineFigures from './LineFigures';
import MeasuredMark from './MeasuredMark';
import WeekComparison from './WeekComparison';

function Ranking({ title, lines, showCause = false }: { title: string; lines: (RankedLine | EarlyLine)[]; showCause?: boolean }) {
  return (
    <div className={`network-ranking${showCause ? ' has-cause' : ''}`}>
      <h3>{title}</h3>
      <ol>
        {lines.map((line) => {
          const { lineId, name, percent, status } = line;
          return (
          <li key={lineId}>
            {/* Lien ordinaire : la page de la ligne est rendue par le serveur. */}
            <a href={linePath(lineId)}>
              <span className="network-ranking-name">{name}</span>
              {'gpsPercent' in line ? (
                <small>
                  {showCause && line.cause ? `${line.cause} · ` : null}<MeasuredMark /> {line.gpsPercent} % via GPS
                </small>
              ) : null}
              <strong className={`is-${status}`}>{percent} %</strong>
              {'gpsPercent' in line ? null : <small>des passages aux arrêts</small>}
            </a>
          </li>
          );
        })}
      </ol>
    </div>
  );
}

/** Bloc du réseau : filtre par famille de lignes, déjà calculées par le serveur, et contenu de celle choisie. */
export default function NetworkCards({ views }: { views: NetworkView[] }) {
  const [kind, setKind] = useState<NetworkKind>('all');
  const { card } = views.find((view) => view.kind === kind) ?? views[0];
  const compared = card.days.some(({ previousPercent }) => previousPercent !== null);
  return (
    <>
      {views.length > 1 ? (
        <div className="trip-view-tabs network-kinds" role="group" aria-label="Lignes prises en compte">
          {views.map((view) => (
            <button
              key={view.kind}
              type="button"
              className={`trip-view-tab${view.kind === kind ? ' is-active' : ''}`}
              aria-pressed={view.kind === kind}
              onClick={() => setKind(view.kind)}
            >
              {view.label}
            </button>
          ))}
        </div>
      ) : null}
      <p className="line-summary-lead">{card.lead}</p>
      <LineFigures figures={card.figures} />
      {card.caution ? <p className="line-summary-note">{card.caution}</p> : null}
      <h3>Arrivées à l’heure, jour par jour</h3>
      <ol className="network-days">
        {card.days.map(({ date, label, percent, status, previousPercent }) => (
          <li key={date}>
            <strong>{percent === null ? '—' : `${percent} %`}</strong>
            <span className="network-day-track" aria-hidden="true">
              <span className={`is-${status}`} style={{ height: `${percent ?? 0}%` }} />
              {previousPercent === null ? null : <i style={{ bottom: `${previousPercent}%` }} />}
            </span>
            <span>{label}</span>
            {previousPercent === null ? null : (
              <span className="visually-hidden">, {previousPercent} % le même jour de la semaine précédente</span>
            )}
          </li>
        ))}
      </ol>
      {compared ? (
        <p className="network-days-legend" aria-hidden="true"><i /> même jour de la semaine précédente</p>
      ) : null}
      {card.best.length + card.all.length + card.early.length > 0 ? (
        <div className="network-rankings">
          {card.all.length > 0 ? <Ranking title="De la plus à la moins ponctuelle" lines={card.all} /> : null}
          {card.best.length > 0 ? <Ranking title="Les plus ponctuelles" lines={card.best} /> : null}
          {card.worst.length > 0 ? <Ranking title="Les moins ponctuelles" lines={card.worst} showCause /> : null}
          {card.early.length > 0 ? <Ranking title="Souvent en avance" lines={card.early} /> : null}
        </div>
      ) : null}
      <p className="line-summary-note">{card.note}</p>
      <WeekComparison kind={kind} />
    </>
  );
}
