'use client';

import { useRef, type PointerEvent } from 'react';
import { delayStatus, STATUS_COLORS } from '@/lib/delays';
import { formatCompactDelta } from '@/lib/journeys';
import type { StopDrift } from '@/lib/tripStops';
import type { TripStop } from '@/types';

const WIDTH = 300;
const HEIGHT = 90;
const PADDING = 6;
/**
 * Échelle verticale d'au moins −3 à +3 min, zéro compris : une course calme paraît plate au
 * lieu de remplir la hauteur avec ses variations d'une minute.
 */
const MIN_EXTENT_SEC = 180;

interface DelayCurveProps {
  stops: TripStop[];
  drifts: StopDrift[];
  range: { first: number; last: number };
  highlighted: number | null;
  /** Arrêt figé par un clic : curseur plus épais. */
  pinned: boolean;
  /** Survol d'un arrêt à la souris (ignoré par la vue si un arrêt est figé). */
  onHover: (index: number) => void;
  /** Clic sur un arrêt à la souris : fige l'arrêt, ou le libère s'il l'était déjà. */
  onPick: (index: number) => void;
  /** Toucher ou glisser du doigt : arrêt sous le doigt, liste défilée sans animation. */
  onDrag: (index: number) => void;
}

/**
 * Courbe du retard le long de la ligne (V3), sans noms d'arrêts : arrêts en abscisse, retard
 * en ordonnée (au moins −3 à +3 min), ligne de référence à 0 ; chaque tronçon prend la couleur
 * de sa dérive (une pente montante : du temps perdu). Cachée aux lecteurs d'écran : la liste
 * des arrêts en est l'alternative textuelle. SVG étiré à la largeur du panneau ; traits et
 * points gardent leur épaisseur (`vector-effect`). Graduations en minutes (haut et bas de
 * l'échelle, zéro) dans la marge de gauche, en HTML pour ne pas être déformées par l'étirement.
 */
export default function DelayCurve({ stops, drifts, range, highlighted, pinned, onHover, onPick, onDrag }: DelayCurveProps) {
  // Glisser du doigt (ou du stylet) sur la courbe : arrêt sous le doigt, -1 hors glisser.
  const dragIndexRef = useRef(-1);
  const pointerTypeRef = useRef('mouse');
  const known = stops.flatMap((stop, index) => (
    stop.delay_sec === null || index < range.first || index > range.last ? [] : [{ index, delay: stop.delay_sec }]
  ));
  if (stops.length < 2 || known.length === 0) return null;

  const delays = known.map((point) => point.delay);
  const low = Math.min(-MIN_EXTENT_SEC, ...delays);
  const high = Math.max(MIN_EXTENT_SEC, ...delays);
  const step = (WIDTH - 2 * PADDING) / (stops.length - 1);
  const x = (index: number) => PADDING + index * step;
  const y = (delay: number) => PADDING + ((high - delay) / (high - low)) * (HEIGHT - 2 * PADDING);
  // Graduations en minutes entières : le haut et le bas de l'échelle, et zéro.
  const marks = [Math.floor(high / 60), 0, Math.ceil(low / 60)].map((minutes) => ({
    minutes,
    top: y(minutes * 60),
  }));

  /** Arrêt le plus proche de l'abscisse du pointeur (SVG étiré : rapport à sa largeur affichée). */
  const indexAt = (event: PointerEvent<SVGSVGElement>): number => {
    const box = event.currentTarget.getBoundingClientRect();
    const viewX = ((event.clientX - box.left) / box.width) * WIDTH;
    return Math.min(stops.length - 1, Math.max(0, Math.round((viewX - PADDING) / step)));
  };
  const dragTo = (event: PointerEvent<SVGSVGElement>) => {
    const index = indexAt(event);
    if (index === dragIndexRef.current) return;
    dragIndexRef.current = index;
    onDrag(index);
  };
  const endDrag = () => {
    dragIndexRef.current = -1;
  };

  return (
    <div className="delay-curve-frame">
      <div className="delay-curve-scale" aria-hidden="true">
        {/* Copie invisible des repères (placés en absolu) : donne sa largeur à la marge. */}
        <span className="delay-curve-sizer">
          {marks.map((mark) => (
            <span key={mark.minutes}>{formatCompactDelta(mark.minutes * 60)}</span>
          ))}
        </span>
        {marks.map((mark) => (
          <span
            key={mark.minutes}
            className="delay-curve-mark"
            style={{ top: `${(mark.top / HEIGHT) * 100}%` }}
          >
            {formatCompactDelta(mark.minutes * 60)}
          </span>
        ))}
      </div>
      <svg
        className="delay-curve"
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        preserveAspectRatio="none"
        aria-hidden="true"
        focusable="false"
        onPointerDown={(event) => {
          pointerTypeRef.current = event.pointerType;
          if (event.pointerType === 'mouse') return;
          event.currentTarget.setPointerCapture(event.pointerId);
          dragTo(event);
        }}
        onPointerMove={(event) => {
          if (dragIndexRef.current >= 0) dragTo(event);
        }}
        onPointerUp={endDrag}
        onPointerCancel={endDrag}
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
        {marks.filter((mark) => mark.minutes !== 0).map((mark) => (
          <line
            key={`mark-${mark.minutes}`}
            className="delay-curve-extreme"
            x1={0}
            x2={WIDTH}
            y1={mark.top}
            y2={mark.top}
            vectorEffect="non-scaling-stroke"
          />
        ))}
        {highlighted !== null ? (
          <line
            className={`delay-curve-cursor${pinned ? ' is-pinned' : ''}`}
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
              if (event.pointerType === 'mouse') onHover(index);
            }}
            onClick={() => {
              // Toucher ou stylet : arrêt déjà sélectionné au début du geste.
              if (pointerTypeRef.current === 'mouse') onPick(index);
            }}
          />
        ))}
      </svg>
    </div>
  );
}
