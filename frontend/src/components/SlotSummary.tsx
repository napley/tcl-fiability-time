import { formatCompactDelta, getDifferenceClass, plannedTrips } from '@/lib/journeys';
import type { HourlyStat } from '@/types';

function DirectionName({ name }: { name: string }) {
  return (
    <span className="slot-summary-direction">
      <svg className="hour-tooltip-direction-icon" viewBox="0 0 20 20" aria-hidden="true">
        <path d="M3 10h13m-5-5 5 5-5 5" />
      </svg>
      {name}
    </span>
  );
}

/**
 * Récapitulatif d'un terminus sur un créneau : écart médian à l'arrivée, courses entièrement
 * estimées sur les courses prévues, annonces incohérentes (hors calculs). Sert d'en-tête
 * aux groupes du tableau des courses (TripTable) et de récapitulatif seul pendant leur
 * chargement (SlotSummary).
 */
export function DirectionSummary({ name, stat }: { name: string; stat?: HourlyStat }) {
  if (!stat) {
    return <div className="slot-summary-row"><DirectionName name={name} /></div>;
  }
  const planned = plannedTrips(stat);
  const suspects = Number(stat.suspect_trip_count) || 0;
  return (
    <div className="slot-summary-row">
      <DirectionName name={name} />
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
          ) : <span />}
        </>
      ) : (
        <span className="slot-summary-count slot-summary-empty">{planned} prévue(s), aucune dans le flux</span>
      )}
    </div>
  );
}

/** Récapitulatif seul, une ligne par terminus (pendant le chargement des courses). */
export default function SlotSummary({ stats }: { stats: HourlyStat[] }) {
  return (
    <div className="slot-summary">
      {stats.map((stat) => (
        <DirectionSummary key={stat.direction_id} name={stat.direction_id} stat={stat} />
      ))}
    </div>
  );
}
