'use client';

import {
  STATUS_COLORS,
  worstStatus,
} from '@/lib/delays';
import { partialColorNote, plannedTrips } from '@/lib/journeys';
import type { HourlyStat } from '@/types';
import AlertBadge from './AlertBadge';
import CollectionGapBadge from './CollectionGapBadge';
import type { TripsPanelTarget } from './TripsPanel';

interface HourlyBarProps {
  lineId: string;
  serviceDate: string;
  hour: number;
  stats: HourlyStat[];
  maxTrips: number;
  /** Popovers des badges ⏸️ et ⚠️ (désactivés quand un panneau ou un menu est ouvert). */
  tooltipsEnabled: boolean;
  /** Ouvre le panneau latéral des courses du créneau (état tenu par Dashboard). */
  onOpenTrips?: (target: TripsPanelTarget) => void;
  /** Barre de la période de comparaison : plus pâle et plus fine, sous celle de la date affichée. */
  compared?: boolean;
}

/**
 * Barre d'un créneau horaire : survol mis en évidence (CSS), clic, toucher ou Entrée
 * pour ouvrir le panneau des courses. Pas de popover : le panneau porte le détail.
 */
export default function HourlyBar({
  lineId, serviceDate, hour, stats, maxTrips, tooltipsEnabled, onOpenTrips, compared = false,
}: HourlyBarProps) {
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
  const slotStatus = worstStatus(stats.map((stat) => stat.arrival_status_color));
  // Courses entièrement estimées (départ et arrivée, donc durée) sur les courses prévues.
  const plannedCount = stats.reduce((total, stat) => total + plannedTrips(stat), 0);
  const fullyEstimatedCount = stats.reduce(
    (total, stat) => total + Number(stat.estimated_trip_count),
    0,
  );
  // Couleur fondée sur peu d'arrivées estimées : affichée, mais hachurée.
  const partialNote = partialColorNote(stats);
  const canOpen = Boolean(onOpenTrips) && hasJourneyDetails;

  return (
    <div
      className={`hour-profile${!hasObservations && scheduledTripCount > 0 ? ' hour-profile-scheduled-only' : ''}${compared ? ' is-compared' : ''}`}
    >
      <span className="bar-track">
        <button
          type="button"
          className={`bar-fill trip-count${partialNote ? ' is-partial' : ''}`}
          aria-label={(compared ? `Comparaison, ${serviceDate.split('-').reverse().join('/')} : ` : '')
            + (hasObservations
            ? `${fullyEstimatedCount} course(s) entièrement estimée(s) sur ${plannedCount} prévue(s), `
              + `${partialNote ? `${partialNote} ` : ''}`
            : `${scheduledTripCount} départ(s) planifié(s), `)
            + (canOpen ? 'ouvrir le panneau des courses' : 'aucune course à détailler')}
          aria-haspopup={canOpen ? 'dialog' : undefined}
          disabled={!canOpen}
          onClick={() => {
            if (canOpen) onOpenTrips?.({ lineId, serviceDate, hour, stats });
          }}
          style={{
            width: `${width}%`,
            backgroundColor: STATUS_COLORS[slotStatus],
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
  );
}
