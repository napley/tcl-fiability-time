import { cachedNetwork } from '@/lib/network';
import type { EarlyLine, NetworkCard, RankedLine } from '@/lib/networkSummary';
import { linePath } from '@/lib/seo';
import LineFigures from './LineFigures';
import MeasuredMark from './MeasuredMark';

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

/** Accueil, tant qu'aucune ligne n'est choisie : ponctualité du réseau. Facultatif, rien en cas d'erreur. */
export default async function NetworkOverview() {
  let card: NetworkCard | null = null;
  try {
    card = await cachedNetwork();
  } catch (error) {
    console.error('Failed to load network overview:', error);
  }
  if (!card) return null;
  return (
    <section className="line-summary network-overview" aria-labelledby="network-title">
      <h2 id="network-title">Le réseau TCL ces 7 derniers jours</h2>
      <p className="line-summary-lead">{card.lead}</p>
      <LineFigures figures={card.figures} />
      <h3>Arrivées à l’heure, jour par jour</h3>
      <ol className="network-days">
        {card.days.map(({ date, label, percent, status }) => (
          <li key={date}>
            <strong>{percent === null ? '—' : `${percent} %`}</strong>
            <span className="network-day-track" aria-hidden="true">
              <span className={`is-${status}`} style={{ height: `${percent ?? 0}%` }} />
            </span>
            <span>{label}</span>
          </li>
        ))}
      </ol>
      {card.best.length > 0 ? (
        <div className="network-rankings">
          <Ranking title="Les plus ponctuelles" lines={card.best} />
          <Ranking title="Les moins ponctuelles" lines={card.worst} showCause />
          {card.early.length > 0 ? <Ranking title="Souvent en avance" lines={card.early} /> : null}
        </div>
      ) : null}
      <p className="line-summary-note">{card.note}</p>
    </section>
  );
}
