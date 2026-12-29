/** Réglages communs aux cartes du site (`TripMap`, `SlowSegmentsMap`) ; navigateur seulement. */
import { Marker, type ExpressionSpecification, type FilterSpecification, type Map as MapLibreMap } from 'maplibre-gl';
import { bestLabelBox, densify, dotBox, isLoop, type ScreenBox } from '@/lib/slowSegmentsMap';
import type { LineMapEnd } from '@/types';

// Fond de carte (doc/archives/plan-v4.md, § 4) : plan OpenFreeMap, gratuit et sans clé. Attributions
// (OpenFreeMap, OpenMapTiles, OpenStreetMap, tracés SYTRAL) en légende sous la carte plutôt
// que sur elle (`MapCredits`) : toujours visibles, sans recouvrir le plan d'un petit panneau.
export const MAP_STYLE_URL = 'https://tiles.openfreemap.org/styles/liberty';
// Traits et pastilles grossissent entre ces deux zooms : sur une longue ligne vue en entier
// (environ 50 m par pixel à 10), des pastilles de taille fixe se toucheraient et cacheraient
// la dérive des tronçons.
const OVERVIEW_ZOOM = 10;
const FULL_SIZE_ZOOM = 12.5;
export const FIT_OPTIONS = { padding: 32, maxZoom: 16 };

export type SizeValue = number | ExpressionSpecification;

/** Taille selon le zoom : `far` sur la course entière d'une longue ligne, `near` de près. */
export function sizeByZoom(far: SizeValue, near: SizeValue): ExpressionSpecification {
  return ['interpolate', ['linear'], ['zoom'], OVERVIEW_ZOOM, far, FULL_SIZE_ZOOM, near] as ExpressionSpecification;
}

export const NO_WEBGL = 'Carte indisponible sur ce navigateur (WebGL désactivé ou non pris en charge).';

export function webglAvailable(): boolean {
  try {
    const canvas = document.createElement('canvas');
    return Boolean(canvas.getContext('webgl2') ?? canvas.getContext('webgl'));
  } catch {
    return false;
  }
}

export const FRENCH_LOCALE = {
  'CooperativeGesturesHandler.WindowsHelpText': 'Ctrl + molette pour zoomer',
  'CooperativeGesturesHandler.MacHelpText': '⌘ + molette pour zoomer',
  'CooperativeGesturesHandler.MobileHelpText': 'Deux doigts pour déplacer la carte',
  'FullscreenControl.Enter': 'Agrandir la carte',
  'FullscreenControl.Exit': 'Réduire la carte',
  'Map.Title': 'Carte de la course',
  'NavigationControl.ZoomIn': 'Zoomer',
  'NavigationControl.ZoomOut': 'Dézoomer',
  'NavigationControl.ResetBearing': 'Remettre le nord en haut',
};

const ARROW_PX = 32;

/** Flèche de sens de circulation, pointe à droite (sens de la ligne) : noire, bordée de blanc. */
function directionArrow(): ImageData {
  const canvas = document.createElement('canvas');
  canvas.width = ARROW_PX;
  canvas.height = ARROW_PX;
  const context = canvas.getContext('2d') as CanvasRenderingContext2D;
  context.beginPath();
  context.moveTo(7, 5);
  context.lineTo(28, 16);
  context.lineTo(7, 27);
  context.lineTo(12, 16);
  context.closePath();
  context.lineJoin = 'round';
  context.lineWidth = 5;
  context.strokeStyle = '#ffffff';
  context.stroke();
  context.fillStyle = '#0f172a';
  context.fill();
  return context.getImageData(0, 0, ARROW_PX, ARROW_PX);
}

/**
 * Une flèche au milieu de chaque trait de `source`, dans le sens de circulation ; dézoomée, la
 * carte n'en garde que ce qui tient sans se chevaucher. Une source par appel.
 */
export function addDirectionArrows(
  map: MapLibreMap,
  source: string,
  { filter, beforeId }: { filter?: FilterSpecification; beforeId?: string } = {},
) {
  if (!map.hasImage('direction-arrow')) map.addImage('direction-arrow', directionArrow(), { pixelRatio: 2 });
  map.addLayer({
    id: `${source}-arrows`,
    type: 'symbol',
    source,
    ...(filter ? { filter } : {}),
    layout: {
      'symbol-placement': 'line-center',
      'icon-image': 'direction-arrow',
      'icon-rotation-alignment': 'map',
      'icon-padding': 12,
    },
  }, beforeId);
}

/** Boutons posés sur la carte : cadrage à gauche, zoom et plein écran à droite. */
function buttonBoxes(width: number): ScreenBox[] {
  return [{ left: 0, top: 0, right: 115, bottom: 48 }, { left: width - 52, top: 0, right: width, bottom: 125 }];
}

interface EndLabels {
  start: LineMapEnd | null;
  /** Départs des autres branches. */
  otherStarts?: LineMapEnd[];
  end: LineMapEnd | null;
  /** Traits du tracé, que les étiquettes évitent de couvrir. */
  route: [number, number][][];
  /** Points de la carte à laisser visibles autant que possible (arrêts en avance). */
  points?: [number, number][];
  /** Point posé sur chaque bout ; inutile si la carte y a déjà une pastille d'arrêt. */
  dots: boolean;
}

/** Cacher un point de la carte coûte autant que couvrir ce nombre de points du tracé. */
const POINT_WEIGHT = 20;

/**
 * Étiquettes « Départ » (claire) et « Arrivée » (foncée), chacune du côté le plus dégagé, avec un
 * point sur l'endroit exact : l'étiquette seule, au-dessus du trait, laisserait croire que la ligne
 * part de son autre bout. Ligne en boucle : une seule étiquette « Départ et arrivée ». Rend la
 * fonction qui les replace pour le cadrage du moment (carte redimensionnée ou recadrée).
 */
export function addEndLabels(
  map: MapLibreMap,
  { start, otherStarts = [], end, route, points = [], dots }: EndLabels,
): () => void {
  const loop = isLoop(start, end);
  const places = ([
    ...(loop ? [] : [['Départ', start] as const]),
    ...otherStarts.map((place) => ['Départ', place] as const),
    [loop ? 'Départ et arrivée' : 'Arrivée', end] as const,
  ]).flatMap(([kind, place]) => (place ? [{ kind, place }] : []));
  const labels = places.map(({ kind, place: { name, coordinates } }) => {
    const arrival = kind === 'Départ' ? '' : ' is-arrival';
    if (dots) {
      const dot = document.createElement('div');
      dot.className = `map-end-dot${arrival}`;
      new Marker({ element: dot }).setLngLat(coordinates).addTo(map);
    }
    const element = document.createElement('div');
    element.className = `map-end-label${arrival}`;
    // Le nom passe sous « Départ » ou « Arrivée » : étiquette étroite, qui tient sur un téléphone.
    const title = document.createElement('small');
    title.textContent = kind;
    element.append(title, name);
    const marker = new Marker({ element, anchor: 'top-left' }).setLngLat(coordinates).addTo(map);
    return { marker, element, coordinates };
  });
  const place = () => {
    const { clientWidth: width, clientHeight: height } = map.getContainer();
    const onScreen = [
      ...route.flatMap((line) => densify(line.map((point) => map.project(point)))),
      ...points.flatMap((point) => Array<{ x: number; y: number }>(POINT_WEIGHT).fill(map.project(point))),
    ];
    const reserved = [...buttonBoxes(width), ...labels.map(({ coordinates }) => dotBox(map.project(coordinates)))];
    for (const { marker, element, coordinates } of labels) {
      const point = map.project(coordinates);
      const size = { width: element.offsetWidth, height: element.offsetHeight };
      const box = bestLabelBox(point, size, { width, height }, onScreen, reserved);
      reserved.push(box);
      marker.setOffset([box.left - point.x, box.top - point.y]);
    }
  };
  place();
  return place;
}
