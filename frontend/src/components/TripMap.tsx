'use client';

import 'maplibre-gl/dist/maplibre-gl.css';
import {
  FullscreenControl,
  getVersion,
  Map as MapLibreMap,
  NavigationControl,
  setWorkerUrl,
  type ExpressionSpecification,
  type MapMouseEvent,
} from 'maplibre-gl';
import { useEffect, useRef, useState } from 'react';
import { formatCompactDelta } from '@/lib/journeys';
import type { DriftClass } from '@/lib/tripStops';
import { DETOUR_COLOR, tripMapData } from '@/lib/tripShape';
import type { TripDetour, TripShapeResponse, TripStop } from '@/types';

// Fond de carte (doc/plan-v4.md, § 4) : plan OpenFreeMap, gratuit et sans clé. Attributions
// (OpenFreeMap, OpenMapTiles, OpenStreetMap, tracés SYTRAL) en légende sous la carte plutôt
// que sur elle : toujours visibles, sans recouvrir le plan d'un petit panneau.
const MAP_STYLE_URL = 'https://tiles.openfreemap.org/styles/liberty';
// Rayon de sélection d'un arrêt autour du clic ou du toucher, en pixels.
const PICK_RADIUS_PX = 14;
// Traits et pastilles grossissent entre ces deux zooms : sur une longue ligne vue en entier
// (environ 50 m par pixel à 10), des pastilles de taille fixe se toucheraient et cacheraient
// la dérive des tronçons.
const OVERVIEW_ZOOM = 10;
const FULL_SIZE_ZOOM = 12.5;
// Arrêt figé depuis la courbe ou la liste : la carte s'en approche si elle est plus loin que cela.
const STOP_ZOOM = 13.5;
const FIT_OPTIONS = { padding: 32, maxZoom: 16 };

type SizeValue = number | ExpressionSpecification;

/** Taille selon le zoom : `far` sur la course entière d'une longue ligne, `near` de près. */
function sizeByZoom(far: SizeValue, near: SizeValue): ExpressionSpecification {
  return ['interpolate', ['linear'], ['zoom'], OVERVIEW_ZOOM, far, FULL_SIZE_ZOOM, near] as ExpressionSpecification;
}

/** Valeur selon l'importance de l'arrêt (`TripMapStopRank`). */
function byRank(terminus: number, late: number, minor: number): ExpressionSpecification {
  return ['match', ['get', 'rank'], 'terminus', terminus, 'late', late, minor];
}

setWorkerUrl(`/api/map-worker?v=${getVersion()}`);

// Libellé retenu le 22/12/2026 (doc/archives/plan-deviations.md) : un constat, pas une cause.
const DETOUR_NOTE = 'Trajet relevé par GPS, différent du tracé officiel : chaque point est une position '
  + 'relevée (une toutes les 30 s environ), le trait qui les relie est approximatif ; le tracé officiel '
  + 'non suivi est en pointillés gris.';

const GPS_ROUTE_NOTE = 'Par endroits, tracé relevé par GPS (points : positions relevées, trait approximatif '
  + 'entre eux) : le tracé officiel ne passe pas par ces arrêts.';

const NO_WEBGL = 'Carte indisponible sur ce navigateur (WebGL désactivé ou non pris en charge).';

function webglAvailable(): boolean {
  try {
    const canvas = document.createElement('canvas');
    return Boolean(canvas.getContext('webgl2') ?? canvas.getContext('webgl'));
  } catch {
    return false;
  }
}

const FRENCH_LOCALE = {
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

interface TripMapProps {
  /** Tracé chargé par la vue de la course (`useTripShape`), null pendant le chargement. */
  shape: TripShapeResponse | null;
  stops: TripStop[];
  /** Classe de dérive du tronçon qui mène à chaque arrêt (`segmentClasses`, comme la liste). */
  segments: (DriftClass | null)[];
  range: { first: number; last: number };
  /** Écarts au tracé officiel relevés par GPS (`/api/trips/stops`). */
  detours: TripDetour[];
  highlighted: number | null;
  /** Arrêt figé par un clic (courbe, liste ou carte). */
  pinned: boolean;
  /** Survol d'un arrêt à la souris (sans clic). */
  onHover: (index: number) => void;
  /** Clic ou toucher d'un arrêt (`touch` : sélection sans figer, comme dans la liste). */
  onPick: (index: number, touch: boolean) => void;
}

/**
 * Carte d'une course (V4) : tracé coloré par la dérive de chaque tronçon, arrêts colorés par
 * leur retard, arrêt sélectionné entouré (le même que la courbe et la liste). Tracé de
 * `/api/trips/shape` chargé par la vue de la course, ou arrêts reliés en ligne droite s'il
 * n'est pas encore calculé.
 * Chargée à la demande (onglet « Carte ») : MapLibre n'alourdit pas le reste du site.
 */
export default function TripMap({
  shape, stops, segments, range, detours, highlighted, pinned, onHover, onPick,
}: TripMapProps) {
  const frameRef = useRef<HTMLDivElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  // Composant chargé côté navigateur seulement (`ssr: false`) : document disponible.
  const [failure, setFailure] = useState(() => (webglAvailable() ? '' : NO_WEBGL));
  // Derniers rappels et arrêt sélectionné, lus par les écouteurs de la carte (posés une fois).
  const callbacksRef = useRef({ onHover, onPick });
  const highlightedRef = useRef(highlighted);
  const pinnedRef = useRef(pinned);
  // Course entière à l'écran : gardée au changement de taille (plein écran), jusqu'au premier geste.
  const wholeTripRef = useRef(true);
  // Arrêt choisi sur la carte elle-même : elle ne bouge pas sous le pointeur.
  const pickedOnMapRef = useRef<number | null>(null);
  useEffect(() => {
    callbacksRef.current = { onHover, onPick };
    highlightedRef.current = highlighted;
    pinnedRef.current = pinned;
  });

  const data = shape ? tripMapData(stops, shape, segments, range, detours) : null;

  /** Approche l'arrêt si la carte est trop éloignée pour le distinguer, ou s'il est hors cadre. */
  const showStop = (map: MapLibreMap, index: number, approach: boolean) => {
    const stop = stops[index];
    if (!stop || stop.stop_lat === null || stop.stop_lon === null) return;
    const center: [number, number] = [stop.stop_lon, stop.stop_lat];
    const tooFar = approach && map.getZoom() < STOP_ZOOM;
    if (!tooFar && map.getBounds().contains(center)) return;
    wholeTripRef.current = false;
    map.easeTo({ center, duration: 300, ...(tooFar ? { zoom: STOP_ZOOM } : {}) });
  };

  const showWholeTrip = () => {
    if (!mapRef.current || !data?.bounds) return;
    wholeTripRef.current = true;
    mapRef.current.fitBounds(data.bounds, { ...FIT_OPTIONS, duration: 300 });
  };

  useEffect(() => {
    const container = containerRef.current;
    if (!container || !data || !data.bounds || mapRef.current || failure) return;
    const { bounds } = data;
    let map: MapLibreMap;
    try {
      map = new MapLibreMap({
        container,
        style: MAP_STYLE_URL,
        bounds,
        fitBoundsOptions: FIT_OPTIONS,
        attributionControl: false,
        cooperativeGestures: true,
        dragRotate: false,
        pitchWithRotate: false,
        touchPitch: false,
        locale: FRENCH_LOCALE,
      });
    } catch (error) {
      console.error('Map unavailable:', error);
      // Hors du corps de l'effet : pas de rendu en cascade.
      queueMicrotask(() => setFailure(NO_WEBGL));
      return;
    }
    mapRef.current = map;
    wholeTripRef.current = true;
    map.touchZoomRotate.disableRotation();
    map.keyboard.disableRotation();
    map.addControl(new NavigationControl({ showCompass: false }), 'top-right');
    map.addControl(new FullscreenControl({ container: frameRef.current ?? container }), 'top-right');
    // Geste du lecteur (déplacement, zoom, boutons ±) : son cadrage n'est plus modifié.
    map.on('movestart', (event) => {
      if (event.originalEvent) wholeTripRef.current = false;
    });
    map.on('resize', () => {
      if (wholeTripRef.current) map.fitBounds(bounds, { ...FIT_OPTIONS, duration: 0 });
    });

    let touch = false;
    const rememberPointer = (event: PointerEvent) => {
      touch = event.pointerType !== 'mouse';
    };
    container.addEventListener('pointerdown', rememberPointer);

    const stopAt = (event: MapMouseEvent): number | null => {
      if (!map.getLayer('trip-stops')) return null;
      const { x, y } = event.point;
      const features = map.queryRenderedFeatures(
        [[x - PICK_RADIUS_PX, y - PICK_RADIUS_PX], [x + PICK_RADIUS_PX, y + PICK_RADIUS_PX]],
        { layers: ['trip-stops'] },
      );
      let best: { index: number; distance: number } | null = null;
      for (const feature of features) {
        if (feature.geometry.type !== 'Point') continue;
        const projected = map.project(feature.geometry.coordinates as [number, number]);
        const distance = Math.hypot(projected.x - x, projected.y - y);
        if (!best || distance < best.distance) best = { index: Number(feature.properties.index), distance };
      }
      return best?.index ?? null;
    };

    map.on('load', () => {
      map.addSource('trip-lines', { type: 'geojson', data: data.lines });
      map.addSource('trip-stops', { type: 'geojson', data: data.points });
      map.addLayer({
        id: 'trip-lines-casing',
        type: 'line',
        source: 'trip-lines',
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: { 'line-color': '#ffffff', 'line-width': sizeByZoom(6, 9) },
      });
      map.addLayer({
        id: 'trip-lines',
        type: 'line',
        source: 'trip-lines',
        filter: ['!', ['get', 'dashed']],
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: { 'line-color': ['get', 'color'], 'line-width': sizeByZoom(4, 5) },
      });
      map.addLayer({
        id: 'trip-lines-dashed',
        type: 'line',
        source: 'trip-lines',
        filter: ['get', 'dashed'],
        paint: { 'line-color': ['get', 'color'], 'line-width': sizeByZoom(3, 4), 'line-dasharray': [1.5, 1.2] },
      });
      // Trajet relevé par GPS hors du tracé officiel : au-dessus des tronçons, sous les arrêts.
      map.addSource('trip-detours', { type: 'geojson', data: data.detours });
      map.addLayer({
        id: 'trip-detours-casing',
        type: 'line',
        source: 'trip-detours',
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: { 'line-color': '#ffffff', 'line-width': sizeByZoom(6, 8) },
      });
      map.addLayer({
        id: 'trip-detours',
        type: 'line',
        source: 'trip-detours',
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: { 'line-color': DETOUR_COLOR, 'line-width': 4 },
      });
      // Positions GPS relevées : seuls points mesurés de ces traces, sous les arrêts.
      map.addSource('trip-gps-points', { type: 'geojson', data: data.gpsPoints });
      map.addLayer({
        id: 'trip-gps-points',
        type: 'circle',
        source: 'trip-gps-points',
        paint: {
          'circle-radius': sizeByZoom(1, 3),
          'circle-color': ['get', 'color'],
          'circle-stroke-width': sizeByZoom(0, 1.5),
          'circle-stroke-color': '#ffffff',
        },
      });
      const known: ExpressionSpecification = ['==', ['get', 'state'], 'known'];
      map.addLayer({
        id: 'trip-stops',
        type: 'circle',
        source: 'trip-stops',
        layout: { 'circle-sort-key': byRank(2, 1, 0) },
        paint: {
          'circle-radius': sizeByZoom(byRank(4, 2.5, 1.25), 5),
          'circle-color': ['case', ['==', ['get', 'state'], 'unserved'], '#e2e8f0', ['get', 'color']],
          'circle-stroke-width': sizeByZoom(byRank(1.5, 0.75, 0.5), 2),
          'circle-stroke-color': ['case', known, '#ffffff', '#94a3b8'],
        },
      });
      map.addLayer({
        id: 'trip-stop-highlight',
        type: 'circle',
        source: 'trip-stops',
        filter: ['==', ['get', 'index'], highlightedRef.current ?? -1],
        paint: {
          'circle-radius': 10,
          'circle-color': 'rgba(0, 0, 0, 0)',
          'circle-stroke-width': 2.5,
          'circle-stroke-color': '#0f172a',
        },
      });
      // Arrêt figé dans la liste ou la courbe avant l'ouverture de la carte.
      if (pinnedRef.current && highlightedRef.current !== null) showStop(map, highlightedRef.current, true);
    });

    map.on('mousemove', (event) => {
      const index = stopAt(event);
      map.getCanvas().style.cursor = index === null ? '' : 'pointer';
      if (index !== null && !touch) callbacksRef.current.onHover(index);
    });
    map.on('click', (event) => {
      const index = stopAt(event);
      if (index === null) return;
      pickedOnMapRef.current = index;
      callbacksRef.current.onPick(index, touch);
    });

    return () => {
      container.removeEventListener('pointerdown', rememberPointer);
      map.remove();
      mapRef.current = null;
    };
    // Carte créée une fois les données prêtes ; le reste se met à jour par les effets suivants.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data !== null]);

  // Arrêt sélectionné (courbe, liste ou carte) : entouré, et ramené dans le cadre s'il en sort ;
  // figé ailleurs que sur la carte, elle s'en approche.
  useEffect(() => {
    if (!pinned) pickedOnMapRef.current = null;
    const map = mapRef.current;
    if (!map || !map.getLayer('trip-stop-highlight')) return;
    map.setFilter('trip-stop-highlight', ['==', ['get', 'index'], highlighted ?? -1]);
    if (highlighted !== null) showStop(map, highlighted, pinned && pickedOnMapRef.current !== highlighted);
    // `showStop` ne dépend que des arrêts.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [highlighted, pinned, stops]);

  if (failure) return <p className="status-message">{failure}</p>;
  if (!data) return <p className="status-message" role="status">Chargement du tracé…</p>;
  if (!data.bounds) return <p className="trip-view-empty">Aucun arrêt localisé : carte impossible.</p>;
  const selected = highlighted === null ? undefined : stops[highlighted];
  return (
    <div className="trip-map">
      <div ref={frameRef} className="trip-map-frame">
        <div
          ref={containerRef}
          className="trip-map-canvas"
          role="region"
          aria-label="Carte de la course : la liste des arrêts donne les mêmes informations"
        />
        <button type="button" className="trip-map-whole" onClick={showWholeTrip}>Course entière</button>
        {/* Plein écran seulement : la ligne de détail sous la courbe n'y est plus visible. */}
        {selected ? (
          <p className="trip-map-selected">
            {selected.stop_name}
            {selected.delay_sec === null ? '' : ` : ${formatCompactDelta(selected.delay_sec)} min`}
          </p>
        ) : null}
      </div>
      {data.approximate ? (
        <p className="trip-map-note">
          {shape?.route === 'wfs' || data.gpsRouted
            ? 'Tracé approximatif par endroits : pointillés en ligne droite entre deux arrêts.'
            : 'Tracé approximatif : arrêts reliés en ligne droite.'}
        </p>
      ) : null}
      {data.gpsRouted ? (
        <p className="trip-map-note">{GPS_ROUTE_NOTE}</p>
      ) : null}
      {detours.length > 0 ? (
        <p className="trip-map-note">
          <span className="trip-detour-swatch" aria-hidden="true" />
          {DETOUR_NOTE}
        </p>
      ) : null}
      <p className="trip-map-note trip-map-credits">
        Fond{' '}
        <a href="https://openfreemap.org" target="_blank" rel="noreferrer">OpenFreeMap</a>
        {' '}© <a href="https://www.openmaptiles.org/" target="_blank" rel="noreferrer">OpenMapTiles</a>
        {' '}© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">contributeurs OpenStreetMap</a>
        {' '}· tracés SYTRAL Mobilités (Licence Ouverte). Le fond est chargé depuis OpenFreeMap,
        qui reçoit votre adresse IP.
      </p>
    </div>
  );
}
