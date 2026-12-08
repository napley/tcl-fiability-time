'use client';

import { formatLongServiceDate, partialColorNote } from '@/lib/journeys';
import type { HourlyStat } from '@/types';
import HourTrips from './HourTrips';
import PanelNotices from './PanelNotices';
import SidePanel from './SidePanel';
import { TripStateLegend } from './TripTable';

export interface TripsPanelTarget {
  lineId: string;
  serviceDate: string;
  hour: number;
  stats: HourlyStat[];
}

interface TripsPanelProps extends TripsPanelTarget {
  onClose: () => void;
}

/**
 * Panneau latéral des courses d'un créneau (clic sur une barre de la grille) :
 * récapitulatif par terminus et tableau des courses, sans se fermer quand le pointeur s'éloigne.
 */
export default function TripsPanel({ lineId, serviceDate, hour, stats, onClose }: TripsPanelProps) {
  const planned = stats.reduce(
    (total, stat) => total + (Number(stat.scheduled_trip_count) || Number(stat.trip_count)), 0,
  );
  const fullyEstimated = stats.reduce((total, stat) => total + Number(stat.estimated_trip_count), 0);
  const partialNote = partialColorNote(stats);

  return (
    <SidePanel
      kicker={formatLongServiceDate(serviceDate)}
      title={`Ligne ${lineId} · ${String(hour).padStart(2, '0')}:00`}
      summary={`${fullyEstimated} / ${planned} courses suivies (départ et arrivée connus)`}
      onClose={onClose}
    >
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
      />
    </SidePanel>
  );
}
