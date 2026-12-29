import type { LineFigure } from '@/lib/lineSummary';

/** Chiffres clés en tuiles : présentation d'une ligne, état du réseau. */
export default function LineFigures({ figures }: { figures: LineFigure[] }) {
  return (
    <ul className="line-summary-figures">
      {figures.map(({ value, label, detail, tone }) => (
        <li key={label} className={tone ? `is-${tone}` : undefined}>
          <strong>{value}</strong>
          <span>{label}</span>
          {detail ? <small>{detail}</small> : null}
        </li>
      ))}
    </ul>
  );
}
