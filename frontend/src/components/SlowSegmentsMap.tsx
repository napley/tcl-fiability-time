'use client';

import 'maplibre-gl/dist/maplibre-gl.css';
import { FullscreenControl, getVersion, Map as MapLibreMap, NavigationControl, setWorkerUrl } from 'maplibre-gl';
import { useEffect, useMemo, useRef, useState } from 'react';
import MapCredits from './MapCredits';
import { FIT_OPTIONS, FRENCH_LOCALE, MAP_STYLE_URL, NO_WEBGL, sizeByZoom, webglAvailable } from '@/lib/mapBase';
import { formatLostTime, worstMean } from '@/lib/slowSegments';
import { sectionBounds, sectionKey, slowMapData } from '@/lib/slowSegmentsMap';
import type { LineMapResponse, LineMapSection, SlowSegmentGroup } from '@/types';

setWorkerUrl(`/api/map-worker?v=${getVersion()}`);

const PICK_RADIUS_PX = 12;
const ROUTE_COLOR = '#475569';
// À droite du sens de marche : deux sens lents dans la même rue restent visibles côte à côte.
const SLOW_OFFSET = sizeByZoom(2, 4);

interface SlowSegmentsMapProps {
  lineId: string;
  groups: SlowSegmentGroup[];
  /** Tronçon choisi dans la liste ou sur la carte (`sectionKey`). */
  selected: string | null;
  onSelect: (key: string | null) => void;
}

/**
 * Carte de la ligne : tracé officiel en gris, tronçons lents en couleur par-dessus. Chargée au
 * clic (« Voir sur la carte ») : ni MapLibre ni le fond de carte ne sont demandés sans cela.
 */
export default function SlowSegmentsMap({ lineId, groups, selected, onSelect }: SlowSegmentsMapProps) {
  const frameRef = useRef<HTMLDivElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  const [failure, setFailure] = useState(() => (webglAvailable() ? '' : NO_WEBGL));
  const [sections, setSections] = useState<LineMapSection[] | null>(null);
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
        setSections((await response.json() as LineMapResponse).sections);
      })
      .catch(() => {
        if (!controller.signal.aborted) setFailure('Impossible de charger le tracé de la ligne.');
      });
    return () => controller.abort();
  }, [lineId]);

  const data = useMemo(() => (sections ? slowMapData(sections, groups) : null), [sections, groups]);

  /** Cadre le tronçon choisi, ou la ligne entière. */
  const frame = (map: MapLibreMap, key: string | null, duration: number) => {
    const section = key === null ? undefined : sections?.find((item) => sectionKey(item) === key);
    const bounds = section ? sectionBounds([section]) : data?.bounds;
    if (bounds) map.fitBounds(bounds, { padding: section ? 70 : FIT_OPTIONS.padding, maxZoom: 15, duration });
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
        fitBoundsOptions: FIT_OPTIONS,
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
        paint: { 'line-color': '#ffffff', 'line-width': sizeByZoom(8, 12), 'line-offset': SLOW_OFFSET },
      });
      map.addLayer({
        id: 'line-slow-selected', type: 'line', source: 'line-slow', layout: round,
        filter: ['==', ['get', 'key'], selectedRef.current ?? ''],
        paint: { 'line-color': '#0f172a', 'line-width': sizeByZoom(9, 13), 'line-offset': SLOW_OFFSET },
      });
      map.addLayer({
        id: 'line-slow', type: 'line', source: 'line-slow', layout: round,
        paint: { 'line-color': ['get', 'color'], 'line-width': sizeByZoom(5, 8), 'line-offset': SLOW_OFFSET },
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
  const segment = groups.flatMap((group) => group.segments).find((item) => sectionKey(item) === selected);
  return (
    <div className="trip-map slow-segments-map">
      <div ref={frameRef} className="trip-map-frame">
        <div
          ref={containerRef}
          className="trip-map-canvas"
          role="region"
          aria-label="Carte de la ligne : la liste des tronçons donne les mêmes informations"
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
        <span><i className="is-slow" />1 à 3 min perdues</span>
        <span><i className="is-bad" />Plus de 3 min</span>
        <span>Couleur du pire moment (journée, matin ou soir).</span>
        {data.approximate ? <span>Pointillés : tracé approximatif.</span> : null}
      </p>
      <MapCredits />
    </div>
  );
}
