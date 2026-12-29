'use client';

import { useLayoutEffect, useRef, useState, type CSSProperties } from 'react';
import {
  STATUS_COLORS,
  worstStatus,
} from '@/lib/delays';
import { partialColorNote, plannedTrips } from '@/lib/journeys';
import { observedTrips } from '@/lib/observedTrips';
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
  /** Alertes actives toute la journée, signalées dans l'en-tête du jour : pas répétées ici. */
  dayAlertKeys?: ReadonlySet<string>;
}

/** Largeur minimale d'une barre : assez pour que sa couleur (le retard) reste visible. */
const MIN_BAR_PX = 4;
/**
 * Marge minimale autour du nombre écrit dans la barre : faible, un « 1 » reste lisible
 * dans une barre à peine plus large que lui (constaté sur les barres de comparaison).
 */
const LABEL_INSIDE_PADDING_PX = 2;

/**
 * Barre d'un créneau horaire : survol mis en évidence (CSS), clic, toucher ou Entrée
 * pour ouvrir le panneau des courses. Pas de popover : le panneau porte le détail.
 *
 * Largeur strictement proportionnelle au volume du créneau ; le nombre est écrit dans
 * la barre s'il y tient, sinon juste à droite. Toute la ligne du créneau est cliquable,
 * pour qu'une barre fine reste facile à atteindre.
 */
export default function HourlyBar({
  lineId, serviceDate, hour, stats, maxTrips, tooltipsEnabled, onOpenTrips, compared = false,
  dayAlertKeys,
}: HourlyBarProps) {
  const tripCount = stats.reduce((total, stat) => total + observedTrips(stat), 0);
  const scheduledTripCount = stats.reduce(
    (total, stat) => total + Number(stat.scheduled_trip_count),
    0,
  );
  const hasObservations = tripCount > 0;
  const hasJourneyDetails = hasObservations || scheduledTripCount > 0;
  // Volume du créneau : départs prévus, ou courses observées si elles sont plus nombreuses
  // (courses hors GTFS, ou sans horaire théorique rapproché).
  const tripVolume = Math.max(scheduledTripCount, tripCount);
  const width = maxTrips > 0 ? (tripVolume / maxTrips) * 100 : 0;
  const trackRef = useRef<HTMLButtonElement>(null);
  const labelRef = useRef<HTMLSpanElement>(null);
  const [labelInside, setLabelInside] = useState(true);

  // Le nombre tient-il dans la barre ? Dépend de la largeur de la colonne : recalculé
  // quand elle change (fenêtre, comparaison, nombre de jours).
  useLayoutEffect(() => {
    const track = trackRef.current;
    const label = labelRef.current;
    if (!track || !label) return undefined;
    const update = () => {
      const barPx = Math.max(MIN_BAR_PX, (track.clientWidth * width) / 100);
      setLabelInside(label.offsetWidth + LABEL_INSIDE_PADDING_PX <= barPx);
    };
    update();
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(update);
    observer.observe(track);
    return () => observer.disconnect();
  }, [width, tripVolume]);
  const slotStatus = worstStatus(stats.map((stat) => stat.arrival_status_color));
  // Courses suivies (départ et arrivée mesurés ou estimés, donc durée) sur les courses prévues.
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
      <button
        ref={trackRef}
        type="button"
        className="bar-track trip-count"
        aria-label={(compared ? `Comparaison, ${serviceDate.split('-').reverse().join('/')} : ` : '')
          + (hasObservations
          ? `${fullyEstimatedCount} course(s) suivie(s) (départ et arrivée connus) sur ${plannedCount} prévue(s), `
            + `${partialNote ? `${partialNote} ` : ''}`
          : `${scheduledTripCount} départ(s) planifié(s), `)
          + (canOpen ? 'ouvrir le panneau des courses' : 'aucune course à détailler')}
        aria-haspopup={canOpen ? 'dialog' : undefined}
        disabled={!canOpen}
        onClick={() => {
          if (canOpen) onOpenTrips?.({ lineId, serviceDate, hour, stats });
        }}
        style={{ '--bar-width': `max(${MIN_BAR_PX}px, ${width}%)` } as CSSProperties}
      >
        <span
          className={`bar-fill${partialNote ? ' is-partial' : ''}`}
          style={{ backgroundColor: STATUS_COLORS[slotStatus] }}
          aria-hidden="true"
        />
        <span
          ref={labelRef}
          className={`bar-label${labelInside ? '' : ' is-outside'}${partialNote ? ' is-partial' : ''}`}
          aria-hidden="true"
        >
          {new Intl.NumberFormat('fr-FR').format(tripVolume)}
        </span>
      </button>
      <div className="hour-profile-indicators">
        <CollectionGapBadge stats={stats} tooltipsEnabled={tooltipsEnabled} />
        <AlertBadge stats={stats} tooltipsEnabled={tooltipsEnabled} excludeKeys={dayAlertKeys} />
      </div>
    </div>
  );
}
