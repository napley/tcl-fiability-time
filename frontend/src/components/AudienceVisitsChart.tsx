/**
 * Visites par jour de la page `/audience` : une barre par jour (une seule série, sans
 * légende), axe des valeurs arrondi, info-bulle native au survol de toute la colonne et
 * tableau des valeurs replié dessous. Rendu serveur, sans script.
 */

const WIDTH = 720;
const HEIGHT = 200;
const PLOT = { top: 12, right: 8, bottom: 28, left: 40 };
const NUMBER = new Intl.NumberFormat('fr-FR');
const WEEKDAY = new Intl.DateTimeFormat('fr-FR', { weekday: 'short', timeZone: 'UTC' });

/** Plus petit 1, 2 ou 5 × 10ⁿ supérieur ou égal à la valeur (au moins 2). */
function niceMax(value: number): number {
  if (value <= 2) return 2;
  const power = 10 ** Math.floor(Math.log10(value));
  return [1, 2, 5, 10].map((step) => step * power).find((candidate) => candidate >= value)!;
}

function shortDate(day: string): string {
  return `${day.slice(8, 10)}/${day.slice(5, 7)}`;
}

function label(day: string, count: number): string {
  const weekday = WEEKDAY.format(new Date(`${day}T00:00:00.000Z`));
  return `${weekday} ${shortDate(day)} : ${NUMBER.format(count)} visite${count > 1 ? 's' : ''}`;
}

/** Barre arrondie (4 px) en haut seulement, posée sur la ligne de base. */
function barPath(x: number, width: number, top: number, base: number): string {
  const radius = Math.min(4, width / 2, base - top);
  return `M${x},${base}V${top + radius}Q${x},${top} ${x + radius},${top}`
    + `H${x + width - radius}Q${x + width},${top} ${x + width},${top + radius}V${base}Z`;
}

export default function AudienceVisitsChart({ visits }: { visits: { day: string; count: number }[] }) {
  const max = niceMax(Math.max(0, ...visits.map((visit) => visit.count)));
  const plotWidth = WIDTH - PLOT.left - PLOT.right;
  const plotHeight = HEIGHT - PLOT.top - PLOT.bottom;
  const base = PLOT.top + plotHeight;
  const slot = plotWidth / Math.max(visits.length, 1);
  const y = (value: number) => base - (value / max) * plotHeight;
  const total = visits.reduce((sum, visit) => sum + visit.count, 0);

  return (
    <figure className="audience-chart">
      <svg
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        role="img"
        aria-label={`Visites par jour : ${NUMBER.format(total)} au total sur ${visits.length} jours ; valeurs dans le tableau ci-dessous.`}
      >
        {[0, max / 2, max].map((tick) => (
          <g key={tick} className="audience-chart-grid">
            <line x1={PLOT.left} x2={WIDTH - PLOT.right} y1={y(tick)} y2={y(tick)} />
            <text x={PLOT.left - 6} y={y(tick)} dy="0.32em" textAnchor="end">{NUMBER.format(tick)}</text>
          </g>
        ))}
        {visits.map((visit, index) => {
          const x = PLOT.left + index * slot;
          // Une étiquette par semaine, alignée sur aujourd'hui.
          const labelled = (visits.length - 1 - index) % 7 === 0;
          return (
            <g key={visit.day} className="audience-chart-day">
              <title>{label(visit.day, visit.count)}</title>
              {/* Zone de survol : toute la colonne, plus grande que la barre. */}
              <rect x={x} y={PLOT.top} width={slot} height={plotHeight} className="audience-chart-hit" />
              {visit.count > 0 ? (
                <path d={barPath(x + 1, slot - 2, y(visit.count), base)} className="audience-chart-bar" />
              ) : null}
              {labelled ? (
                <text x={x + slot / 2} y={HEIGHT - 8} textAnchor="middle" className="audience-chart-axis">
                  {shortDate(visit.day)}
                </text>
              ) : null}
            </g>
          );
        })}
        <line x1={PLOT.left} x2={WIDTH - PLOT.right} y1={base} y2={base} className="audience-chart-baseline" />
      </svg>
      <details className="audience-chart-table">
        <summary>Valeurs par jour</summary>
        <table className="audience-table">
          <thead><tr><th scope="col">Jour</th><th scope="col">Visites</th></tr></thead>
          <tbody>
            {[...visits].reverse().map((visit) => (
              <tr key={visit.day}>
                <th scope="row">{shortDate(visit.day)}</th>
                <td>{NUMBER.format(visit.count)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </figure>
  );
}
