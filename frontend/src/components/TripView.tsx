'use client';

import {
  Fragment,
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type RefObject,
} from 'react';
import { delayStatus, STATUS_COLORS } from '@/lib/delays';
import {
  formatCompactDelta,
  formatJourneyTime,
  getDifferenceClass,
  gpsFallbackArrivalPlace,
  isGpsFallbackArrival,
  journeyDataStatus,
  measuredDeltas,
  measurementPlace,
  routeModification,
  routeModificationNote,
} from '@/lib/journeys';
import {
  DEPARTURE_SEGMENT_NOTE,
  fetchTripStops,
  formatStopTime,
  formatTripDuration,
  segmentClasses,
  servedRange,
  stopDrifts,
  type DriftClass,
  type StopDrift,
  type TripStopsSource,
} from '@/lib/tripStops';
import { audienceSignal, sendAudienceSignal } from '@/lib/audience';
import { fetchTripShape, splitDetours, straightShape } from '@/lib/tripShape';
import type { TripDetour, TripJourney, TripShapeResponse, TripStop, TripStopsResponse } from '@/types';
import dynamic from 'next/dynamic';
import DelayCurve from './DelayCurve';
import { MeasuredMark } from './TripTable';

// Carte (V4) chargée au premier clic sur l'onglet : MapLibre n'alourdit pas le reste du site.
const TripMap = dynamic(() => import('./TripMap'), {
  ssr: false,
  loading: () => <p className="status-message" role="status">Chargement de la carte…</p>,
});

/* ------------------------------------------------------------------------------------------
 * Navigation : la vue d'une course remplace la liste dans le même panneau (plan-v3, étape 6).
 * ---------------------------------------------------------------------------------------- */

/**
 * Marqueurs des entrées d'historique : celle d'un panneau ouvert (`SidePanel`) et celle de la
 * vue d'une course, ajoutée au-dessus. Le « précédent » du navigateur ou du téléphone retire
 * d'abord la course, puis ferme le panneau ; l'état de Next.js est toujours recopié.
 */
export const PANEL_HISTORY_KEY = 'tclPanel';
export const TRIP_HISTORY_KEY = 'tclTrip';

/** Paramètres d'URL d'une course ouverte : `…&date=2026-12-04&hour=8&trip=<trip_id>`. */
const TRIP_URL_PARAMETERS = ['date', 'hour', 'trip'];

/** URL courante avec (ou sans) la course ; les autres paramètres (filtres) sont gardés. */
function urlWithTrip(target: { serviceDate: string; hour: number; tripId: string } | null): string {
  const url = new URL(window.location.href);
  for (const parameter of TRIP_URL_PARAMETERS) url.searchParams.delete(parameter);
  if (target) {
    url.searchParams.set('date', target.serviceDate.slice(0, 10));
    url.searchParams.set('hour', String(target.hour));
    url.searchParams.set('trip', target.tripId);
  }
  return `${url.pathname}${url.search}${url.hash}`;
}

/**
 * Remplace l'entrée d'historique courante ; l'état d'historique de Next.js est gardé, comme
 * pour les filtres (`Dashboard.tsx`) : sans lui, le routeur recharge la page au retour.
 */
function replaceUrl(url: string) {
  window.history.replaceState(window.history.state, '', url);
}

export interface OpenedTrip {
  journey: TripJourney;
  /** Créneau de la course (heure de départ prévue), pour l'URL. */
  hour: number;
}

/**
 * État de la vue d'une course dans un panneau : ouverture par un clic (`pushState`, le retour
 * du navigateur revient à la liste) ou par un lien (`&trip=`, même entrée ajoutée après la
 * liste), retour par le bouton, Échap ou le navigateur, position de défilement de la liste
 * retrouvée et focus rendu à la ligne de la course.
 */
export function useTripView(serviceDate: string, panelRef: RefObject<HTMLElement | null>) {
  const [opened, setOpened] = useState<OpenedTrip | null>(null);
  // Copies synchrones de l'état, lues par les écouteurs (popstate, minuterie).
  const openedRef = useRef<OpenedTrip | null>(null);
  const lastOpenedRef = useRef<OpenedTrip | null>(null);
  // Vrai si l'entrée d'historique courante est celle de la course, ajoutée par pushState.
  const pushedRef = useRef(false);
  const listScrollRef = useRef(0);
  const returnFocusRef = useRef<string | null>(null);

  const display = useCallback((next: OpenedTrip | null) => {
    const current = openedRef.current;
    if (next && !current) listScrollRef.current = panelRef.current?.scrollTop ?? 0;
    if (!next && current) returnFocusRef.current = current.journey.trip_id;
    openedRef.current = next;
    setOpened(next);
  }, [panelRef]);

  /** Ouvre la vue ; `fromLink` : course de l'URL, la liste prend l'entrée d'historique sans course. */
  const open = useCallback((journey: TripJourney, hour: number, fromLink = false) => {
    if (openedRef.current) return;
    const next = { journey, hour };
    if (fromLink) replaceUrl(urlWithTrip(null));
    window.history.pushState(
      { ...window.history.state, [TRIP_HISTORY_KEY]: true },
      '',
      urlWithTrip({ serviceDate, hour, tripId: journey.trip_id }),
    );
    pushedRef.current = true;
    lastOpenedRef.current = next;
    display(next);
  }, [serviceDate, display]);

  /** Retour à la liste (bouton, Échap) : par l'historique si la course y a son entrée. */
  const back = useCallback(() => {
    const current = openedRef.current;
    if (!current) return;
    if (pushedRef.current) {
      pushedRef.current = false;
      window.history.back();
      // Secours si popstate n'arrivait pas : la vue se ferme quand même.
      window.setTimeout(() => {
        if (openedRef.current !== current) return;
        replaceUrl(urlWithTrip(null));
        display(null);
      }, 400);
      return;
    }
    replaceUrl(urlWithTrip(null));
    display(null);
  }, [display]);

  /**
   * Fermeture du panneau : ses entrées d'historique (panneau et course) sont retirées par
   * `SidePanel` en une fois ; sans elles, l'URL perd seulement la course.
   */
  const discard = useCallback(() => {
    openedRef.current = null;
    pushedRef.current = false;
    if (!window.history.state?.[PANEL_HISTORY_KEY]) replaceUrl(urlWithTrip(null));
  }, []);

  /** Course d'un lien introuvable dans le créneau : l'URL la retire, la liste reste affichée. */
  const forgetLink = useCallback(() => replaceUrl(urlWithTrip(null)), []);

  // Retour (ou avance) du navigateur : la vue suit l'URL.
  useEffect(() => {
    const onPopState = () => {
      const tripId = new URLSearchParams(window.location.search).get('trip');
      const last = lastOpenedRef.current;
      if (tripId && last && last.journey.trip_id === tripId) {
        // Avance vers la course qu'on vient de quitter : elle se rouvre.
        if (!openedRef.current) {
          pushedRef.current = true;
          display(last);
        }
        return;
      }
      pushedRef.current = false;
      if (openedRef.current) display(null);
    };
    window.addEventListener('popstate', onPopState);
    return () => window.removeEventListener('popstate', onPopState);
  }, [display]);

  // Haut de la vue à l'ouverture ; au retour, même position de la liste et focus sur la course.
  useLayoutEffect(() => {
    const panel = panelRef.current;
    if (!panel) return;
    if (opened) {
      panel.scrollTop = 0;
      return;
    }
    const tripId = returnFocusRef.current;
    if (tripId === null) return;
    returnFocusRef.current = null;
    panel.scrollTop = listScrollRef.current;
    panel.querySelector<HTMLElement>(`[data-trip-id="${CSS.escape(tripId)}"]`)?.focus({ preventScroll: true });
  }, [opened, panelRef]);

  return { opened, open, back, discard, forgetLink };
}

/* ------------------------------------------------------------------------------------------
 * En-tête : valeurs de la fiche (trip_journeys), comme l'ancien détail d'une course.
 * ---------------------------------------------------------------------------------------- */

/**
 * Horaires prévus et réels de la fiche, arrêts de mesure et durées. Une heure mesurée par la
 * position GPS du véhicule est suivie de ◉ ; une arrivée estimée d'après sa dernière position
 * (repli GPS) n'en a pas ; sans aucune estimation, seule la durée prévue.
 */
/**
 * Course vue dans le flux sans aucune heure réelle au départ ni à l'arrivée (horaire
 * théorique `T` seulement aux extrémités) : des arrêts intermédiaires peuvent être estimés.
 */
function hasNoEstimate(journey: TripJourney): boolean {
  const measured = measuredDeltas(journey);
  return journey.is_observed && journey.start_delay_stop_id === null
    && journey.end_delay_stop_id === null && !measured.departure && !measured.arrival
    && !isGpsFallbackArrival(journey);
}

/** Note d'une course planifiée (sans temps réel), selon ce qu'on en sait. */
function plannedNote(journey: TripJourney, hasStops: boolean): string | null {
  if (!journey.is_observed) return 'Planifiée : aucune donnée temps réel collectée pour cette course.';
  if (!hasNoEstimate(journey)) return null;
  return hasStops
    ? 'Planifiée : pas de temps réel au départ ni à l’arrivée, seulement à quelques arrêts (ci-dessous).'
    : 'Planifiée : TCL n’a publié aucun temps réel pour cette course.';
}

function TripSummary({ journey, hasStops }: { journey: TripJourney; hasStops: boolean }) {
  const measured = measuredDeltas(journey);
  const modified = routeModification(journey);
  const modificationNote = routeModificationNote(journey);
  // Lieu des mesures, seulement quand il sort de l'ordinaire : ◉ dit déjà qu'une valeur est
  // mesurée au premier arrêt ou au terminus, et la note de trajet modifié dit où il a été coupé.
  const departurePlace = measured.departure || modified.start ? null
    : measurementPlace(journey.start_delay_stop_id, journey.start_stop_id,
      '', 'départ estimé à un arrêt proche du départ') || null;
  const arrivalPlace = measured.arrival || modified.end ? null
    : isGpsFallbackArrival(journey) ? gpsFallbackArrivalPlace(journey.end_delay_lead_sec)
    : journey.end_delay_stop_id !== null && journey.end_delay_stop_id !== journey.end_stop_id
      ? estimatedArrivalPlace(journey) : null;
  const placesText = [departurePlace, arrivalPlace].filter(Boolean).join(' · ');
  const planned = plannedNote(journey, hasStops);
  const places = placesText ? placesText.charAt(0).toUpperCase() + placesText.slice(1) : null;
  return (
    <div className="trip-summary">
      {planned ? <p className="trip-summary-note">{planned}</p> : null}
      {journey.is_suspect ? (
        <p className="trip-summary-note is-warning">
          Heures publiées par TCL conservées telles quelles, mais avance de plus de 20 min
          impossible : sans doute l’identifiant d’une autre course du même véhicule. Course
          exclue des couleurs et des pourcentages.
        </p>
      ) : null}
      {modificationNote ? <p className="trip-summary-note is-modified">{modificationNote}</p> : null}
      <dl className="trip-ticket">
        <SummaryTile
          place="start"
          label="Départ"
          value={formatJourneyTime(journey.effective_departure_time_sec)}
          planned={formatJourneyTime(journey.scheduled_departure_time_sec)}
          delta={journey.start_delay_sec}
          measured={measured.departure}
          struck={journey.is_suspect}
          observed={journey.is_observed}
        />
        <SummaryTile
          place="middle"
          label={modified.start || modified.end ? 'Partie desservie' : 'Trajet'}
          value={formatTripDuration(journey.effective_duration_sec)}
          planned={formatTripDuration(journey.scheduled_duration_sec)}
          delta={journey.duration_delta_sec}
          measured={measured.duration}
          struck={journey.is_suspect}
          observed={journey.is_observed}
          partial={modified.start || modified.end}
        />
        <SummaryTile
          place="end"
          label="Arrivée"
          value={formatJourneyTime(journey.effective_arrival_time_sec)}
          planned={formatJourneyTime(journey.scheduled_arrival_time_sec)}
          delta={journey.end_delay_sec}
          measured={measured.arrival}
          struck={journey.is_suspect}
          observed={journey.is_observed}
        />
      </dl>
      {places ? <p className="trip-summary-places">{places}</p> : null}
    </div>
  );
}

interface SummaryTileProps {
  /** Colonne du billet : départ à gauche, trajet au centre (sur le trait), arrivée à droite. */
  place: 'start' | 'middle' | 'end';
  label: string;
  value: string;
  planned: string;
  delta: number | null;
  measured: boolean;
  /** Annonce incohérente : écart barré, comme dans le tableau des courses. */
  struck: boolean;
  /** Trajet modifié : trait du billet en pointillé. */
  partial?: boolean;
  /** Course vue dans le flux : sans elle, pas de mention « écart inconnu » (la note le dit). */
  observed: boolean;
}

/**
 * Une colonne du billet : intitulé, valeur réelle en grand (◉ si mesurée), écart coloré, puis
 * valeur prévue. Au centre, la durée est posée sur le trait qui relie départ
 * et arrivée (pointillé pour un trajet modifié).
 */
function SummaryTile({ place, label, value, planned, delta, measured, struck, observed, partial = false }: SummaryTileProps) {
  const known = delta !== null;
  // Valeur réelle inconnue : l'horaire prévu prend sa place, en gris, plutôt qu'un « — ».
  const plannedOnly = value === '—';
  const valueContent = plannedOnly ? (
    <span className="is-planned">{planned}</span>
  ) : (
    <>
      {value}
      {measured ? <MeasuredMark /> : null}
    </>
  );
  return (
    <div className={`trip-ticket-part is-${place}`}>
      <dt>{label}</dt>
      <dd className="trip-ticket-value">
        {place === 'middle' ? (
          <span className={`trip-ticket-track${partial ? ' is-partial' : ''}`}>
            <span className="trip-ticket-duration">{valueContent}</span>
          </span>
        ) : valueContent}
      </dd>
      {known || observed ? (
        <dd className={`trip-ticket-delta${known ? getDifferenceClass(delta) : ' is-unknown'}${struck ? ' is-struck' : ''}`}>
          {known ? `${formatCompactDelta(delta)} min` : 'écart inconnu'}
        </dd>
      ) : null}
      <dd className="trip-ticket-detail">{plannedOnly ? 'prévu' : `prévu ${planned}`}</dd>
    </div>
  );
}

/** « arrivée estimée au terminus », « arrivée estimée 4 min avant le terminus » (annonce `E`). */
function estimatedArrivalPlace(journey: TripJourney): string | null {
  return measurementPlace(journey.end_delay_stop_id, journey.end_stop_id,
    'arrivée estimée au terminus', journey.end_delay_lead_sec !== null
      ? `arrivée estimée ${Math.round(journey.end_delay_lead_sec / 60)} min avant le terminus`
      : 'arrivée estimée peu avant le terminus');
}

/* ------------------------------------------------------------------------------------------
 * Liste des arrêts (« thermomètre »).
 * ---------------------------------------------------------------------------------------- */

/** Retards de la liste estimés par TCL (course non suivie par GPS) : seul cas signalé. */
const ESTIMATED_STOPS_NOTE = 'Retards aux arrêts estimés par TCL, en avance en début de ligne (1 à 2 min).';

/**
 * Extrémité de l'en-tête absente de la liste (la fiche et la liste peuvent différer) :
 * départ ou arrivée estimés d'une course mesurée par GPS (la liste ne garde que les mesures),
 * arrivée d'une course estimée datée à un arrêt avant le terminus (repli `E`).
 */
function headerOnlyNotes(
  journey: TripJourney,
  source: TripStopsSource,
  stops: TripStop[],
  range: { first: number; last: number },
): { start: string | null; end: string | null } {
  const measuredOnly = ' ; cette liste ne garde que les passages mesurés par GPS.';
  let start: string | null = null;
  if (stops[range.first]?.delay_sec === null && journey.start_delay_sec !== null) {
    const measured = journey.start_delay_source === 'mesure';
    const place = measured
      ? 'départ mesuré par GPS'
      : measurementPlace(journey.start_delay_stop_id, journey.start_stop_id,
        'départ estimé au premier arrêt', 'départ estimé à un arrêt proche du départ') ?? 'départ estimé';
    start = source === 'mesure' && !measured
      ? `En-tête : ${place}${measuredOnly}`
      : `En-tête : ${place}, non repris à cet arrêt.`;
  }
  let end: string | null = null;
  if (stops[range.last]?.delay_sec === null && journey.end_delay_sec !== null) {
    const measured = journey.end_delay_source === 'mesure';
    const place = measured
      ? 'arrivée mesurée par GPS'
      : isGpsFallbackArrival(journey)
        ? gpsFallbackArrivalPlace(journey.end_delay_lead_sec)
        : estimatedArrivalPlace(journey) ?? 'arrivée estimée';
    if (source === 'mesure' && !measured) end = `En-tête : ${place}${measuredOnly}`;
    else if (!measured && journey.end_delay_stop_id !== null && journey.end_delay_stop_id !== journey.end_stop_id) {
      end = `En-tête : ${place} ; aucune estimation à ce terminus.`;
    } else end = `En-tête : ${place}, non reprise à cet arrêt.`;
  }
  return { start, end };
}

function plural(count: number, singular: string, pluralForm: string): string {
  return `${count} ${count > 1 ? pluralForm : singular}`;
}

/** Retard à un arrêt en toutes lettres (survol). */
function stopDelayTitle(delaySec: number, source: TripStopsSource): string {
  const nature = source === 'mesure' ? 'mesuré par GPS' : 'estimé';
  const minutes = Math.round(delaySec / 60);
  if (minutes === 0) return `Passage ${nature} à l’heure prévue`;
  return `Passage ${nature} ${Math.abs(minutes)} min ${minutes > 0 ? 'après' : 'avant'} l’heure prévue`;
}

function driftText(drift: StopDrift, index: number, stops: TripStop[]): string | null {
  if (drift.label === null || drift.from === null) return null;
  return drift.from === index - 1
    ? `${drift.label} sur ce tronçon`
    : `${drift.label} depuis ${stops[drift.from].stop_name}`;
}

interface StopListProps {
  stops: TripStop[];
  source: TripStopsSource;
  drifts: StopDrift[];
  segments: (DriftClass | null)[];
  range: { first: number; last: number };
  /** Écarts au tracé officiel : une ligne après l'arrêt où chacun commence. */
  detours: TripDetour[];
  notes: { start: string | null; end: string | null };
  highlighted: number | null;
  /** Survol d'un arrêt à la souris : le curseur de la courbe se place sur lui (sauf arrêt figé). */
  onHover: (index: number) => void;
  /** Clic à la souris : l'arrêt est figé (libéré par un second clic). */
  onPick: (index: number) => void;
  /** Toucher ou stylet : l'arrêt est sélectionné sans être figé (pas de survol à bloquer). */
  onTouchSelect: (index: number) => void;
  listRef: RefObject<HTMLOListElement | null>;
}

function StopList({
  stops, source, drifts, segments, range, detours, notes, highlighted, onHover, onPick, onTouchSelect, listRef,
}: StopListProps) {
  const unservedBefore = range.first;
  const unservedAfter = stops.length - 1 - range.last;
  // Type du dernier pointeur appuyé : le clic qui suit fige l'arrêt seulement à la souris.
  const pointerTypeRef = useRef('mouse');
  const isServed = (index: number) => index >= range.first && index <= range.last;
  // Trait qui mène à l'arrêt : pointillé gris s'il touche un arrêt non desservi.
  const segmentAt = (index: number): string => {
    if (index <= 0 || index >= stops.length) return 'is-none';
    if (!isServed(index) || !isServed(index - 1)) return 'is-unserved';
    return segments[index] ?? 'is-unknown';
  };

  return (
    <ol className="trip-stops" ref={listRef} aria-label="Arrêts de la course">
      {stops.map((stop, index) => {
        const served = isServed(index);
        const drift = drifts[index];
        const known = served && stop.delay_sec !== null;
        const text = served ? driftText(drift, index, stops) : null;
        const note = index === range.first ? notes.start : index === range.last ? notes.end : null;
        const lineIn = segmentAt(index);
        const lineOut = segmentAt(index + 1);
        const dotStyle = known ? { backgroundColor: STATUS_COLORS[delayStatus(stop.delay_sec)] } : undefined;
        return (
          <Fragment key={stop.position}>
            {index === range.first && unservedBefore > 0 ? (
              <li className="trip-stop trip-stops-cut">
                <Rail line="is-unserved" />
                <span className="trip-stop-wide">
                  Départ en cours de route à {stop.stop_name} :{' '}
                  {plural(unservedBefore, 'arrêt non desservi', 'arrêts non desservis')}
                </span>
              </li>
            ) : null}
            <li
              data-position={index}
              className={`trip-stop${served ? '' : ' is-unserved'}${served && !known ? ' is-undated' : ''}`
                + `${highlighted === index ? ' is-highlighted' : ''}`}
              title={[text, served && drift.biased ? DEPARTURE_SEGMENT_NOTE : null].filter(Boolean).join('\n') || undefined}
              onPointerEnter={(event) => {
                if (event.pointerType === 'mouse') onHover(index);
              }}
              onPointerDown={(event) => {
                pointerTypeRef.current = event.pointerType;
              }}
              onClick={() => {
                if (pointerTypeRef.current === 'mouse') onPick(index);
                else onTouchSelect(index);
              }}
            >
              <span className="trip-stop-rail" aria-hidden="true">
                <span className={`trip-stop-line ${lineIn}`} />
                <span className="trip-stop-dot" style={dotStyle} />
                <span className={`trip-stop-line ${lineOut}`} />
              </span>
              <span className="trip-stop-name">
                {stop.stop_name}
                {served ? null : <span className="visually-hidden"> (non desservi)</span>}
                {/* Dérive du tronçon : couleur du trait à l'écran, texte pour les lecteurs d'écran. */}
                {text ? <span className="visually-hidden">, {text}</span> : null}
              </span>
              <span className="trip-stop-time">{formatStopTime(stop.scheduled_sec)}</span>
              <span
                className={`trip-stop-delay${known ? getDifferenceClass(stop.delay_sec) : ''}`}
                title={known && stop.delay_sec !== null ? stopDelayTitle(stop.delay_sec, source) : undefined}
              >
                {!served ? '' : known ? `${formatCompactDelta(stop.delay_sec)} min` : '—'}
              </span>
              {note ? (
                <>
                  <Rail line={lineOut} />
                  <span className="trip-stop-wide trip-stop-note">{note}</span>
                </>
              ) : null}
            </li>
            {detours.filter((detour) => detour.from === index).map((detour) => (
              <li key={`detour-${detour.from}-${detour.to}`} className="trip-stop trip-stop-detour">
                <Rail line={lineOut} />
                <span className="trip-stop-wide">
                  <span className="trip-detour-swatch" aria-hidden="true" />
                  Trajet relevé par GPS, différent du tracé officiel entre {stop.stop_name} et{' '}
                  {stops[detour.to].stop_name}
                </span>
              </li>
            ))}
            {index === range.last && unservedAfter > 0 ? (
              <li className="trip-stop trip-stops-cut">
                <Rail line="is-unserved" />
                <span className="trip-stop-wide">
                  Demi-tour à {stop.stop_name} :{' '}
                  {plural(unservedAfter, 'arrêt non desservi', 'arrêts non desservis')}
                </span>
              </li>
            ) : null}
          </Fragment>
        );
      })}
    </ol>
  );
}

interface StopCaptionProps {
  stops: TripStop[];
  drifts: StopDrift[];
  range: { first: number; last: number };
  highlighted: number | null;
}

/**
 * Ligne de détail sous la courbe : l'arrêt sélectionné (survol, toucher, glisser, arrêt figé)
 * avec son écart et la dérive du tronçon qui y mène, texte que la liste ne
 * montre plus (couleur du trait seule). Hauteur réservée : la liste ne bouge pas. Doublon de
 * la liste, caché aux lecteurs d'écran.
 */
function StopCaption({ stops, drifts, range, highlighted }: StopCaptionProps) {
  const stop = highlighted === null ? undefined : stops[highlighted];
  if (highlighted === null || !stop) {
    return (
      <p className="trip-stop-caption is-hint" aria-hidden="true">
        Survolez ou touchez la courbe ou un arrêt pour son détail.
      </p>
    );
  }
  const served = highlighted >= range.first && highlighted <= range.last;
  const drift = drifts[highlighted];
  const text = served ? driftText(drift, highlighted, stops) : null;
  return (
    <p className="trip-stop-caption" aria-hidden="true">
      <strong>{stop.stop_name}</strong>
      <span className={served && stop.delay_sec !== null ? getDifferenceClass(stop.delay_sec) : undefined}>
        {' · '}
        {!served ? 'non desservi' : stop.delay_sec === null ? 'non daté' : `${formatCompactDelta(stop.delay_sec)} min`}
      </span>
      {text ? <span className={`trip-stop-drift ${drift.className}`}> · {text}</span> : null}
    </p>
  );
}

/** Légende de la vue (« Lire cette vue ») : échantillons aux couleurs réelles, une ligne par signe. */
function TripLegend() {
  const drifts: [string, string][] = [
    ['is-recovered', 'rattrape plus d’une minute'],
    ['is-steady', '±1 min, dans la précision de la mesure'],
    ['is-slow', 'perd jusqu’à 3 min'],
    ['is-bad', 'perd plus de 3 min'],
    ['is-unknown', 'inconnu'],
  ];
  return (
    <div className="trip-legend">
      <p className="trip-legend-title">Valeurs</p>
      <ul className="trip-legend-text">
        <li>◉ : mesuré par la position GPS du véhicule (±30 s aux arrêts).</li>
        <li>Sans ◉ : estimé par TCL, ou d’après la dernière position GPS si le lieu est précisé.</li>
      </ul>
      <p className="trip-legend-title">Arrêts</p>
      <ul>
        <li>
          <span className="trip-legend-dots" aria-hidden="true">
            {(['bleu', 'vert', 'orange', 'rouge'] as const).map((status) => (
              <span key={status} className="trip-legend-dot" style={{ backgroundColor: STATUS_COLORS[status] }} />
            ))}
          </span>
          Pastille : retard à l’arrêt, mêmes couleurs que la grille
        </li>
        <li>
          <span className="trip-legend-dot is-undated" aria-hidden="true" />
          Cercle vide et « — » : passage non daté
        </li>
        <li>
          <span className="trip-legend-dot is-unserved" aria-hidden="true" />
          <span><s>Nom barré</s> : prévu mais non desservi (trajet modifié)</span>
        </li>
      </ul>
      <p className="trip-legend-title">Trait entre deux arrêts : retard pris sur le tronçon (détail sous la courbe)</p>
      <ul>
        {drifts.map(([className, label]) => (
          <li key={className}>
            <span className={`trip-legend-line trip-stop-line ${className}`} aria-hidden="true" />
            {label}
          </li>
        ))}
      </ul>
      <p className="trip-legend-title">Courbe</p>
      <ul className="trip-legend-text">
        <li>Retard le long de la ligne ; une pente montante signale du temps perdu.</li>
        <li>Graduations en minutes, 0 : à l’heure ; échelle d’au moins ±3 min.</li>
        <li>Survolez, touchez la courbe ou glissez le doigt dessus pour parcourir les arrêts ; survolez ou touchez un arrêt de la liste pour le situer.</li>
        <li>À la souris, un clic fige l’arrêt (curseur épais) ; un second clic sur lui le libère.</li>
      </ul>
    </div>
  );
}

/** Morceau du trait vertical à côté d'une ligne de texte (dérive, mention, coupure). */
function Rail({ line }: { line: string }) {
  return (
    <span className="trip-stop-rail" aria-hidden="true">
      <span className={`trip-stop-line ${line}`} />
    </span>
  );
}

/* ------------------------------------------------------------------------------------------
 * Vue d'une course.
 * ---------------------------------------------------------------------------------------- */

/**
 * Tracé de la course (`/api/trips/shape`), chargé une fois si `enabled` (carte ouverte, ou écart
 * au tracé à trier pour la liste) ; arrêts reliés en ligne droite sans tracé calculé ou en cas
 * d'erreur. Null tant qu'il n'est pas chargé.
 */
function useTripShape(
  params: { lineId: string; serviceDate: string; tripId: string },
  stops: TripStop[],
  enabled: boolean,
): TripShapeResponse | null {
  const [shape, setShape] = useState<TripShapeResponse | null>(null);
  const { lineId, serviceDate, tripId } = params;
  useEffect(() => {
    if (!enabled || shape !== null) return;
    const controller = new AbortController();
    fetchTripShape({ lineId, serviceDate, tripId }, controller.signal)
      .then((loaded) => setShape(loaded.route === null ? straightShape(stops) : loaded))
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        console.error('Failed to load trip shape:', error);
        setShape(straightShape(stops));
      });
    return () => controller.abort();
  }, [enabled, shape, lineId, serviceDate, tripId, stops]);
  return shape;
}

const EMPTY_DETOURS: TripDetour[] = [];

interface TripViewProps {
  lineId: string;
  serviceDate: string;
  journey: TripJourney;
  /** « Courses de 08 h », « Journée du 4 décembre » (sans la flèche). */
  backLabel: string;
  onBack: () => void;
}

/**
 * Vue d'une course dans le panneau (V3) : en-tête (valeurs de la fiche), courbe du retard
 * le long de la ligne, puis les arrêts avec leur retard et la dérive de chaque tronçon
 * (valeurs de `trip_stop_delays`). Clé : l'identifiant de la course (état remis à zéro).
 */
export default function TripView({ lineId, serviceDate, journey, backLabel, onBack }: TripViewProps) {
  const titleRef = useRef<HTMLHeadingElement>(null);
  const listRef = useRef<HTMLOListElement>(null);
  const [data, setData] = useState<TripStopsResponse | null>(null);
  const [error, setError] = useState('');
  const [highlighted, setHighlighted] = useState<number | null>(null);
  // Arrêt figé par un clic : le survol (courbe ou liste) ne déplace plus le curseur.
  const [pinned, setPinned] = useState(false);
  // Onglet sous la courbe : liste des arrêts ou carte (V4).
  const [tab, setTab] = useState<'stops' | 'map'>('stops');

  useEffect(() => {
    titleRef.current?.focus({ preventScroll: true });
  }, []);

  // Mesure d'audience : vue remise à zéro (clé) pour chaque course ; carte comptée une fois.
  useEffect(() => {
    sendAudienceSignal(audienceSignal('course', lineId, serviceDate));
  }, [lineId, serviceDate, journey.trip_id]);
  const mapCounted = useRef(false);
  useEffect(() => {
    if (tab !== 'map' || mapCounted.current) return;
    mapCounted.current = true;
    sendAudienceSignal(audienceSignal('carte', lineId, serviceDate));
  }, [tab, lineId, serviceDate]);

  useEffect(() => {
    const controller = new AbortController();
    fetchTripStops({ lineId, serviceDate, tripId: journey.trip_id }, controller.signal)
      .then(setData)
      .catch((loadError: unknown) => {
        if (!controller.signal.aborted) {
          setError(loadError instanceof Error ? loadError.message : 'Erreur de chargement des arrêts.');
        }
      });
    return () => controller.abort();
  }, [lineId, serviceDate, journey.trip_id]);

  const showStop = useCallback((index: number, instant = false) => {
    setHighlighted(index);
    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    listRef.current?.querySelector(`[data-position="${index}"]`)?.scrollIntoView({
      block: 'center',
      behavior: instant || reducedMotion ? 'auto' : 'smooth',
    });
  }, []);

  /** Clic : fige l'arrêt, ou le libère si c'est déjà l'arrêt figé. */
  const pickStop = (index: number, scrollList: boolean) => {
    if (pinned && highlighted === index) {
      setPinned(false);
      return;
    }
    setPinned(true);
    if (scrollList) showStop(index);
    else setHighlighted(index);
  };

  const stops = data?.stops ?? [];
  const source = data?.source ?? null;
  const hasStops = source !== null && stops.length > 0;
  const range = servedRange(stops, journey);
  const drifts = stopDrifts(stops, source, range.first);
  const segments = segmentClasses(drifts, stops);
  const detours = data?.detours ?? EMPTY_DETOURS;
  const shape = useTripShape(
    { lineId, serviceDate, tripId: journey.trip_id }, stops, hasStops && (tab === 'map' || detours.length > 0),
  );
  // Liste : seulement les vrais écarts, connus une fois le tracé chargé (une trace GPS qui
  // remplace des lignes droites n'en est pas un, `splitDetours`).
  const listedDetours = shape ? splitDetours(detours, shape).real : EMPTY_DETOURS;

  return (
    <section className="trip-view" aria-labelledby="trip-view-title">
      <div className="trip-view-top">
        <button type="button" className="trip-view-back" onClick={onBack}>
          <span aria-hidden="true">← </span>{backLabel}
        </button>
        <div className="trip-view-heading">
          <h3
            id="trip-view-title"
            ref={titleRef}
            tabIndex={-1}
            title={`${journeyDataStatus(journey)}\nIdentifiant de la course dans le GTFS : ${journey.vehicle_label}`}
          >
            Course de {formatJourneyTime(journey.scheduled_departure_time_sec)} → {journey.direction_id}
          </h3>
        </div>
        <TripSummary journey={journey} hasStops={hasStops} />
        {hasStops ? (
          <div className="trip-view-curve">
            <p className="trip-view-curve-title" aria-hidden="true">Retard au fil des arrêts</p>
            {source === 'estimation' ? <p className="trip-view-source">{ESTIMATED_STOPS_NOTE}</p> : null}
            <DelayCurve
              stops={stops}
              drifts={drifts}
              range={range}
              highlighted={highlighted}
              pinned={pinned}
              onHover={(index) => {
                if (!pinned) showStop(index);
              }}
              onPick={(index) => pickStop(index, true)}
              onDrag={(index) => {
                setPinned(false);
                showStop(index, true);
              }}
            />
            <StopCaption stops={stops} drifts={drifts} range={range} highlighted={highlighted} />
          </div>
        ) : null}
        {/* Hors de la zone qui défile : le choix Arrêts / Carte reste visible. */}
        {hasStops ? (
          <div className="trip-view-tabs" role="tablist" aria-label="Affichage de la course">
            {([['stops', 'Arrêts'], ['map', 'Carte']] as const).map(([value, label]) => (
              <button
                key={value}
                type="button"
                role="tab"
                id={`trip-tab-${value}`}
                aria-selected={tab === value}
                aria-controls={`trip-panel-${value}`}
                className={`trip-view-tab${tab === value ? ' is-active' : ''}`}
                onClick={() => setTab(value)}
              >
                {label}
              </button>
            ))}
          </div>
        ) : null}
      </div>
      <div className="trip-view-scroll">
        {error ? <p className="status-message status-error" role="alert">{error}</p> : null}
        {!error && !data ? <p className="status-message" role="status">Chargement des arrêts…</p> : null}
        {/* Course planifiée (absente du flux ou sans temps réel) : la note du billet le dit déjà. */}
        {data && !hasStops && journey.is_observed && !hasNoEstimate(journey) ? (
          <p className="trip-view-empty">
            Aucune donnée temps réel arrêt par arrêt pour cette course.
          </p>
        ) : null}
        {hasStops ? (
          <>
            {tab === 'map' ? (
              <div id="trip-panel-map" role="tabpanel" aria-labelledby="trip-tab-map">
                <TripMap
                  shape={shape}
                  stops={stops}
                  segments={segments}
                  range={range}
                  detours={detours}
                  highlighted={highlighted}
                  pinned={pinned}
                  onHover={(index) => {
                    if (!pinned) setHighlighted(index);
                  }}
                  onPick={(index, touch) => {
                    if (touch) {
                      setPinned(false);
                      setHighlighted(index);
                    } else {
                      pickStop(index, false);
                    }
                  }}
                />
              </div>
            ) : null}
            <div id="trip-panel-stops" role="tabpanel" aria-labelledby="trip-tab-stops" hidden={tab !== 'stops'}>
            <div className="trip-stops-head" aria-hidden="true">
              <span />
              <span>Arrêt</span>
              <span>Prévu</span>
              <span>Écart</span>
            </div>
            <StopList
              stops={stops}
              source={source}
              drifts={drifts}
              segments={segments}
              range={range}
              detours={listedDetours}
              notes={headerOnlyNotes(journey, source, stops, range)}
              highlighted={highlighted}
              onHover={(index) => {
                if (!pinned) setHighlighted(index);
              }}
              onPick={(index) => pickStop(index, false)}
              onTouchSelect={(index) => {
                setPinned(false);
                setHighlighted(index);
              }}
              listRef={listRef}
            />
            </div>
            <details className="panel-disclosure trip-view-legend">
              <summary>Lire cette vue</summary>
              <TripLegend />
            </details>
          </>
        ) : null}
      </div>
    </section>
  );
}
