import { formatCompactDelta, getDifferenceClass, plannedTrips } from '@/lib/journeys';
import { observedTrips } from '@/lib/observedTrips';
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
 * Récapitulatif d'un terminus sur un créneau, sur deux lignes : le terminus, puis chaque
 * valeur précédée de son intitulé (écart médian à l'arrivée, courses suivies en temps réel
 * sur les courses prévues, trajets modifiés, annonces incohérentes écartées des calculs). Sert d'en-tête aux
 * groupes du tableau des courses (TripTable) et de récapitulatif seul pendant leur
 * chargement (SlotSummary).
 */
export function DirectionSummary({ name, stat }: { name: string; stat?: HourlyStat }) {
  if (!stat) {
    return <div className="slot-summary-row"><DirectionName name={name} /></div>;
  }
  const planned = plannedTrips(stat);
  const suspects = Number(stat.suspect_trip_count) || 0;
  const modified = Number(stat.modified_trip_count) || 0;
  return (
    <div className="slot-summary-row">
      <DirectionName name={name} />
      <div className="slot-summary-metrics">
        {observedTrips(stat) > 0 ? (
          <>
            <span className="slot-summary-metric" title="Écart médian estimé à l’arrivée, par rapport à l’horaire prévu">
              <span className="slot-summary-label">Arrivée (médiane)</span>
              <strong
                className={`slot-summary-delay hour-tooltip-delta${getDifferenceClass(stat.median_end_delay_sec)}`}
              >
                {stat.median_end_delay_sec === null ? '—' : `${formatCompactDelta(stat.median_end_delay_sec)} min`}
              </strong>
            </span>
            <span
              className="slot-summary-metric"
              title={`Départ et arrivée mesurés par GPS ou estimés en temps réel, sur ${planned} course(s) prévue(s) ; `
                + `${stat.arrival_estimated_trip_count} arrivée(s) estimée(s), `
                + `${observedTrips(stat)} course(s) avec du temps réel`}
            >
              <span className="slot-summary-label">Suivies</span>
              <strong>{stat.estimated_trip_count} sur {planned}</strong>
            </span>
            {modified > 0 ? (
              <span
                className="slot-summary-modified"
                title="Demi-tour avant le terminus ou départ en cours de route, d’après la position du bus"
              >
                ↺ {modified} trajet{modified > 1 ? 's' : ''} modifié{modified > 1 ? 's' : ''}
              </span>
            ) : null}
            {suspects > 0 ? (
              <span className="slot-summary-suspect" title="Annonces incohérentes du flux, exclues des calculs">
                ⚠ {suspects} annonce{suspects > 1 ? 's' : ''} écartée{suspects > 1 ? 's' : ''}
              </span>
            ) : null}
          </>
        ) : (
          <span className="slot-summary-empty">{planned} prévue(s), toutes planifiées</span>
        )}
      </div>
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
