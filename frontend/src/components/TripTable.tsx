'use client';

import { Fragment, useState } from 'react';
import {
  describeDelta,
  formatCompactDelta,
  formatCompactDuration,
  formatJourneyTime,
  getDifferenceClass,
  isGpsFallbackArrival,
  JOURNEY_DATA_LABELS,
  journeyDataKind,
  measuredDeltas,
  sortJourneys,
  type JourneyDataKind,
  routeModificationNote,
} from '@/lib/journeys';
import type { HourlyStat, TripJourney } from '@/types';
import { DirectionSummary } from './SlotSummary';
import TripDetail from './TripDetail';

/**
 * État des données d'une course, dessiné en CSS (pastille pleine, demi-pastilles,
 * cercle vide, point) : les caractères ◐ ◑ manquent dans certaines polices.
 */
export function TripStateIcon({ kind }: { kind: JourneyDataKind }) {
  return kind === 'suspect'
    ? <span className="trip-state is-suspect" aria-hidden="true">⚠</span>
    : <span className={`trip-state is-${kind}`} aria-hidden="true" />;
}

/** Écart mesuré par la position GPS du véhicule (V2), plutôt qu'estimé par le flux. */
/** Trajet modifié : demi-tour avant le terminus ou départ en cours de route (README, « Calculs »). */
export function RouteModifiedMark() {
  return <span className="trip-route-modified" aria-label="Trajet modifié">↺</span>;
}

export function MeasuredMark() {
  return (
    <>
      <span className="trip-measured" aria-hidden="true">◉</span>
      <span className="visually-hidden"> mesuré par GPS</span>
    </>
  );
}

const LEGEND_KINDS: JourneyDataKind[] = ['complete', 'start-only', 'end-only', 'theoretical', 'missing', 'suspect'];

/** Légende des états, repliée par défaut, et rappel sur la nature des écarts (panneaux). */
export function TripStateLegend() {
  return (
    <>
      <details className="panel-disclosure">
        <summary>Légende des états</summary>
        <ul className="trips-panel-legend" aria-label="État des données">
          {LEGEND_KINDS.map((kind) => (
            <li key={kind}>
              <TripStateIcon kind={kind} /> {JOURNEY_DATA_LABELS[kind]}
            </li>
          ))}
          <li><MeasuredMark /> Écart mesuré par la position GPS du véhicule</li>
          <li>
            <RouteModifiedMark /> Trajet modifié : demi-tour avant le terminus ou départ en cours de route
            (constaté par GPS) ; heures, écarts et durée portent sur la partie desservie
          </li>
        </ul>
      </details>
      <p className="trips-panel-note">
        Écarts en minutes par rapport à l’horaire prévu : <MeasuredMark /> mesurés par la position GPS
        du véhicule, sinon estimés d’après les annonces temps réel de TCL ou, à défaut pour l’arrivée,
        d’après la dernière position GPS. Cliquez une course pour son détail.
      </p>
    </>
  );
}

interface TripTableProps {
  journeys: TripJourney[];
  /** Statistiques du créneau : chaque groupe a pour en-tête le récapitulatif de son terminus. */
  stats?: HourlyStat[];
}

/**
 * Tableau compact des courses d'un créneau, une ligne par course, groupé par terminus :
 * départ et arrivée prévus, durée prévue du trajet, chacun suivi de son écart (◉ : mesuré
 * par GPS, sinon estimé ; sens en toutes lettres au survol), état des données. Une ligne
 * s'ouvre sur le détail complet (TripDetail).
 */
export default function TripTable({ journeys, stats = [] }: TripTableProps) {
  const [openTrip, setOpenTrip] = useState<string | null>(null);
  const statsByDirection = new Map(stats.map((stat) => [stat.direction_id, stat]));
  const byDirection = new Map<string, TripJourney[]>();
  // Terminus des statistiques d'abord (même ordre que la grille), puis ceux des seules courses.
  for (const stat of stats) byDirection.set(stat.direction_id, []);
  for (const journey of sortJourneys(journeys)) {
    byDirection.set(journey.direction_id, [...(byDirection.get(journey.direction_id) ?? []), journey]);
  }

  return (
    <div className="trip-table-groups">
      {[...byDirection.entries()].map(([direction, directionJourneys]) => (
        <section className="trip-table-group" key={direction}>
          <h3 className="trip-table-direction">
            <DirectionSummary name={direction} stat={statsByDirection.get(direction)} />
          </h3>
          {directionJourneys.length === 0 ? (
            <p className="trip-table-empty">Aucune course vers ce terminus.</p>
          ) : (
          <table className="trip-table" aria-label={`Courses vers ${direction}`}>
          <thead>
            <tr>
              <th scope="col">Départ<span className="trip-table-subhead">prévu · écart</span></th>
              <th scope="col">Arrivée<span className="trip-table-subhead">prévue · écart</span></th>
              <th scope="col">Trajet<span className="trip-table-subhead">prévu · écart</span></th>
              <th scope="col"><span className="visually-hidden">État des données</span></th>
            </tr>
          </thead>
          <tbody>
            {directionJourneys.map((journey) => {
              const key = `${journey.direction_id}:${journey.trip_id}`;
              const kind = journeyDataKind(journey);
              const isOpen = openTrip === key;
              const measured = measuredDeltas(journey);
              // Annonce incohérente : écarts affichés mais neutres (hors statistiques).
              const deltaClass = (seconds: number | null) => (
                kind === 'suspect' ? ' is-neutral' : getDifferenceClass(seconds)
              );
              return (
                <Fragment key={key}>
                  <tr
                    className={`trip-table-row is-${kind}${isOpen ? ' is-open' : ''}`}
                    onClick={() => setOpenTrip(isOpen ? null : key)}
                  >
                    <td>
                      <button
                        type="button"
                        className="trip-table-toggle"
                        aria-expanded={isOpen}
                        aria-label={`Course de ${formatJourneyTime(journey.scheduled_departure_time_sec)}, `
                          + `${JOURNEY_DATA_LABELS[kind]}, ${isOpen ? 'masquer' : 'afficher'} le détail`}
                        onClick={(event) => {
                          event.stopPropagation();
                          setOpenTrip(isOpen ? null : key);
                        }}
                      >
                        {formatJourneyTime(journey.scheduled_departure_time_sec)}
                      </button>
                      <span
                        className={`trip-table-delta${deltaClass(journey.start_delay_sec)}`}
                        title={describeDelta('departure', journey.start_delay_sec, kind === 'suspect', measured.departure)}
                      >
                        {formatCompactDelta(journey.start_delay_sec)}
                        {measured.departure ? <MeasuredMark /> : null}
                      </span>
                    </td>
                    <td>
                      {formatJourneyTime(journey.scheduled_arrival_time_sec)}
                      <span
                        className={`trip-table-delta${deltaClass(journey.end_delay_sec)}`}
                        title={describeDelta(
                          'arrival', journey.end_delay_sec, kind === 'suspect', measured.arrival,
                          isGpsFallbackArrival(journey),
                        )}
                      >
                        {formatCompactDelta(journey.end_delay_sec)}
                        {measured.arrival ? <MeasuredMark /> : null}
                      </span>
                    </td>
                    <td>
                      {formatCompactDuration(journey.scheduled_duration_sec)}
                      <span
                        className={`trip-table-delta${deltaClass(journey.duration_delta_sec)}`}
                        title={describeDelta('duration', journey.duration_delta_sec, kind === 'suspect', measured.duration)}
                      >
                        {formatCompactDelta(journey.duration_delta_sec)}
                        {measured.duration ? <MeasuredMark /> : null}
                      </span>
                    </td>
                    <td
                      className="trip-table-state"
                      title={[JOURNEY_DATA_LABELS[kind], routeModificationNote(journey)].filter(Boolean).join(' — ')}
                    >
                      <TripStateIcon kind={kind} />
                      {journey.route_modified ? <RouteModifiedMark /> : null}
                    </td>
                  </tr>
                  {isOpen ? (
                    <tr className="trip-table-detail">
                      <td colSpan={4}><TripDetail journey={journey} /></td>
                    </tr>
                  ) : null}
                </Fragment>
              );
            })}
          </tbody>
          </table>
          )}
        </section>
      ))}
    </div>
  );
}
