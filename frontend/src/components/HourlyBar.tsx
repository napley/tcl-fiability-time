'use client';

import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import type { HourlyStat, TripJourney } from '@/types';
import AlertBadge from './AlertBadge';

const STATUS_COLORS: Record<HourlyStat['status_color'], string> = {
  bleu: '#3b82f6',
  vert: '#22c55e',
  orange: '#f97316',
  rouge: '#ef4444',
  indisponible: '#94a3b8',
};

interface HourlyBarProps {
  lineId: string;
  serviceDate: string;
  hour: number;
  stats: HourlyStat[];
  maxTrips: number;
}

const STATUS_RANK: Record<HourlyStat['status_color'], number> = {
  indisponible: -1,
  bleu: 0,
  vert: 1,
  orange: 2,
  rouge: 3,
};

function formatDuration(seconds: number | null): string {
  return seconds === null
    ? 'indisponible'
    : `${new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 1 }).format(seconds / 60)} min`;
}

function formatDurationDelta(seconds: number | null): string {
  if (seconds === null) {
    return 'non estimé';
  }

  const sign = seconds > 0 ? '+' : seconds < 0 ? '−' : '';
  return `${sign}${new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 1 }).format(Math.abs(seconds) / 60)} min`;
}

function getJourneyDeltaClass(seconds: number | null): string {
  if (seconds === null) return '';
  if (seconds < -300) return ' is-early';
  if (seconds <= 300) return ' is-on-time';
  if (seconds <= 900) return ' is-delayed';
  return ' is-late';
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

function formatJourneyTime(seconds: number | null): string {
  if (seconds === null) {
    return '—';
  }

  const totalMinutes = Math.round(seconds / 60);
  const dayOffset = Math.floor(totalMinutes / (24 * 60));
  const minutesInDay = ((totalMinutes % (24 * 60)) + (24 * 60)) % (24 * 60);
  const hours = Math.floor(minutesInDay / 60);
  const minutes = minutesInDay % 60;
  const time = `${String(hours).padStart(2, '0')}:${String(minutes).padStart(2, '0')}`;
  return dayOffset === 0 ? time : `J${dayOffset > 0 ? '+' : ''}${dayOffset} ${time}`;
}

export default function HourlyBar({ lineId, serviceDate, hour, stats, maxTrips }: HourlyBarProps) {
  const tooltipId = useId();
  const profileRef = useRef<HTMLDivElement>(null);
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
  const displayedTripCount = tripCount > 0 ? tripCount : scheduledTripCount;
  const width = maxTrips > 0 ? Math.max(2, (displayedTripCount / maxTrips) * 100) : 0;
  const worstStatus = stats.reduce(
    (worst, stat) => STATUS_RANK[stat.status_color] > STATUS_RANK[worst] ? stat.status_color : worst,
    stats[0]?.status_color ?? 'vert',
  );
  const alerts = [...new Map(
    stats.flatMap((stat) => stat.alerts ?? []).map((alert) => [alert.alert_id, alert]),
  ).values()];
  const fallbackAlertLabels = [...new Set(
    stats
      .filter((stat) => stat.has_alert && stat.alert_label && (stat.alerts?.length ?? 0) === 0)
      .map((stat) => stat.alert_label),
  )];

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

    const query = new URLSearchParams({
      line: lineId,
      date: serviceDate.slice(0, 10),
      hour: String(hour),
    });
    if (stats.length === 1) {
      query.set('direction', stats[0].direction_id);
    }

    void fetch(`/api/trips?${query.toString()}`, { signal: controller.signal })
      .then(async (response) => {
        const data = await response.json() as TripJourney[] | { error?: string };
        if (!response.ok || !Array.isArray(data)) {
          throw new Error(!Array.isArray(data) ? data.error ?? 'Impossible de charger les courses.' : 'Réponse API invalide.');
        }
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
  const journeys = [...(currentJourneyState?.journeys ?? [])].sort((first, second) => {
    if (first.departure_time_sec === null && second.departure_time_sec !== null) return 1;
    if (first.departure_time_sec !== null && second.departure_time_sec === null) return -1;
    return (first.departure_time_sec ?? 0) - (second.departure_time_sec ?? 0)
      || first.direction_id.localeCompare(second.direction_id, 'fr')
      || first.vehicle_label.localeCompare(second.vehicle_label, 'fr');
  });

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
    cancelClose();
    setTooltipOpen(true);
    if (hasObservations) {
      loadJourneys();
    }
  }

  useEffect(() => () => cancelClose(), []);

  useLayoutEffect(() => {
    if (!tooltipOpen) return;

    const updatePosition = () => {
      const profile = profileRef.current;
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
  }, [tooltipOpen, currentJourneyState]);

  return (
    <>
      <div
        ref={profileRef}
        className={`hour-profile${!hasObservations && scheduledTripCount > 0 ? ' hour-profile-scheduled-only' : ''}`}
        tabIndex={0}
        aria-describedby={tooltipOpen ? tooltipId : undefined}
        onMouseEnter={openTooltip}
        onMouseLeave={scheduleClose}
        onFocus={openTooltip}
        onBlur={(event) => {
          if (!(event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget))) {
            scheduleClose();
          }
        }}
        onClick={openTooltip}
        onKeyDown={(event) => {
          if (event.key === 'Escape') setTooltipOpen(false);
        }}
      >
        <span
          className="bar-track"
          role="img"
          aria-label={hasObservations
            ? `${tripCount} course(s) observée(s), barre centrée proportionnelle au volume`
            : `${scheduledTripCount} départ(s) planifié(s), aucune observation collectée`}
        >
          <span
            className="bar-fill"
            style={{
              width: `${width}%`,
              backgroundColor: STATUS_COLORS[worstStatus] ?? '#94a3b8',
            }}
          />
        </span>
        <span className="trip-count">
          {new Intl.NumberFormat('fr-FR').format(displayedTripCount)}
          {!hasObservations && scheduledTripCount > 0 ? (
            <span className="scheduled-label">prévu</span>
          ) : null}
        </span>
        <AlertBadge stats={stats} />
      </div>
      {tooltipOpen && typeof document !== 'undefined' ? createPortal(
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
            ? `${new Intl.NumberFormat('fr-FR').format(tripCount)} courses observées`
            : `${new Intl.NumberFormat('fr-FR').format(scheduledTripCount)} départ(s) planifié(s)`}
          </span>
        </div>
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
                <span className="hour-tooltip-direction-count">{stat.trip_count > 0
                  ? `${new Intl.NumberFormat('fr-FR').format(Number(stat.trip_count))} observées`
                  : `${new Intl.NumberFormat('fr-FR').format(Number(stat.scheduled_trip_count))} prévues`}
                </span>
              </div>
              {stat.trip_count > 0 ? (
                <div className="hour-tooltip-metrics">
                  <div className="hour-tooltip-metric">
                    <span>Écart médian de durée complète</span>
                    <strong>{formatDurationDelta(stat.median_duration_delta_sec)}</strong>
                  </div>
                  <div className="hour-tooltip-metric">
                    <span>Courses estimées</span>
                    <strong>{stat.estimated_trip_count} / {stat.trip_count}</strong>
                  </div>
                </div>
              ) : (
                <span className="hour-tooltip-no-observations">Aucune observation collectée pour ce créneau.</span>
              )}
            </section>
          ))}
        </div>
        {hasObservations ? (
          <div className="hour-tooltip-journeys">
            <strong className="hour-tooltip-section-title">Courses détaillées</strong>
            <span className="hour-tooltip-duration-note">
              Les heures effectives sont estimées à partir des retards annoncés par TCL aux terminus; elles ne sont pas mesurées directement.
            </span>
            {currentJourneyState?.loading ? <span>Chargement des courses…</span> : null}
            {currentJourneyState?.error ? <span>{currentJourneyState.error}</span> : null}
            {currentJourneyState && !currentJourneyState.loading && !currentJourneyState.error
              && currentJourneyState.journeys?.length === 0 ? (
                <span>Aucun détail de course disponible pour ce créneau.</span>
              ) : null}
            {journeys.map((journey) => (
              <div className="hour-tooltip-journey" key={`${journey.direction_id}:${journey.trip_id}`}>
                <div className="hour-tooltip-journey-heading">
                  <strong>{journey.vehicle_label}</strong>
                </div>
                <div className="hour-tooltip-journey-direction">
                  <span>Sens</span>
                  <strong>{journey.direction_id}</strong>
                </div>
                <div className="hour-tooltip-journey-times" role="table" aria-label="Horaires prévus et estimés">
                  <div className="hour-tooltip-time-header" role="row">
                    <span role="columnheader">Moment</span>
                    <span role="columnheader">Prévu</span>
                    <span role="columnheader">Estimé</span>
                  </div>
                  <div className="hour-tooltip-time-row" role="row">
                    <span role="rowheader">Départ</span>
                    <strong role="cell">{formatJourneyTime(journey.scheduled_departure_time_sec)}</strong>
                    <strong role="cell">{formatJourneyTime(journey.effective_departure_time_sec)}</strong>
                  </div>
                  <div className="hour-tooltip-time-row" role="row">
                    <span role="rowheader">Arrivée</span>
                    <strong role="cell">{formatJourneyTime(journey.scheduled_arrival_time_sec)}</strong>
                    <strong role="cell">{formatJourneyTime(journey.effective_arrival_time_sec)}</strong>
                  </div>
                </div>
                <div className="hour-tooltip-journey-metrics">
                  <div className="hour-tooltip-metric">
                    <span>Durée prévue</span>
                    <strong>{formatDuration(journey.scheduled_duration_sec)}</strong>
                  </div>
                  <div className="hour-tooltip-metric">
                    <span>Effective estimée</span>
                    <strong>{formatDuration(journey.effective_duration_sec)}</strong>
                  </div>
                  <div className="hour-tooltip-metric">
                    <span>Écart</span>
                    <strong className={`hour-tooltip-delta${getJourneyDeltaClass(journey.duration_delta_sec)}`}>
                      {formatDurationDelta(journey.duration_delta_sec)}
                    </strong>
                  </div>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="hour-tooltip-journeys">
            <strong className="hour-tooltip-section-title">Horaire théorique</strong>
            <span className="hour-tooltip-duration-note">
              {scheduledTripCount} départ(s) planifié(s); aucune observation collectée.
            </span>
          </div>
        )}
        {alerts.length > 0 || fallbackAlertLabels.length > 0 ? (
          <div className="hour-tooltip-alerts">
            <strong className="hour-tooltip-section-title">Alertes</strong>
            {alerts.map((alert) => (
              <div className="hour-tooltip-alert" key={alert.alert_id}>
                <strong>{alert.title}</strong>
                {alert.cause || alert.severity || alert.starts_at || alert.ends_at ? (
                  <p className="hour-tooltip-alert-detail">
                    {[
                      alert.cause,
                      alert.severity,
                      alert.starts_at || alert.ends_at
                        ? `Période : ${alert.starts_at ?? 'début inconnu'} — ${alert.ends_at ?? 'fin inconnue'}`
                        : null,
                    ].filter(Boolean).join(' · ')}
                  </p>
                ) : null}
              </div>
            ))}
            {fallbackAlertLabels.map((label) => (
              <div className="hour-tooltip-alert" key={label}><strong>{label}</strong></div>
            ))}
          </div>
        ) : null}
        </div>,
        document.body,
      ) : null}
    </>
  );
}