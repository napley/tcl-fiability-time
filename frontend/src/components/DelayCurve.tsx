'use client';

import { delayStatus, STATUS_COLORS } from '@/lib/delays';
import type { StopDrift } from '@/lib/tripStops';
import type { TripStop } from '@/types';

const WIDTH = 300;
const HEIGHT = 60;
const PADDING = 6;
/** Échelle verticale d'au moins 2 min : une course à l'heure ne paraît pas en dents de scie. */
const MIN_SPAN_SEC = 120;

interface DelayCurveProps {
  stops: TripStop[];
  drifts: StopDrift[];
  range: { first: number; last: number };
  highlighted: number | null;
  /** Toucher ou survoler un arrêt de la courbe : la liste défile jusqu'à lui. */
  onSelect: (index: number) => void;
}

/**
 * Courbe du retard le long de la ligne (V3), en petit et sans noms d'arrêts : arrêts en
 * abscisse, retard en ordonnée, ligne de référence à 0 ; chaque tronçon prend la couleur de
 * sa dérive (une pente montante : du temps perdu). Cachée aux lecteurs d'écran : la liste des
 * arrêts en est l'alternative textuelle. SVG étiré à la largeur du panneau ; traits et points
 * gardent leur épaisseur (`vector-effect`).
 */
export default function DelayCurve({ stops, drifts, range, highlighted, onSelect }: DelayCurveProps) {
  const known = stops.flatMap((stop, index) => (
    stop.delay_sec === null || index < range.first || index > range.last ? [] : [{ index, delay: stop.delay_sec }]
  ));
  if (stops.length < 2 || known.length === 0) return null;

  const delays = known.map((point) => point.delay);
  let low = Math.min(0, ...delays);
  let high = Math.max(0, ...delays);
  if (high - low < MIN_SPAN_SEC) {
    const middle = (high + low) / 2;
    low = Math.min(low, middle - MIN_SPAN_SEC / 2);
    high = Math.max(high, middle + MIN_SPAN_SEC / 2);
  }
  const step = (WIDTH - 2 * PADDING) / (stops.length - 1);
  const x = (index: number) => PADDING + index * step;
  const y = (delay: number) => PADDING + ((high - delay) / (high - low)) * (HEIGHT - 2 * PADDING);

  return (
    <svg
      className="delay-curve"
      viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
      preserveAspectRatio="none"
      aria-hidden="true"
      focusable="false"
    >
      {range.first > 0 ? (
        <rect className="delay-curve-unserved" x={0} y={0} width={x(range.first) - step / 2} height={HEIGHT} />
      ) : null}
      {range.last < stops.length - 1 ? (
        <rect
          className="delay-curve-unserved"
          x={x(range.last) + step / 2}
          y={0}
          width={WIDTH - x(range.last) - step / 2}
          height={HEIGHT}
        />
      ) : null}
      <line className="delay-curve-zero" x1={0} x2={WIDTH} y1={y(0)} y2={y(0)} vectorEffect="non-scaling-stroke" />
      {highlighted !== null ? (
        <line
          className="delay-curve-cursor"
          x1={x(highlighted)}
          x2={x(highlighted)}
          y1={0}
          y2={HEIGHT}
          vectorEffect="non-scaling-stroke"
        />
      ) : null}
      {known.slice(1).map((point, order) => {
        const previous = known[order];
        return (
          <line
            key={`segment-${point.index}`}
            className={`delay-curve-segment ${drifts[point.index]?.className ?? 'is-unknown'}`}
            x1={x(previous.index)}
            y1={y(previous.delay)}
            x2={x(point.index)}
            y2={y(point.delay)}
            vectorEffect="non-scaling-stroke"
          />
        );
      })}
      {known.map((point) => (
        // Segment de longueur nulle à bouts ronds : un point rond même quand le SVG est étiré.
        <path
          key={`point-${point.index}`}
          className="delay-curve-point"
          d={`M ${x(point.index)} ${y(point.delay)} h 0`}
          stroke={STATUS_COLORS[delayStatus(point.delay)]}
          vectorEffect="non-scaling-stroke"
        />
      ))}
      {stops.map((stop, index) => (
        <rect
          key={`target-${stop.position}`}
          className="delay-curve-target"
          x={x(index) - step / 2}
          y={0}
          width={step}
          height={HEIGHT}
          onPointerEnter={(event) => {
            if (event.pointerType === 'mouse') onSelect(index);
          }}
          onClick={() => onSelect(index)}
        />
      ))}
    </svg>
  );
}
