'use client';

import { formatLongServiceDate } from '@/lib/journeys';
import type { HourlyStat } from '@/types';
import HourTrips from './HourTrips';
import SidePanel from './SidePanel';
import SlotSummary from './SlotSummary';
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
 * récapitulatif par sens et tableau des courses, sans se fermer quand le pointeur s'éloigne.
 */
export default function TripsPanel({ lineId, serviceDate, hour, stats, onClose }: TripsPanelProps) {
  const planned = stats.reduce(
    (total, stat) => total + (Number(stat.scheduled_trip_count) || Number(stat.trip_count)), 0,
  );
  const fullyEstimated = stats.reduce((total, stat) => total + Number(stat.estimated_trip_count), 0);

  return (
    <SidePanel
      kicker={formatLongServiceDate(serviceDate)}
      title={`Ligne ${lineId} · ${String(hour).padStart(2, '0')}:00`}
      summary={`${fullyEstimated} / ${planned} courses entièrement estimées`}
      onClose={onClose}
    >
      {stats.length > 0 ? <SlotSummary stats={stats} /> : null}
      <TripStateLegend />
      <HourTrips
        lineId={lineId}
        serviceDate={serviceDate}
        hour={hour}
        directionId={stats.length === 1 ? stats[0].direction_id : undefined}
      />
    </SidePanel>
  );
}
