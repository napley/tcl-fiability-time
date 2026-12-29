'use client';

import 'maplibre-gl/dist/maplibre-gl.css';
import {
  FullscreenControl,
  getVersion,
  Map as MapLibreMap,
  NavigationControl,
  setWorkerUrl,
  type ExpressionSpecification,
  type LineLayerSpecification,
} from 'maplibre-gl';
import { useEffect, useMemo, useRef, useState } from 'react';
import { addDirectionArrows, addEndLabels, FIT_OPTIONS, FRENCH_LOCALE, MAP_STYLE_URL, NO_WEBGL, sizeByZoom, webglAvailable } from '@/lib/mapBase';
import { STATUS_COLORS } from '@/lib/delays';
import { formatAdvance, formatEarlyShare } from '@/lib/earlyPassages';
import { formatLostTime, formatRunTime, worstMean } from '@/lib/slowSegments';
import {
  earlyStopKey,
  sectionBounds,
  sectionKey,
  sectionSpeed,
  slowMapData,
  speedMapData,
  type SpeedMoment,
} from '@/lib/slowSegmentsMap';
import type { SlowView } from './SlowSegments';
import type { EarlyStop, LineMapDirection, LineMapResponse, LineMapSection, SlowdownGroup, SlowSegment, SlowSegmentGroup } from '@/types';

setWorkerUrl(`/api/map-worker?v=${getVersion()}`);

const PICK_RADIUS_PX = 12;
// Place des étiquettes de départ et d'arrivée, et des boutons de zoom à droite.
const LINE_PADDING = { top: 56, bottom: 44, left: 28, right: 62 };
const ROUTE_COLOR = '#475569';

/** Tronçon choisi sur la carte des vitesses : « A → B : 4 km/h (7 min 30) ». */
function speedCaption(section: LineMapSection | undefined, moment: SpeedMoment): string | null {
  if (!section) return null;
  if (!section.times) return 'Vitesse inconnue sur ce tronçon';
  const speed = sectionSpeed(section, moment);
  const name = `${section.times.from_name} → ${section.times.to_name}`;
  return speed === null
    ? `${name} : vitesse inconnue, trop peu de courses à ces heures`
    : `${name} : ${Math.round(speed)} km/h (${formatRunTime(section.times[`${moment}_sec`])})`;
}

function lostTimeCaption(segment: SlowSegment | undefined): string | null {
  return segment
    ? `${segment.from_name} → ${segment.to_name} : jusqu’à ${formatLostTime(worstMean(segment))}`
    : null;
}

function earlyCaption(stop: EarlyStop | undefined): string | null {
  return stop
    ? `${stop.stop_name} : ${formatEarlyShare(stop.share)} des passages en avance, de ${formatAdvance(stop.delay_sec)}`
    : null;
}

interface SlowSegmentsMapProps {
  lineId: string;
  /** `slowdown` : vitesse réelle de toute la ligne ; `schedule` : tronçons en retard sur l'horaire. */
  view: SlowView;
  group: SlowSegmentGroup | SlowdownGroup;
  /** Arrêts souvent en avance dans ce sens, points bleus (`schedule`). */
  earlyStops: EarlyStop[];
  /** Moment dont la vitesse est affichée, commun à toutes les cartes (`slowdown`). */
  moment: SpeedMoment;
  /** Tronçon (`sectionKey`) ou arrêt en avance (`earlyStopKey`) choisi dans la liste ou sur la carte. */
  selected: string | null;
  onSelect: (key: string | null) => void;
}

/**
 * Carte de la ligne vers un terminus, sur le tracé officiel de ce sens : chaque tronçon coloré par
 * sa vitesse réelle, ceux de la liste cerclés de noir ; ou tracé gris et tronçons en retard en
 * couleur. Chargée quand son bloc approche de l'écran (SlowSegments).
 */
export default function SlowSegmentsMap({ lineId, view, group, earlyStops, moment, selected, onSelect }: SlowSegmentsMapProps) {
  const frameRef = useRef<HTMLDivElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  const [failure, setFailure] = useState(() => (webglAvailable() ? '' : NO_WEBGL));
  const [direction, setDirection] = useState<Omit<LineMapDirection, 'direction_id'> | null>(null);
  const sections = direction?.sections ?? null;
  // Ligne vue en entier, et non un tronçon choisi ou le cadrage du lecteur : à recadrer si la carte change de taille.
  const wholeRef = useRef(true);
  const momentRef = useRef(moment);
  const onSelectRef = useRef(onSelect);
  const selectedRef = useRef(selected);
  useEffect(() => {
    onSelectRef.current = onSelect;
    selectedRef.current = selected;
    momentRef.current = moment;
  });

  useEffect(() => {
    const controller = new AbortController();
    fetch(`/api/lines/slow-segments/map?${new URLSearchParams({ line: lineId })}`, { signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error();
        const { directions } = await response.json() as LineMapResponse;
        setDirection(directions.find((item) => item.direction_id === group.direction_id)
          ?? { sections: [], start: null, other_starts: [], end: null });
      })
      .catch(() => {
        if (!controller.signal.aborted) setFailure('Impossible de charger le tracé de la ligne.');
      });
    return () => controller.abort();
  }, [lineId, group.direction_id]);

  const data = useMemo(() => {
    if (!sections) return null;
    // `view` dit de quel type est `group` (SlowSegments).
    return view === 'slowdown'
      ? { ...speedMapData(sections, new Set(group.segments.map(sectionKey))), ends: null, early: null }
      : slowMapData(sections, group as SlowSegmentGroup, earlyStops);
  }, [sections, view, group, earlyStops]);

  /** Cadre le tronçon ou l'arrêt choisi, ou la ligne entière. */
  const frame = (map: MapLibreMap, key: string | null, duration: number) => {
    const stop = data?.early?.features.find(({ properties }) => properties.key === key);
    wholeRef.current = key === null;
    if (stop) {
      map.easeTo({ center: stop.geometry.coordinates, zoom: 14, duration });
      return;
    }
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
    wholeRef.current = true;
    map.touchZoomRotate.disableRotation();
    map.keyboard.disableRotation();
    map.addControl(new NavigationControl({ showCompass: false }), 'top-right');
    map.addControl(new FullscreenControl({ container: frameRef.current ?? container }), 'top-right');

    const { start, other_starts: otherStarts, end } = direction ?? { start: null, other_starts: [], end: null };
    const placeLabels = addEndLabels(map, {
      start,
      otherStarts,
      end,
      route: (sections ?? []).map((section) => section.coordinates),
      points: data.early?.features.map(({ geometry }) => geometry.coordinates),
      dots: true,
    });
    map.on('movestart', (event) => {
      if (event.originalEvent) wholeRef.current = false;
    });
    map.on('moveend', () => {
      if (wholeRef.current) placeLabels();
    });
    // Téléphone tourné, fenêtre réduite, plein écran : sans recadrage, les bouts et leurs étiquettes sortiraient.
    map.on('resize', () => {
      if (wholeRef.current) frame(map, null, 0);
    });

    map.on('load', () => {
      const round = { 'line-cap': 'round', 'line-join': 'round' } as const;
      map.addSource('line-route', { type: 'geojson', data: data.route });
      map.addSource('line-slow', { type: 'geojson', data: data.slow });
      const speeds = data.ends === null;
      map.addLayer({
        id: 'line-route-casing', type: 'line', source: 'line-route', layout: round,
        paint: { 'line-color': '#ffffff', 'line-width': speeds ? sizeByZoom(6, 9) : sizeByZoom(4, 6) },
      });
      // Tronçon choisi : cerclé, sous les couleurs.
      const selectedLayer = {
        id: 'line-selected', type: 'line', source: 'line-route', layout: round,
        filter: ['==', ['get', 'key'], selectedRef.current ?? ''],
        paint: { 'line-color': speeds ? '#2563eb' : '#0f172a', 'line-width': speeds ? sizeByZoom(12, 18) : sizeByZoom(9, 13) },
      } satisfies LineLayerSpecification;
      if (speeds) {
        map.addLayer(selectedLayer);
        map.addLayer({
          id: 'line-slow', type: 'line', source: 'line-slow', layout: round,
          paint: { 'line-color': '#0f172a', 'line-width': sizeByZoom(7, 11) },
        });
      }
      const routeColor: ExpressionSpecification | string = speeds ? ['get', momentRef.current] : ROUTE_COLOR;
      const routeWidth = speeds ? sizeByZoom(4, 7) : sizeByZoom(2, 3);
      map.addLayer({
        id: 'line-route', type: 'line', source: 'line-route', filter: ['!', ['get', 'dashed']], layout: round,
        paint: { 'line-color': routeColor, 'line-width': routeWidth },
      });
      map.addLayer({
        id: 'line-route-dashed', type: 'line', source: 'line-route', filter: ['get', 'dashed'],
        paint: { 'line-color': routeColor, 'line-width': routeWidth, 'line-dasharray': [1.5, 1.2] },
      });
      if (data.ends) {
        map.addLayer({
          id: 'line-slow-casing', type: 'line', source: 'line-slow', layout: round,
          paint: { 'line-color': '#ffffff', 'line-width': sizeByZoom(8, 12) },
        });
        map.addLayer(selectedLayer);
        map.addLayer({
          id: 'line-slow', type: 'line', source: 'line-slow', layout: round,
          paint: { 'line-color': ['get', 'color'], 'line-width': sizeByZoom(5, 8) },
        });
        map.addSource('line-ends', { type: 'geojson', data: data.ends });
        map.addLayer({
          id: 'line-ends', type: 'circle', source: 'line-ends',
          paint: {
            'circle-radius': sizeByZoom(2.5, 5),
            'circle-color': '#ffffff',
            'circle-stroke-width': sizeByZoom(1, 2.5),
            'circle-stroke-color': ['get', 'color'],
          },
        });
      }
      addDirectionArrows(map, 'line-route');
      if (data.early) {
        map.addSource('line-early', { type: 'geojson', data: data.early });
        map.addLayer({
          id: 'line-early', type: 'circle', source: 'line-early',
          paint: {
            'circle-radius': sizeByZoom(5, 7), 'circle-color': STATUS_COLORS.bleu,
            'circle-stroke-width': 2, 'circle-stroke-color': '#ffffff',
          },
        });
      }
      if (selectedRef.current) frame(map, selectedRef.current, 0);
    });

    // Carte des vitesses : tout tronçon se lit ; carte des retards : tronçons et arrêts de la liste.
    const pickable = data.ends === null ? ['line-route', 'line-route-dashed'] : ['line-slow', 'line-early'];
    const slowAt = ({ x, y }: { x: number; y: number }): string | null => {
      if (!pickable.every((layer) => map.getLayer(layer))) return null;
      const [feature] = map.queryRenderedFeatures(
        [[x - PICK_RADIUS_PX, y - PICK_RADIUS_PX], [x + PICK_RADIUS_PX, y + PICK_RADIUS_PX]],
        { layers: pickable },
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
    if (!map || !map.getLayer('line-selected')) return;
    map.setFilter('line-selected', ['==', ['get', 'key'], selected ?? '']);
    if (selected !== null) frame(map, selected, 400);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected]);

  useEffect(() => {
    const map = mapRef.current;
    if (view !== 'slowdown' || !map?.getLayer('line-route-dashed')) return;
    for (const layer of ['line-route', 'line-route-dashed']) map.setPaintProperty(layer, 'line-color', ['get', moment]);
  }, [view, moment]);

  if (failure) return <p className="status-message">{failure}</p>;
  if (!data) return <p className="status-message" role="status">Chargement du tracé…</p>;
  if (!data.bounds) return <p className="status-message">Le tracé de cette ligne n’est pas encore calculé.</p>;
  const caption = view === 'slowdown'
    ? speedCaption(sections?.find((item) => sectionKey(item) === selected), moment)
    : lostTimeCaption((group as SlowSegmentGroup).segments.find((item) => sectionKey(item) === selected))
      ?? earlyCaption(earlyStops.find((stop) => earlyStopKey(stop.stop_id) === selected));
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
        {caption ? <p className="trip-map-selected">{caption}</p> : null}
      </div>
      {data.approximate ? <p className="trip-map-note">Pointillés : tracé approximatif.</p> : null}
    </div>
  );
}
