import type { LineFigure } from '@/lib/lineSummary';

/** Chiffres clés en tuiles : présentation d'une ligne, état du réseau. */
export default function LineFigures({ figures }: { figures: LineFigure[] }) {
  return (
    <ul className="line-summary-figures">
      {figures.map(({ value, label, detail, trend, tone }) => (
        <li key={label} className={tone ? `is-${tone}` : undefined}>
          <strong>{value}</strong>
          <span>{label}</span>
          {detail ? <small>{detail}</small> : null}
          {trend ? <small className="line-summary-trend">{trend}</small> : null}
        </li>
      ))}
    </ul>
  );
}
