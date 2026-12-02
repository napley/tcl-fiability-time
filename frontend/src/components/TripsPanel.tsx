'use client';

import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { fetchTrips, JOURNEY_DATA_LABELS, type JourneyDataKind } from '@/lib/journeys';
import type { HourlyStat, TripJourney } from '@/types';
import SlotSummary from './SlotSummary';
import TripTable, { TripStateIcon } from './TripTable';

export interface TripsPanelTarget {
  lineId: string;
  serviceDate: string;
  hour: number;
  stats: HourlyStat[];
}

interface TripsPanelProps extends TripsPanelTarget {
  onClose: () => void;
}

const LEGEND_KINDS: JourneyDataKind[] = ['complete', 'start-only', 'end-only', 'theoretical', 'missing', 'suspect'];

function formatServiceDate(value: string): string {
  const serviceDate = new Date(`${value.slice(0, 10)}T12:00:00`);
  if (!Number.isFinite(serviceDate.getTime())) return value;
  return new Intl.DateTimeFormat('fr-FR', { weekday: 'long', day: 'numeric', month: 'long' }).format(serviceDate);
}

/**
 * Panneau latéral des courses d'un créneau : même tableau que le popover, sans se fermer
 * quand le pointeur s'éloigne, avec défilement confortable. Fermeture : bouton, Échap ou
 * clic sur le fond.
 */
export default function TripsPanel({ lineId, serviceDate, hour, stats, onClose }: TripsPanelProps) {
  const closeButtonRef = useRef<HTMLButtonElement>(null);
  const [journeys, setJourneys] = useState<TripJourney[] | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    // Panneau recréé à chaque créneau (key dans Dashboard) : état initial vide.
    const controller = new AbortController();
    fetchTrips({ lineId, serviceDate, hour }, controller.signal)
      .then(setJourneys)
      .catch((loadError: unknown) => {
        if (!controller.signal.aborted) {
          setError(loadError instanceof Error ? loadError.message : 'Erreur de chargement des courses.');
        }
      });
    return () => controller.abort();
  }, [lineId, serviceDate, hour]);

  useEffect(() => {
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    closeButtonRef.current?.focus();
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', closeOnEscape);
    return () => {
      document.removeEventListener('keydown', closeOnEscape);
      previousFocus?.focus();
    };
  }, [onClose]);

  const planned = stats.reduce(
    (total, stat) => total + (Number(stat.scheduled_trip_count) || Number(stat.trip_count)), 0,
  );
  const fullyEstimated = stats.reduce((total, stat) => total + Number(stat.estimated_trip_count), 0);
  const title = `Ligne ${lineId} · ${String(hour).padStart(2, '0')}:00`;

  if (typeof document === 'undefined') return null;
  return createPortal(
    <div className="trips-panel-backdrop" onClick={onClose}>
      <aside
        className="trips-panel"
        role="dialog"
        aria-modal="true"
        aria-label={`${title}, ${formatServiceDate(serviceDate)}`}
        onClick={(event) => event.stopPropagation()}
      >
        <header className="trips-panel-header">
          <div>
            <span className="hour-tooltip-kicker">{formatServiceDate(serviceDate)}</span>
            <h2>{title}</h2>
            <span className="trips-panel-summary">
              {fullyEstimated} / {planned} courses entièrement estimées
            </span>
          </div>
          <button ref={closeButtonRef} type="button" className="trips-panel-close" onClick={onClose}>
            Fermer
          </button>
        </header>
        {stats.length > 0 ? <SlotSummary stats={stats} /> : null}
        <ul className="trips-panel-legend" aria-label="État des données">
          {LEGEND_KINDS.map((kind) => (
            <li key={kind}>
              <TripStateIcon kind={kind} /> {JOURNEY_DATA_LABELS[kind]}
            </li>
          ))}
        </ul>
        <p className="trips-panel-note">
          Écarts en minutes par rapport à l’horaire prévu, d’après les dernières annonces temps réel
          de TCL ; ce ne sont pas des mesures. Cliquez une course pour son détail.
        </p>
        {error ? <p className="status-message status-error" role="alert">{error}</p> : null}
        {!journeys && !error ? <p className="status-message" role="status">Chargement des courses…</p> : null}
        {journeys && journeys.length === 0 ? <p className="status-message">Aucune course pour ce créneau.</p> : null}
        {journeys && journeys.length > 0 ? <TripTable journeys={journeys} /> : null}
      </aside>
    </div>,
    document.body,
  );
}
