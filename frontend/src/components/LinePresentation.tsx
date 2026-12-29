import type { LineCard } from '@/lib/lineSummary';
import LineFigures from './LineFigures';

/** Présentation de la ligne, en tête de tout ce qui la concerne : une phrase, puis ses chiffres clés. */
export default function LinePresentation({ card }: { card: LineCard }) {
  return (
    <section className="line-summary" aria-labelledby="line-summary-title">
      <h2 id="line-summary-title">Ligne {card.lineId}</h2>
      <p className="line-summary-lead">{card.lead}</p>
      {card.caution ? <p className="line-summary-caution">{card.caution}</p> : null}
      <LineFigures figures={card.figures} />
      <p className="line-summary-note">{card.note}</p>
    </section>
  );
}
