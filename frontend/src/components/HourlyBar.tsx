'use client';

import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  PARTIAL_ARRIVAL_COVERAGE,
  STATUS_COLORS,
  STATUS_RANK,
} from '@/lib/delays';
import { fetchTrips, formatDurationDelta, getDifferenceClass } from '@/lib/journeys';
import type { HourlyStat, TripJourney } from '@/types';
import AlertBadge from './AlertBadge';
import CollectionGapBadge from './CollectionGapBadge';
import TripTable from './TripTable';
import type { TripsPanelTarget } from './TripsPanel';

interface HourlyBarProps {
  lineId: string;
  serviceDate: string;
  hour: number;
  stats: HourlyStat[];
  maxTrips: number;
  tooltipsEnabled: boolean;
  /** Ouvre le panneau latéral des courses du créneau (état tenu par Dashboard). */
  onOpenTrips?: (target: TripsPanelTarget) => void;
}

/** Courses prévues (GTFS), ou vues dans le flux s'il n'y a pas d'horaire rapproché. */
function plannedTrips(stat: HourlyStat): number {
  const scheduled = Number(stat.scheduled_trip_count);
  return scheduled > 0 ? scheduled : Number(stat.trip_count);
}

function formatCount(value: number): string {
  return new Intl.NumberFormat('fr-FR').format(value);
}

interface JourneyState {
  key: string;
  journeys?: TripJourney[];
  error?: string;
  loading: boolean;
}

interface TooltipPosition {
  left: number;
  top: number;
}

export default function HourlyBar({
  lineId, serviceDate, hour, stats, maxTrips, tooltipsEnabled, onOpenTrips,
}: HourlyBarProps) {
  const tooltipId = useId();
  const triggerRef = useRef<HTMLButtonElement>(null);
  const tooltipRef = useRef<HTMLDivElement>(null);
  const closeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const requestKey = `${lineId}:${serviceDate}:${hour}`;
  const [journeyState, setJourneyState] = useState<JourneyState | null>(null);
  const [tooltipOpen, setTooltipOpen] = useState(false);
  const [tooltipPosition, setTooltipPosition] = useState<TooltipPosition | null>(null);
  const currentRequest = useRef<{ key: string; controller: AbortController } | null>(null);
  const tripCount = stats.reduce((total, stat) => total + Number(stat.trip_count), 0);
  const scheduledTripCount = stats.reduce(
    (total, stat) => total + Number(stat.scheduled_trip_count),
    0,
  );
  const hasObservations = tripCount > 0;
  const hasJourneyDetails = hasObservations || scheduledTripCount > 0;
  // Volume du créneau : départs prévus, ou courses observées si elles sont plus nombreuses
  // (courses hors GTFS, ou sans horaire théorique rapproché).
  const tripVolume = Math.max(scheduledTripCount, tripCount);
  const width = maxTrips > 0 ? Math.max(2, (tripVolume / maxTrips) * 100) : 0;
  const worstStatus = stats.reduce(
    (worst, stat) => STATUS_RANK[stat.arrival_status_color] > STATUS_RANK[worst]
      ? stat.arrival_status_color
      : worst,
    stats[0]?.arrival_status_color ?? 'vert',
  );
  const arrivalEstimatedCount = stats.reduce(
    (total, stat) => total + Number(stat.arrival_estimated_trip_count),
    0,
  );
  // Courses entièrement estimées (départ et arrivée, donc durée) sur les courses prévues.
  const plannedCount = stats.reduce((total, stat) => total + plannedTrips(stat), 0);
  const fullyEstimatedCount = stats.reduce(
    (total, stat) => total + Number(stat.estimated_trip_count),
    0,
  );
  // Couleur fondée sur peu d'arrivées estimées : affichée, mais hachurée.
  const partialColor = arrivalEstimatedCount > 0
    && arrivalEstimatedCount < plannedCount * PARTIAL_ARRIVAL_COVERAGE;
  const partialColorNote = `Couleur fondée sur ${arrivalEstimatedCount} arrivée(s) estimée(s) `
    + `sur ${plannedCount} course(s) prévue(s).`;
  const tooltipVisible = tooltipOpen && tooltipsEnabled;

  useEffect(() => {
    currentRequest.current?.controller.abort();
    currentRequest.current = null;

    return () => currentRequest.current?.controller.abort();
  }, [requestKey]);

  function loadJourneys() {
    if (journeyState?.key === requestKey && (journeyState.loading || journeyState.journeys || journeyState.error)) {
      return;
    }
    if (currentRequest.current?.key === requestKey) {
      return;
    }

    currentRequest.current?.controller.abort();
    const controller = new AbortController();
    currentRequest.current = { key: requestKey, controller };
    setJourneyState({ key: requestKey, loading: true });

    void fetchTrips(
      { lineId, serviceDate, hour, directionId: stats.length === 1 ? stats[0].direction_id : undefined },
      controller.signal,
    )
      .then((data) => {
        setJourneyState({ key: requestKey, journeys: data, loading: false });
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted) {
          setJourneyState({
            key: requestKey,
            error: error instanceof Error ? error.message : 'Erreur de chargement des courses.',
            loading: false,
          });
        }
      })
      .finally(() => {
        if (currentRequest.current?.controller === controller) {
          currentRequest.current = null;
        }
      });
  }

  const currentJourneyState = journeyState?.key === requestKey ? journeyState : null;
  const journeys = currentJourneyState?.journeys ?? [];

  function cancelClose() {
    if (closeTimer.current !== null) {
      clearTimeout(closeTimer.current);
      closeTimer.current = null;
    }
  }

  function scheduleClose() {
    cancelClose();
    closeTimer.current = setTimeout(() => {
      setTooltipOpen(false);
      closeTimer.current = null;
    }, 140);
  }

  function openTooltip() {
    if (!tooltipsEnabled) return;
    cancelClose();
    setTooltipOpen(true);
    if (hasJourneyDetails) {
      loadJourneys();
    }
  }

  useEffect(() => () => cancelClose(), []);

  useLayoutEffect(() => {
    if (!tooltipVisible) return;

    const updatePosition = () => {
      const profile = triggerRef.current;
      const tooltip = tooltipRef.current;
      if (!profile || !tooltip) return;

      const anchor = profile.getBoundingClientRect();
      const bounds = tooltip.getBoundingClientRect();
      const margin = 12;
      const gap = 8;
      const maxLeft = Math.max(margin, window.innerWidth - bounds.width - margin);
      const left = Math.min(maxLeft, Math.max(margin, anchor.right - bounds.width));
      const spaceAbove = anchor.top - margin;
      const spaceBelow = window.innerHeight - anchor.bottom - margin;
      let top: number;

      if (spaceAbove >= bounds.height + gap) {
        top = anchor.top - bounds.height - gap;
      } else if (spaceBelow >= bounds.height + gap) {
        top = anchor.bottom + gap;
      } else if (spaceAbove >= spaceBelow) {
        top = anchor.top - bounds.height - gap;
      } else {
        top = anchor.bottom + gap;
      }

      top = Math.max(margin, Math.min(top, window.innerHeight - bounds.height - margin));
      setTooltipPosition({ left, top });
    };

    updatePosition();
    window.addEventListener('resize', updatePosition);
    window.addEventListener('scroll', updatePosition, true);
    return () => {
      window.removeEventListener('resize', updatePosition);
      window.removeEventListener('scroll', updatePosition, true);
    };
  }, [tooltipVisible, currentJourneyState]);

  return (
    <>
      <div
        className={`hour-profile${!hasObservations && scheduledTripCount > 0 ? ' hour-profile-scheduled-only' : ''}`}
      >
        <span className="bar-track">
          <button
            ref={triggerRef}
            type="button"
            className={`bar-fill trip-count${partialColor ? ' is-partial' : ''}`}
            aria-label={hasObservations
              ? `${fullyEstimatedCount} course(s) entièrement estimée(s) sur ${plannedCount} prévue(s), `
                + `${partialColor ? `${partialColorNote} ` : ''}afficher les détails du créneau`
              : `${scheduledTripCount} départ(s) planifié(s), afficher les détails du créneau`}
            aria-describedby={tooltipVisible ? tooltipId : undefined}
            aria-expanded={tooltipVisible}
            onMouseEnter={openTooltip}
            onMouseLeave={scheduleClose}
            onFocus={openTooltip}
            onBlur={scheduleClose}
            onClick={openTooltip}
            onKeyDown={(event) => {
              if (event.key === 'Escape') setTooltipOpen(false);
            }}
            style={{
              width: `${width}%`,
              backgroundColor: STATUS_COLORS[worstStatus],
            }}
          >
            {new Intl.NumberFormat('fr-FR').format(tripVolume)}
          </button>
        </span>
        <div className="hour-profile-indicators">
          <CollectionGapBadge stats={stats} tooltipsEnabled={tooltipsEnabled} />
          <AlertBadge stats={stats} tooltipsEnabled={tooltipsEnabled} />
        </div>
      </div>
      {tooltipVisible && typeof document !== 'undefined' ? createPortal(
        <div
          ref={tooltipRef}
          id={tooltipId}
          className="hour-tooltip"
          role="tooltip"
          style={tooltipPosition
            ? { left: `${tooltipPosition.left}px`, top: `${tooltipPosition.top}px` }
            : { left: '-10000px', top: '-10000px', visibility: 'hidden' }}
          onMouseEnter={cancelClose}
          onMouseLeave={scheduleClose}
        >
        <div className="hour-tooltip-heading">
          <div>
            <span className="hour-tooltip-kicker">Détail du créneau</span>
            <strong>{String(stats[0].hour_slot).padStart(2, '0')}:00</strong>
          </div>
          <span className="hour-tooltip-total">{hasObservations
            ? `${formatCount(fullyEstimatedCount)} / ${formatCount(plannedCount)} courses entièrement estimées`
            : `${formatCount(scheduledTripCount)} départ(s) planifié(s)`}
          </span>
        </div>
        {partialColor ? (
          <span className="hour-tooltip-partial-note">{partialColorNote} Couleur peu fiable.</span>
        ) : null}
        <div className="hour-tooltip-directions">
          {stats.map((stat) => (
            <section className="hour-tooltip-direction-card" key={stat.direction_id}>
              <div className="hour-tooltip-direction">
                <span className="hour-tooltip-direction-name">
                  <svg className="hour-tooltip-direction-icon" viewBox="0 0 20 20" aria-hidden="true">
                    <path d="M3 10h13m-5-5 5 5-5 5" />
                  </svg>
                  <strong>{stat.direction_id}</strong>
                </span>
                <span
                  className="hour-tooltip-direction-count"
                  title="Courses dont le départ et l’arrivée sont estimés, sur les courses prévues"
                >
                  {`${formatCount(Number(stat.estimated_trip_count))} / ${formatCount(plannedTrips(stat))} entièrement estimées`}
                </span>
              </div>
              {stat.trip_count > 0 ? (
                <div className="hour-tooltip-metrics">
                  <div className="hour-tooltip-metric">
                    <span>Écart médian estimé à l’arrivée</span>
                    <strong className={`hour-tooltip-delta${getDifferenceClass(stat.median_end_delay_sec)}`}>
                      {formatDurationDelta(stat.median_end_delay_sec)}
                    </strong>
                  </div>
                  <div className="hour-tooltip-metric">
                    <span>Arrivées estimées</span>
                    <strong>{stat.arrival_estimated_trip_count} / {plannedTrips(stat)}</strong>
                  </div>
                  <div className="hour-tooltip-metric">
                    <span>Vues dans le flux</span>
                    <strong>{stat.trip_count} / {plannedTrips(stat)}</strong>
                  </div>
                  {Number(stat.suspect_trip_count) > 0 ? (
                    <div className="hour-tooltip-metric is-suspect">
                      <span>Annonces incohérentes</span>
                      <strong>{stat.suspect_trip_count} (hors calculs)</strong>
                    </div>
                  ) : null}
                </div>
              ) : (
                <span className="hour-tooltip-no-observations">Aucune course de ce créneau dans le flux collecté.</span>
              )}
            </section>
          ))}
        </div>
        {hasJourneyDetails ? (
          <div className="hour-tooltip-journeys">
            <div className="hour-tooltip-journeys-heading">
              <strong className="hour-tooltip-section-title">Courses du créneau</strong>
              {onOpenTrips ? (
                <button
                  type="button"
                  className="hour-tooltip-open-panel"
                  onClick={() => {
                    setTooltipOpen(false);
                    onOpenTrips({ lineId, serviceDate, hour, stats });
                  }}
                >
                  Ouvrir dans un panneau
                </button>
              ) : null}
            </div>
            {hasObservations ? (
              <span className="hour-tooltip-duration-note">
                Écarts en minutes, d’après les dernières annonces temps réel de TCL (estimations,
                pas des mesures). État au survol de la pastille ; cliquez une course pour son détail.
              </span>
            ) : null}
            {currentJourneyState?.loading ? <span>Chargement des courses…</span> : null}
            {currentJourneyState?.error ? <span>{currentJourneyState.error}</span> : null}
            {currentJourneyState && !currentJourneyState.loading && !currentJourneyState.error
              && currentJourneyState.journeys?.length === 0 ? (
                <span>Aucun détail de course disponible pour ce créneau.</span>
              ) : null}
            {journeys.length > 0 ? <TripTable journeys={journeys} /> : null}
          </div>
        ) : (
          <div className="hour-tooltip-journeys">
            <strong className="hour-tooltip-section-title">Horaire théorique</strong>
            <span className="hour-tooltip-duration-note">
              {scheduledTripCount} départ(s) planifié(s); aucune observation collectée.
            </span>
          </div>
        )}
        </div>,
        document.body,
      ) : null}
    </>
  );
}