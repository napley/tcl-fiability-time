'use client';

import { Fragment, useCallback, useEffect, useRef, useState } from 'react';
import { audienceSignal, sendAudienceSignal } from '@/lib/audience';
import { PARTIAL_ARRIVAL_COVERAGE, STATUS_COLORS, worstStatus } from '@/lib/delays';
import { formatLongServiceDate, plannedTrips } from '@/lib/journeys';
import type { HourlyStat, TripJourney } from '@/types';
import type { DailySummary } from './HourlyGrid';
import HourTrips from './HourTrips';
import PanelNotices from './PanelNotices';
import SidePanel from './SidePanel';
import { TripStateLegend } from './TripTable';
import TripView, { useTripView } from './TripView';

export interface DayPanelTarget {
  lineId: string;
  serviceDate: string;
  /** Statistiques de la journée (toutes heures, tous terminus affichés). */
  stats: HourlyStat[];
  summary: DailySummary;
}

interface DayPanelProps extends DayPanelTarget {
  onClose: () => void;
}

interface HourRow {
  hour: number;
  stats: HourlyStat[];
  planned: number;
  fullyEstimated: number;
  arrivalEstimated: number;
  onTime: number;
  suspects: number;
  modified: number;
  hasGap: boolean;
}

/** « Journée du 4 décembre » (retour de la vue d'une course). */
function dayBackLabel(serviceDate: string): string {
  const date = new Date(`${serviceDate.slice(0, 10)}T12:00:00`);
  if (!Number.isFinite(date.getTime())) return 'Journée';
  return `Journée du ${new Intl.DateTimeFormat('fr-FR', { day: 'numeric', month: 'long' }).format(date)}`;
}

function percentage(part: number, total: number): string {
  return total > 0 ? `${Math.round((part / total) * 100)} %` : '—';
}

/**
 * Détail d'une journée (clic sur l'en-tête d'un jour) : une ligne par heure avec les
 * chiffres clés ; une heure se déplie sur son récapitulatif et ses courses, chargées à
 * la demande (une journée chargée compte plusieurs centaines de courses). Un clic sur une
 * course remplace ce contenu par sa vue arrêt par arrêt (TripView) ; la liste reste montée,
 * cachée, pour revenir à la même position avec la même heure dépliée.
 */
export default function DayPanel({ lineId, serviceDate, stats, summary, onClose }: DayPanelProps) {
  const [openHour, setOpenHour] = useState<number | null>(null);
  const panelRef = useRef<HTMLElement>(null);
  const { opened, open, back, discard } = useTripView(serviceDate, panelRef);
  const close = useCallback(() => {
    discard();
    onClose();
  }, [discard, onClose]);
  // Mesure d'audience : panneau remis à zéro (clé) pour chaque ligne et journée.
  useEffect(() => {
    sendAudienceSignal(audienceSignal('journee', lineId, serviceDate));
  }, [lineId, serviceDate]);
  const byHour = new Map<number, HourlyStat[]>();
  for (const stat of stats) {
    byHour.set(stat.hour_slot, [...(byHour.get(stat.hour_slot) ?? []), stat]);
  }
  const rows: HourRow[] = [...byHour.entries()]
    .sort(([first], [second]) => first - second)
    .map(([hour, hourStats]) => ({
      hour,
      stats: hourStats,
      planned: hourStats.reduce((total, stat) => total + plannedTrips(stat), 0),
      fullyEstimated: hourStats.reduce((total, stat) => total + Number(stat.estimated_trip_count), 0),
      arrivalEstimated: hourStats.reduce((total, stat) => total + Number(stat.arrival_estimated_trip_count), 0),
      onTime: hourStats.reduce((total, stat) => total + Number(stat.arrival_on_time_trip_count), 0),
      suspects: hourStats.reduce((total, stat) => total + (Number(stat.suspect_trip_count) || 0), 0),
      modified: hourStats.reduce((total, stat) => total + (Number(stat.modified_trip_count) || 0), 0),
      hasGap: hourStats.some((stat) => (stat.collection_gaps ?? []).length > 0),
    }));
  const planned = rows.reduce((total, row) => total + row.planned, 0);
  const fullyEstimated = rows.reduce((total, row) => total + row.fullyEstimated, 0);
  const modified = rows.reduce((total, row) => total + row.modified, 0);

  return (
    <SidePanel
      kicker={formatLongServiceDate(serviceDate)}
      title={`Ligne ${lineId} · journée`}
      summary={(
        <>
          <span
            className={`legend-dot${summary.isPartial ? ' is-partial' : ''}`}
            style={{ backgroundColor: STATUS_COLORS[summary.statusColor] }}
          />
          {' '}{summary.onTimePercentage === null ? '—' : `${summary.onTimePercentage} %`} à l’heure
          {' '}· {fullyEstimated} / {planned} courses suivies (départ et arrivée connus)
          {modified > 0 ? ` · ${modified} trajet${modified > 1 ? 's' : ''} modifié${modified > 1 ? 's' : ''}` : ''}
          {summary.isPartial ? ' · peu de données' : ''}
        </>
      )}
      onClose={close}
      onBack={opened ? back : undefined}
      panelRef={panelRef}
    >
      <div className="trips-panel-list" hidden={opened !== null}>
        <details className="panel-disclosure">
          <summary>Aide</summary>
          <p className="trips-panel-note">
            Une ligne par heure de départ : suivies = départ et arrivée connus ; à l’heure = arrivée estimée à ±5 min, parmi les arrivées
            estimées. ⏸ heure touchée par une coupure de collecte (exclue du pourcentage du jour).
            ↺ trajets modifiés : bus retourné avant le terminus ou parti en cours de route, d’après
            sa position ; les usagers des arrêts non desservis n’ont pas eu leur bus.
            Cliquez une heure pour ses courses.
          </p>
        </details>
        <PanelNotices stats={stats} scope="cette journée" />
        <table className="day-table">
          <thead>
            <tr>
              <th scope="col">Heure</th>
              <th scope="col">Prévues</th>
              <th scope="col">Suivies</th>
              <th scope="col">À l’heure</th>
              <th scope="col"><span className="visually-hidden">Signalements</span></th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const isOpen = openHour === row.hour;
              const status = worstStatus(row.stats.map((stat) => stat.arrival_status_color));
              const partial = row.arrivalEstimated > 0
                && row.arrivalEstimated < row.planned * PARTIAL_ARRIVAL_COVERAGE;
              const label = `${String(row.hour).padStart(2, '0')}:00`;
              return (
                <Fragment key={row.hour}>
                  <tr
                    className={`day-table-row${isOpen ? ' is-open' : ''}`}
                    onClick={() => setOpenHour(isOpen ? null : row.hour)}
                  >
                    <td>
                      <button
                        type="button"
                        className="trip-table-toggle"
                        aria-expanded={isOpen}
                        aria-label={`${label}, ${isOpen ? 'masquer' : 'afficher'} les courses`}
                        onClick={(event) => {
                          event.stopPropagation();
                          setOpenHour(isOpen ? null : row.hour);
                        }}
                      >
                        <span
                          className={`day-table-swatch${partial ? ' is-partial' : ''}`}
                          style={{ backgroundColor: STATUS_COLORS[status] }}
                          aria-hidden="true"
                        />
                        {label}
                      </button>
                    </td>
                    <td>{row.planned}</td>
                    <td>{row.fullyEstimated}</td>
                    <td>{percentage(row.onTime, row.arrivalEstimated)}</td>
                    <td className="day-table-flags">
                      {row.hasGap ? <span title="Coupure de collecte">{'⏸️'}</span> : null}
                      {row.modified > 0 ? (
                        <span
                          className="slot-summary-modified"
                          title="Trajets modifiés : demi-tour avant le terminus ou départ en cours de route"
                        >
                          ↺ {row.modified}
                        </span>
                      ) : null}
                      {row.suspects > 0 ? (
                        <span className="slot-summary-suspect" title="Annonces incohérentes, hors calculs">
                          ⚠ {row.suspects}
                        </span>
                      ) : null}
                    </td>
                  </tr>
                  {isOpen ? (
                    <tr className="day-table-detail">
                      <td colSpan={5}>
                        <HourTrips
                          key={`${serviceDate}:${row.hour}`}
                          lineId={lineId}
                          serviceDate={serviceDate}
                          hour={row.hour}
                          directionId={row.stats.length === 1 ? row.stats[0].direction_id : undefined}
                          stats={row.stats}
                          onOpenTrip={(journey: TripJourney) => open(journey, row.hour)}
                        />
                      </td>
                    </tr>
                  ) : null}
                </Fragment>
              );
            })}
          </tbody>
        </table>
        <TripStateLegend />
      </div>
      {opened ? (
        <TripView
          key={opened.journey.trip_id}
          lineId={lineId}
          serviceDate={serviceDate}
          journey={opened.journey}
          backLabel={dayBackLabel(serviceDate)}
          onBack={back}
        />
      ) : null}
    </SidePanel>
  );
}
