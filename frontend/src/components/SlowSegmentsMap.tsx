'use client';

import 'maplibre-gl/dist/maplibre-gl.css';
import { FullscreenControl, getVersion, Map as MapLibreMap, Marker, NavigationControl, setWorkerUrl } from 'maplibre-gl';
import { useEffect, useMemo, useRef, useState } from 'react';
import MapCredits from './MapCredits';
import { directionArrow, FIT_OPTIONS, FRENCH_LOCALE, MAP_STYLE_URL, NO_WEBGL, sizeByZoom, webglAvailable } from '@/lib/mapBase';
import { formatLostTime, worstMean } from '@/lib/slowSegments';
import { bestLabelCorner, labelBox, sectionBounds, sectionKey, slowMapData, type ScreenBox } from '@/lib/slowSegmentsMap';
import type { LineMapDirection, LineMapEnd, LineMapResponse, LineMapSection, SlowSegmentGroup } from '@/types';

setWorkerUrl(`/api/map-worker?v=${getVersion()}`);

const PICK_RADIUS_PX = 12;
// Place des étiquettes de départ et d'arrivée, et des boutons de zoom à droite.
const LINE_PADDING = { top: 56, bottom: 44, left: 28, right: 62 };
const ROUTE_COLOR = '#475569';

/** Boutons posés sur la carte : « Ligne entière » à gauche, zoom et plein écran à droite. */
function buttonBoxes(width: number): ScreenBox[] {
  return [{ left: 0, top: 0, right: 115, bottom: 48 }, { left: width - 52, top: 0, right: width, bottom: 125 }];
}

/** Étiquettes de départ et d'arrivée, chacune du côté le plus dégagé pour la ligne entière. */
function addEndLabels(map: MapLibreMap, start: LineMapEnd, end: LineMapEnd, sections: LineMapSection[]) {
  const { clientWidth: width, clientHeight: height } = map.getContainer();
  const route = sections.flatMap((section) => section.coordinates.map((point) => map.project(point)));
  const reserved = buttonBoxes(width);
  for (const [kind, { name, coordinates }] of [['Départ', start], ['Arrivée', end]] as const) {
    const element = document.createElement('div');
    element.className = `slow-segments-end${kind === 'Arrivée' ? ' is-arrival' : ''}`;
    element.textContent = `${kind} : ${name}`;
    const marker = new Marker({ element }).setLngLat(coordinates).addTo(map);
    // Mesurée une fois dans la page, puis reposée du bon côté.
    const size = { width: element.offsetWidth, height: element.offsetHeight };
    marker.remove();
    const point = map.project(coordinates);
    const corner = bestLabelCorner(point, size, { width, height }, route, reserved);
    reserved.push(labelBox(point, size, corner));
    new Marker({ element, anchor: corner, offset: [0, corner.startsWith('bottom') ? -7 : 7] })
      .setLngLat(coordinates)
      .addTo(map);
  }
}

interface SlowSegmentsMapProps {
  lineId: string;
  group: SlowSegmentGroup;
  /** Tronçon choisi dans la liste ou sur la carte (`sectionKey`). */
  selected: string | null;
  onSelect: (key: string | null) => void;
}

/**
 * Carte de la ligne vers un terminus : tracé officiel de ce sens en gris, tronçons lents en couleur par-dessus. Chargée au
 * clic (« Voir la carte ») : ni MapLibre ni le fond de carte ne sont demandés sans cela.
 */
export default function SlowSegmentsMap({ lineId, group, selected, onSelect }: SlowSegmentsMapProps) {
  const frameRef = useRef<HTMLDivElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  const [failure, setFailure] = useState(() => (webglAvailable() ? '' : NO_WEBGL));
  const [direction, setDirection] = useState<Omit<LineMapDirection, 'direction_id'> | null>(null);
  const sections = direction?.sections ?? null;
  const onSelectRef = useRef(onSelect);
  const selectedRef = useRef(selected);
  useEffect(() => {
    onSelectRef.current = onSelect;
    selectedRef.current = selected;
  });

  useEffect(() => {
    const controller = new AbortController();
    fetch(`/api/lines/slow-segments/map?${new URLSearchParams({ line: lineId })}`, { signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error();
        const { directions } = await response.json() as LineMapResponse;
        setDirection(directions.find((item) => item.direction_id === group.direction_id)
          ?? { sections: [], start: null, end: null });
      })
      .catch(() => {
        if (!controller.signal.aborted) setFailure('Impossible de charger le tracé de la ligne.');
      });
    return () => controller.abort();
  }, [lineId, group.direction_id]);

  const data = useMemo(() => (sections ? slowMapData(sections, group) : null), [sections, group]);

  /** Cadre le tronçon choisi, ou la ligne entière. */
  const frame = (map: MapLibreMap, key: string | null, duration: number) => {
    const section = key === null ? undefined : sections?.find((item) => sectionKey(item) === key);
    const bounds = section ? sectionBounds([section]) : data?.bounds;
    if (bounds) map.fitBounds(bounds, { padding: section ? 70 : LINE_PADDING, maxZoom: 15, duration });
  };

  useEffect(() => {
    const container = containerRef.current;
    if (!container || !data?.bounds || failure) return;
    let map: MapLibreMap;
    try {
      map = new MapLibreMap({
        container,
        style: MAP_STYLE_URL,
        bounds: data.bounds,
        fitBoundsOptions: { padding: LINE_PADDING, maxZoom: FIT_OPTIONS.maxZoom },
        attributionControl: false,
        cooperativeGestures: true,
        dragRotate: false,
        pitchWithRotate: false,
        touchPitch: false,
        locale: { ...FRENCH_LOCALE, 'Map.Title': 'Carte de la ligne' },
      });
    } catch (error) {
      console.error('Map unavailable:', error);
      queueMicrotask(() => setFailure(NO_WEBGL));
      return;
    }
    mapRef.current = map;
    map.touchZoomRotate.disableRotation();
    map.keyboard.disableRotation();
    map.addControl(new NavigationControl({ showCompass: false }), 'top-right');
    map.addControl(new FullscreenControl({ container: frameRef.current ?? container }), 'top-right');

    const { start, end } = direction ?? { start: null, end: null };
    if (start && end) addEndLabels(map, start, end, sections ?? []);

    map.on('load', () => {
      const round = { 'line-cap': 'round', 'line-join': 'round' } as const;
      map.addSource('line-route', { type: 'geojson', data: data.route });
      map.addSource('line-slow', { type: 'geojson', data: data.slow });
      map.addSource('line-ends', { type: 'geojson', data: data.ends });
      map.addLayer({
        id: 'line-route-casing', type: 'line', source: 'line-route', layout: round,
        paint: { 'line-color': '#ffffff', 'line-width': sizeByZoom(4, 6) },
      });
      map.addLayer({
        id: 'line-route', type: 'line', source: 'line-route', filter: ['!', ['get', 'dashed']], layout: round,
        paint: { 'line-color': ROUTE_COLOR, 'line-width': sizeByZoom(2, 3) },
      });
      map.addLayer({
        id: 'line-route-dashed', type: 'line', source: 'line-route', filter: ['get', 'dashed'],
        paint: { 'line-color': ROUTE_COLOR, 'line-width': sizeByZoom(2, 3), 'line-dasharray': [1.5, 1.2] },
      });
      map.addLayer({
        id: 'line-slow-casing', type: 'line', source: 'line-slow', layout: round,
        paint: { 'line-color': '#ffffff', 'line-width': sizeByZoom(8, 12) },
      });
      map.addLayer({
        id: 'line-slow-selected', type: 'line', source: 'line-slow', layout: round,
        filter: ['==', ['get', 'key'], selectedRef.current ?? ''],
        paint: { 'line-color': '#0f172a', 'line-width': sizeByZoom(9, 13) },
      });
      map.addLayer({
        id: 'line-slow', type: 'line', source: 'line-slow', layout: round,
        paint: { 'line-color': ['get', 'color'], 'line-width': sizeByZoom(5, 8) },
      });
      map.addLayer({
        id: 'line-ends', type: 'circle', source: 'line-ends',
        paint: {
          'circle-radius': sizeByZoom(2.5, 5),
          'circle-color': '#ffffff',
          'circle-stroke-width': sizeByZoom(1, 2.5),
          'circle-stroke-color': ['get', 'color'],
        },
      });
      // Une flèche au milieu de chaque tronçon, dans le sens de circulation ; dézoomée, la carte
      // n'en garde que ce qui tient sans se chevaucher.
      map.addImage('direction-arrow', directionArrow(), { pixelRatio: 2 });
      map.addLayer({
        id: 'line-arrows', type: 'symbol', source: 'line-route',
        layout: {
          'symbol-placement': 'line-center',
          'icon-image': 'direction-arrow',
          'icon-rotation-alignment': 'map',
          'icon-padding': 12,
        },
      });
      if (selectedRef.current) frame(map, selectedRef.current, 0);
    });

    const slowAt = ({ x, y }: { x: number; y: number }): string | null => {
      if (!map.getLayer('line-slow')) return null;
      const [feature] = map.queryRenderedFeatures(
        [[x - PICK_RADIUS_PX, y - PICK_RADIUS_PX], [x + PICK_RADIUS_PX, y + PICK_RADIUS_PX]],
        { layers: ['line-slow'] },
      );
      return feature ? String(feature.properties.key) : null;
    };
    map.on('mousemove', (event) => {
      map.getCanvas().style.cursor = slowAt(event.point) === null ? '' : 'pointer';
    });
    map.on('click', (event) => {
      const key = slowAt(event.point);
      if (key !== null) onSelectRef.current(key);
    });

    return () => {
      map.remove();
      mapRef.current = null;
    };
    // `frame` ne dépend que des données de la carte.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, failure]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !map.getLayer('line-slow-selected')) return;
    map.setFilter('line-slow-selected', ['==', ['get', 'key'], selected ?? '']);
    if (selected !== null) frame(map, selected, 400);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected]);

  if (failure) return <p className="status-message">{failure}</p>;
  if (!data) return <p className="status-message" role="status">Chargement du tracé…</p>;
  if (!data.bounds) return <p className="status-message">Le tracé de cette ligne n’est pas encore calculé.</p>;
  const segment = group.segments.find((item) => sectionKey(item) === selected);
  return (
    <div className="trip-map slow-segments-map">
      <div ref={frameRef} className="trip-map-frame">
        <div
          ref={containerRef}
          className="trip-map-canvas"
          role="region"
          aria-label={`Carte vers ${group.direction_id} : la liste des tronçons donne les mêmes informations`}
        />
        <button
          type="button"
          className="trip-map-whole"
          onClick={() => {
            onSelect(null);
            if (mapRef.current) frame(mapRef.current, null, 400);
          }}
        >
          Ligne entière
        </button>
        {segment ? (
          <p className="trip-map-selected">
            {segment.from_name} → {segment.to_name} : jusqu’à {formatLostTime(worstMean(segment))}
          </p>
        ) : null}
      </div>
      <p className="trip-map-note slow-segments-legend">
        <span><i className="is-route" />Tracé officiel</span>
        <span><b aria-hidden="true">➤</b> Sens de circulation</span>
        <span><i className="is-slow" />1 à 3 min perdues</span>
        <span><i className="is-bad" />Plus de 3 min</span>
        <span>Couleur du pire moment (journée, matin ou soir).</span>
        {data.approximate ? <span>Pointillés : tracé approximatif.</span> : null}
      </p>
      <MapCredits />
    </div>
  );
}
