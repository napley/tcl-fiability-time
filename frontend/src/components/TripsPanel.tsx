'use client';

import { useCallback, useRef } from 'react';
import { formatLongServiceDate, partialColorNote } from '@/lib/journeys';
import type { HourlyStat, TripJourney } from '@/types';
import HourTrips from './HourTrips';
import PanelNotices from './PanelNotices';
import SidePanel from './SidePanel';
import { TripStateLegend } from './TripTable';
import TripView, { useTripView } from './TripView';

export interface TripsPanelTarget {
  lineId: string;
  serviceDate: string;
  hour: number;
  stats: HourlyStat[];
  /** Lien partagé vers une course (`&trip=`) : panneau ouvert directement sur elle. */
  tripId?: string;
}

interface TripsPanelProps extends TripsPanelTarget {
  onClose: () => void;
}

/**
 * Panneau latéral des courses d'un créneau (clic sur une barre de la grille) :
 * récapitulatif par terminus et tableau des courses, sans se fermer quand le pointeur s'éloigne.
 * Un clic sur une course remplace ce contenu par sa vue arrêt par arrêt (TripView) ; la liste
 * reste montée, cachée, pour revenir à la même position.
 */
export default function TripsPanel({ lineId, serviceDate, hour, stats, tripId, onClose }: TripsPanelProps) {
  const panelRef = useRef<HTMLElement>(null);
  const { opened, open, back, discard, forgetLink } = useTripView(serviceDate, panelRef);
  const close = useCallback(() => {
    discard();
    onClose();
  }, [discard, onClose]);
  const openTrip = useCallback(
    (journey: TripJourney, fromLink = false) => open(journey, hour, fromLink),
    [open, hour],
  );
  const planned = stats.reduce(
    (total, stat) => total + (Number(stat.scheduled_trip_count) || Number(stat.trip_count)), 0,
  );
  const fullyEstimated = stats.reduce((total, stat) => total + Number(stat.estimated_trip_count), 0);
  const partialNote = partialColorNote(stats);
  const hourLabel = String(hour).padStart(2, '0');

  return (
    <SidePanel
      kicker={formatLongServiceDate(serviceDate)}
      title={`Ligne ${lineId} · ${hourLabel}:00`}
      summary={`${fullyEstimated} / ${planned} courses suivies (départ et arrivée connus)`}
      onClose={close}
      onBack={opened ? back : undefined}
      panelRef={panelRef}
    >
      <div className="trips-panel-list" hidden={opened !== null}>
        {partialNote ? (
          <span className="hour-tooltip-partial-note">{partialNote} Couleur peu fiable.</span>
        ) : null}
        <PanelNotices stats={stats} scope="ce créneau" />
        <TripStateLegend />
        <HourTrips
          lineId={lineId}
          serviceDate={serviceDate}
          hour={hour}
          directionId={stats.length === 1 ? stats[0].direction_id : undefined}
          stats={stats}
          onOpenTrip={openTrip}
          linkedTripId={tripId}
          onLinkedTripMissing={forgetLink}
        />
      </div>
      {opened ? (
        <TripView
          key={opened.journey.trip_id}
          lineId={lineId}
          serviceDate={serviceDate}
          journey={opened.journey}
          backLabel={`Courses de ${hourLabel} h`}
          onBack={back}
        />
      ) : null}
    </SidePanel>
  );
}
