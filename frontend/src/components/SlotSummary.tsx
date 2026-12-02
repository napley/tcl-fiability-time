import { formatCompactDelta, getDifferenceClass, plannedTrips } from '@/lib/journeys';
import type { HourlyStat } from '@/types';

/**
 * Récapitulatif d'un créneau, une ligne par sens : écart médian à l'arrivée, courses
 * entièrement estimées sur les courses prévues, annonces incohérentes (hors calculs).
 * Partagé par le popover d'un créneau et le panneau des courses.
 */
export default function SlotSummary({ stats }: { stats: HourlyStat[] }) {
  return (
    <ul className="slot-summary">
      {stats.map((stat) => {
        const planned = plannedTrips(stat);
        const suspects = Number(stat.suspect_trip_count) || 0;
        return (
          <li key={stat.direction_id}>
            <span className="slot-summary-direction">
              <svg className="hour-tooltip-direction-icon" viewBox="0 0 20 20" aria-hidden="true">
                <path d="M3 10h13m-5-5 5 5-5 5" />
              </svg>
              {stat.direction_id}
            </span>
            {Number(stat.trip_count) > 0 ? (
              <>
                <strong
                  className={`slot-summary-delay hour-tooltip-delta${getDifferenceClass(stat.median_end_delay_sec)}`}
                  title="Écart médian estimé à l’arrivée"
                >
                  {stat.median_end_delay_sec === null ? '—' : `${formatCompactDelta(stat.median_end_delay_sec)} min`}
                </strong>
                <span
                  className="slot-summary-count"
                  title={`Départ et arrivée estimés, sur ${planned} course(s) prévue(s) ; `
                    + `${stat.arrival_estimated_trip_count} arrivée(s) estimée(s), `
                    + `${stat.trip_count} course(s) vue(s) dans le flux`}
                >
                  {stat.estimated_trip_count} / {planned} estimées
                </span>
                {suspects > 0 ? (
                  <span className="slot-summary-suspect" title="Annonces incohérentes, hors calculs">
                    ⚠ {suspects}
                  </span>
                ) : null}
              </>
            ) : (
              <span className="slot-summary-count">{planned} prévue(s), aucune dans le flux</span>
            )}
          </li>
        );
      })}
    </ul>
  );
}
