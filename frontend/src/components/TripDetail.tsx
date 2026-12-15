import {
  formatDuration,
  formatDurationDelta,
  formatJourneyTime,
  getDifferenceClass,
  gpsFallbackArrivalPlace,
  isGpsFallbackArrival,
  journeyDataStatus,
  measuredDeltas,
  measurementPlace,
  routeModification,
  routeModificationNote,
} from '@/lib/journeys';
import type { TripJourney } from '@/types';
import { MeasuredMark } from './TripTable';

/**
 * Détail complet d'une course : horaires prévus et estimés, arrêts de mesure, durées.
 * Titre lisible (heure de départ prévue et terminus), identifiant GTFS en petit dessous ;
 * sans aucune estimation, seule la durée prévue est affichée (les autres valeurs seraient vides).
 * V2 : une heure mesurée par la position GPS du véhicule est suivie de ◉ ; une arrivée
 * estimée d'après sa dernière position (repli GPS) n'en a pas.
 */
export default function TripDetail({ journey }: { journey: TripJourney }) {
  const hasEstimate = journey.effective_departure_time_sec !== null
    || journey.effective_arrival_time_sec !== null
    || journey.duration_delta_sec !== null
    || journey.end_delay_sec !== null;
  const measured = measuredDeltas(journey);
  const modified = routeModification(journey);
  const modificationNote = routeModificationNote(journey);
  return (
    <div className="hour-tooltip-journey">
      <div className="hour-tooltip-journey-heading">
        <strong>
          Course de {formatJourneyTime(journey.scheduled_departure_time_sec)} → {journey.direction_id}
        </strong>
        <span>{journeyDataStatus(journey)}</span>
      </div>
      <span className="hour-tooltip-journey-id" title="Identifiant de la course dans le GTFS">
        {journey.vehicle_label}
      </span>
      {!journey.is_observed ? (
        <span className="hour-tooltip-no-observations">Course absente du flux temps réel collecté.</span>
      ) : null}
      {journey.is_suspect ? (
        <span className="hour-tooltip-suspect-note">
          Heures publiées par TCL conservées telles quelles, mais avance de plus de 20 min
          impossible : sans doute l’identifiant d’une autre course du même véhicule. Course
          exclue des couleurs et des pourcentages.
        </span>
      ) : null}
      {modificationNote ? (
        <span className="hour-tooltip-route-modified-note">{modificationNote}</span>
      ) : null}
      <div className="hour-tooltip-journey-times" role="table" aria-label="Horaires prévus et estimés">
        <div className="hour-tooltip-time-header" role="row">
          <span role="columnheader">Étape</span>
          <span role="columnheader">Heure prévue</span>
          <span role="columnheader">Heure réelle</span>
        </div>
        <div className="hour-tooltip-time-row" role="row">
          <span role="rowheader">Départ</span>
          <strong role="cell">{formatJourneyTime(journey.scheduled_departure_time_sec)}</strong>
          <strong role="cell">
            {formatJourneyTime(journey.effective_departure_time_sec)}
            {measured.departure ? <MeasuredMark /> : null}
          </strong>
        </div>
        <div className="hour-tooltip-time-row" role="row">
          <span role="rowheader">Arrivée</span>
          <strong role="cell">{formatJourneyTime(journey.scheduled_arrival_time_sec)}</strong>
          <strong role="cell">
            {formatJourneyTime(journey.effective_arrival_time_sec)}
            {measured.arrival ? <MeasuredMark /> : null}
          </strong>
        </div>
      </div>
      {journey.is_observed ? (
        <span className="hour-tooltip-measurement-places">
          {[
            measured.departure
              ? (modified.start ? 'Départ mesuré par GPS au premier arrêt desservi' : 'Départ mesuré par GPS au premier arrêt')
              : measurementPlace(journey.start_delay_stop_id, journey.start_stop_id,
                'Départ estimé au premier arrêt', 'Départ estimé à un arrêt proche du départ'),
            measured.arrival
              ? (modified.end ? 'arrivée mesurée par GPS au dernier arrêt desservi' : 'arrivée mesurée par GPS au terminus')
              : isGpsFallbackArrival(journey) ? gpsFallbackArrivalPlace(journey.end_delay_lead_sec)
              : modified.end ? null : measurementPlace(journey.end_delay_stop_id, journey.end_stop_id,
                'arrivée estimée au terminus', journey.end_delay_lead_sec !== null
                  ? `arrivée estimée ${Math.round(journey.end_delay_lead_sec / 60)} min avant le terminus`
                  : 'arrivée estimée peu avant le terminus'),
          ].filter(Boolean).join(' · ') || 'Dans le flux avec l’horaire théorique seulement : aucune estimation temps réel près des terminus'}
        </span>
      ) : null}
      <div className="hour-tooltip-journey-metrics">
        <div className="hour-tooltip-metric">
          <span>{modified.start || modified.end ? 'Durée prévue (partie desservie)' : 'Durée prévue'}</span>
          <strong>{formatDuration(journey.scheduled_duration_sec)}</strong>
        </div>
        {hasEstimate ? (
        <>
        <div className="hour-tooltip-metric">
          <span>{measured.duration ? 'Durée totale mesurée' : 'Durée totale estimée'}</span>
          <strong className={`hour-tooltip-delta${getDifferenceClass(journey.duration_delta_sec)}`}>
            {formatDuration(journey.effective_duration_sec)}
          </strong>
        </div>
        <div className="hour-tooltip-metric">
          <span>Écart de durée</span>
          <strong className={`hour-tooltip-delta${getDifferenceClass(journey.duration_delta_sec)}`}>
            {formatDurationDelta(journey.duration_delta_sec)}
          </strong>
        </div>
        <div className="hour-tooltip-metric">
          <span>Écart à l’arrivée</span>
          <strong className={`hour-tooltip-delta${getDifferenceClass(journey.end_delay_sec)}`}>
            {formatDurationDelta(journey.end_delay_sec)}
          </strong>
        </div>
        </>
        ) : null}
      </div>
    </div>
  );
}
