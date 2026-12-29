import type { LineCard } from '@/lib/lineSummary';

/** Présentation de la ligne, en tête de tout ce qui la concerne : une phrase, puis ses chiffres clés. */
export default function LinePresentation({ card }: { card: LineCard }) {
  return (
    <section className="line-summary" aria-labelledby="line-summary-title">
      <h2 id="line-summary-title">Ligne {card.lineId}</h2>
      <p className="line-summary-lead">{card.lead}</p>
      <ul className="line-summary-figures">
        {card.figures.map(({ value, label, detail, tone }) => (
          <li key={label} className={tone ? `is-${tone}` : undefined}>
            <strong>{value}</strong>
            <span>{label}</span>
            {detail ? <small>{detail}</small> : null}
          </li>
        ))}
      </ul>
      <p className="line-summary-note">{card.note}</p>
    </section>
  );
}
