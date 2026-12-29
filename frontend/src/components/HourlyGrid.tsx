import {
  DAY_ON_TIME_GREEN_MIN,
  DAY_ON_TIME_ORANGE_MIN,
  onTimeShareStatus,
  PARTIAL_ARRIVAL_COVERAGE,
  STATUS_COLORS,
} from '@/lib/delays';
import { observedTrips } from '@/lib/observedTrips';
import { addDays } from '@/lib/period';
import type { HourlyStat, RemovedLineDay } from '@/types';
import AlertBadge, { alertKeys, collectAlerts } from './AlertBadge';
import CollectionGapBadge from './CollectionGapBadge';
import HoverPopover from './HoverPopover';
import HourlyBar from './HourlyBar';
import OfferBadge from './OfferBadge';
import { dayOffer, removedDayOffer } from '@/lib/offer';
import type { DayPanelTarget } from './DayPanel';
import type { TripsPanelTarget } from './TripsPanel';

interface HourlyGridProps {
  stats: HourlyStat[];
  loading: boolean;
  tooltipsEnabled: boolean;
  onOpenTrips?: (target: TripsPanelTarget) => void;
  onOpenDay?: (target: DayPanelTarget) => void;
  /**
   * Statistiques de la période de comparaison : chaque date affichée est comparée à la
   * date décalée de `compareOffsetDays` jours (−7 : même jour de la semaine précédente).
   * `null` ou décalage nul : pas de comparaison.
   */
  compareStats?: HourlyStat[] | null;
  compareOffsetDays?: number;
  compareLoading?: boolean;
  /**
   * Journées sans statistique où la ligne a été retirée par un plan de transport adapté
   * (`/api/offer`) : colonne vide avec l’étiquette « Ligne retirée », au lieu d'une date absente.
   */
  removedDays?: RemovedLineDay[];
}

export interface DailySummary {
  statusColor: HourlyStat['arrival_status_color'];
  /** Part des arrivées estimées à l'heure (±5 min), hors heures touchées par une coupure. */
  onTimePercentage: number | null;
  arrivalEstimatedTrips: number;
  arrivalOnTimeTrips: number;
  /** Courses prévues (ou vues dans le flux s'il n'y en a pas au GTFS), hors heures de coupure. */
  plannedTrips: number;
  /**
   * Moins de la moitié des courses prévues ont une arrivée estimée : pourcentage fondé
   * sur peu de données, pastille hachurée (même règle que les barres horaires).
   */
  isPartial: boolean;
  collectionGaps: HourlyStat['collection_gaps'];
}

function formatServiceDate(value: string): string {
  const serviceDate = new Date(`${value.slice(0, 10)}T12:00:00`);
  if (!Number.isFinite(serviceDate.getTime())) {
    return value;
  }

  return new Intl.DateTimeFormat('fr-FR', {
    weekday: 'short',
    day: '2-digit',
    month: '2-digit',
  }).format(serviceDate);
}

/** Volume d'un créneau : départs prévus, ou courses observées si elles sont plus nombreuses. */
function tripVolume(hourStats: HourlyStat[]): number {
  const scheduled = hourStats.reduce((total, stat) => total + Number(stat.scheduled_trip_count), 0);
  const observed = hourStats.reduce((total, stat) => total + observedTrips(stat), 0);
  return Math.max(scheduled, observed);
}

function formatCount(value: number): string {
  return new Intl.NumberFormat('fr-FR').format(value);
}

const GREEN_PERCENT = Math.round(DAY_ON_TIME_GREEN_MIN * 100);
const ORANGE_PERCENT = Math.round(DAY_ON_TIME_ORANGE_MIN * 100);

function groupByDateAndHour(stats: HourlyStat[]): Map<string, HourlyStat[]> {
  const byDateAndHour = new Map<string, HourlyStat[]>();
  for (const stat of stats) {
    const key = `${stat.service_date}:${stat.hour_slot}`;
    byDateAndHour.set(key, [...(byDateAndHour.get(key) ?? []), stat]);
  }
  return byDateAndHour;
}

/**
 * Alertes actives à toutes les heures de la journée qui ont des données : signalées une
 * fois dans l'en-tête du jour plutôt que répétées à chaque créneau.
 */
function buildDayAlertKeys(
  dates: string[],
  statsByDateAndHour: Map<string, HourlyStat[]>,
): Map<string, Set<string>> {
  const dayAlertKeys = new Map<string, Set<string>>();
  for (const date of dates) {
    const hourKeys: Set<string>[] = [];
    for (let hour = 0; hour < 24; hour += 1) {
      const hourStats = statsByDateAndHour.get(`${date}:${hour}`);
      if (hourStats) hourKeys.push(alertKeys(hourStats));
    }
    const [first, ...others] = hourKeys;
    dayAlertKeys.set(date, new Set(
      [...(first ?? [])].filter((key) => others.every((keys) => keys.has(key))),
    ));
  }
  return dayAlertKeys;
}

/** Ponctualité de chaque journée (pastille de l'en-tête), hors heures de coupure. */
function buildDailySummaries(
  stats: HourlyStat[],
  dates: string[],
  statsByDateAndHour: Map<string, HourlyStat[]>,
): Map<string, DailySummary> {
  const dailySummaries = new Map<string, DailySummary>();

  for (const date of dates) {
    const observedDailyHours = Array.from({ length: 24 }, (_, hour) =>
      statsByDateAndHour.get(`${date}:${hour}`) ?? [],
    ).filter((hourStats) => hourStats.some((stat) => observedTrips(stat) > 0));
    const dailyHours = observedDailyHours.filter((hourStats) =>
      !hourStats.some((stat) => (stat.collection_gaps ?? []).length > 0),
    );
    // Part de courses, pas d'heures : un terminus sans arrivée estimée (derniers arrêts
    // sans temps réel) ne fait plus échouer toute l'heure.
    const dailyStats = dailyHours.flat();
    const arrivalEstimatedTrips = dailyStats.reduce(
      (total, stat) => total + Number(stat.arrival_estimated_trip_count), 0,
    );
    const arrivalOnTimeTrips = dailyStats.reduce(
      (total, stat) => total + Number(stat.arrival_on_time_trip_count), 0,
    );
    const plannedTrips = dailyStats.reduce(
      (total, stat) => total + (Number(stat.scheduled_trip_count) || Number(stat.trip_count)), 0,
    );
    const collectionGaps = [...new Map(
      stats
        .filter((stat) => stat.service_date === date)
        .flatMap((stat) => stat.collection_gaps ?? [])
        .map((gap) => [`${gap.gap_start_at}:${gap.gap_end_at}`, gap]),
    ).values()];

    dailySummaries.set(date, {
      // Couleur et pourcentage disent la même chose : part des courses à l'heure.
      statusColor: onTimeShareStatus(
        arrivalEstimatedTrips > 0 ? arrivalOnTimeTrips / arrivalEstimatedTrips : null,
      ),
      onTimePercentage: arrivalEstimatedTrips > 0
        ? Math.round((arrivalOnTimeTrips / arrivalEstimatedTrips) * 100)
        : null,
      arrivalEstimatedTrips,
      arrivalOnTimeTrips,
      plannedTrips,
      isPartial: arrivalEstimatedTrips > 0
        && arrivalEstimatedTrips < plannedTrips * PARTIAL_ARRIVAL_COVERAGE,
      collectionGaps,
    });
  }
  return dailySummaries;
}

export default function HourlyGrid({
  stats, loading, tooltipsEnabled, onOpenTrips, onOpenDay,
  compareStats = null, compareOffsetDays = 0, compareLoading = false, removedDays = [],
}: HourlyGridProps) {
  const removedByDate = new Map(removedDays.map((day) => [day.service_date, day]));
  // Plus récente d'abord : ordre des cartes sur mobile (liste verticale, la veille en haut).
  const dates = [...new Set([...stats.map((stat) => stat.service_date), ...removedByDate.keys()])]
    .sort((a, b) => b.localeCompare(a));
  // Colonnes sur ordinateur : ordre chronologique, dans le sens de lecture (plus récente à droite).
  const chronologicalDates = [...dates].reverse();
  const statsByDateAndHour = groupByDateAndHour(stats);
  // Journées retirées (sans statistique) : pas de pastille ni de détail de la journée.
  const dailySummaries = buildDailySummaries(
    stats, dates.filter((date) => !removedByDate.has(date) || stats.some((stat) => stat.service_date === date)),
    statsByDateAndHour,
  );
  const dayAlertKeys = buildDayAlertKeys(dates, statsByDateAndHour);

  // Comparaison : date affichée → date décalée, mêmes calculs sur l'autre période.
  const comparing = Boolean(compareStats) && compareOffsetDays !== 0;
  const comparedStats = comparing ? compareStats ?? [] : [];
  const comparedDate = (date: string) => addDays(date, compareOffsetDays);
  const comparedByDateAndHour = groupByDateAndHour(comparedStats);
  const comparedSummaries = buildDailySummaries(
    comparedStats, dates.map(comparedDate), comparedByDateAndHour,
  );
  const comparedDayAlertKeys = buildDayAlertKeys(dates.map(comparedDate), comparedByDateAndHour);

  // Même échelle de largeur pour les deux périodes : les volumes se comparent.
  const maxTrips = Math.max(
    0,
    ...Array.from(statsByDateAndHour.values(), tripVolume),
    ...Array.from(comparedByDateAndHour.values(), tripVolume),
  );

  const renderBar = (
    date: string,
    hour: number,
    byDateAndHour: Map<string, HourlyStat[]>,
    compared = false,
  ) => {
    const hourStats = byDateAndHour.get(`${date}:${hour}`) ?? [];
    return hourStats.length > 0 ? (
      <HourlyBar
        key={`${date}:${hour}:${hourStats[0].line_id}:${hourStats.map((stat) => stat.direction_id).join(',')}`}
        lineId={hourStats[0].line_id}
        serviceDate={date}
        hour={hour}
        stats={hourStats}
        maxTrips={maxTrips}
        tooltipsEnabled={tooltipsEnabled}
        onOpenTrips={onOpenTrips}
        compared={compared}
        dayAlertKeys={(compared ? comparedDayAlertKeys : dayAlertKeys).get(date)}
      />
    ) : (
      <span
        className={`empty-cell${compared ? ' is-compared' : ''}`}
        aria-label={`Aucune donnée${compared ? ` le ${formatServiceDate(date)}` : ''}`}
      >
        —
      </span>
    );
  };

  /** Cellule d'une heure : barre de la date affichée, puis celle de la date comparée. */
  const renderHourContent = (date: string, hour: number, withComparison = comparing) => (
    // Aucune donnée ni d'un côté ni de l'autre (la nuit) : un seul tiret.
    withComparison && !(
      !compareLoading
      && !statsByDateAndHour.has(`${date}:${hour}`)
      && !comparedByDateAndHour.has(`${comparedDate(date)}:${hour}`)
    ) ? (
      <div className="hour-pair">
        {renderBar(date, hour, statsByDateAndHour)}
        {compareLoading
          ? <span className="empty-cell is-compared" aria-label="Chargement de la comparaison">…</span>
          : renderBar(comparedDate(date), hour, comparedByDateAndHour, true)}
      </div>
    ) : renderBar(date, hour, statsByDateAndHour)
  );

  const openDay = (date: string, compared = false) => {
    const summary = (compared ? comparedSummaries : dailySummaries).get(date);
    if (!onOpenDay || !summary) return;
    const dayStats = (compared ? comparedStats : stats).filter((stat) => stat.service_date === date);
    onOpenDay({ lineId: dayStats[0]?.line_id ?? '', serviceDate: date, stats: dayStats, summary });
  };

  const renderDailySummary = (date: string, compared = false) => {
    const summary = (compared ? comparedSummaries : dailySummaries).get(date);
    const sourceStats = compared ? comparedStats : stats;
    const dayStats = sourceStats.filter((stat) => stat.service_date === date);
    const removedDay = compared ? undefined : removedByDate.get(date);
    if (removedDay && dayStats.length === 0) {
      return (
        <span className="day-offer" onClick={(event) => event.preventDefault()}>
          <OfferBadge offer={removedDayOffer(removedDay)} serviceDate={date} tooltipsEnabled={tooltipsEnabled} />
        </span>
      );
    }
    if (!summary) return null;

    const dayDetail = summary.onTimePercentage === null
      ? 'Aucune arrivée estimée ce jour-là'
      : `${summary.onTimePercentage} % des courses arrivées à l’heure (±5 min)`;

    return (
      <>
        {/* Même popover que les badges : survol, clic, toucher ou clavier. */}
        <HoverPopover
          triggerClassName={`day-status${summary.isPartial ? ' is-partial' : ''}`}
          triggerStyle={{ backgroundColor: STATUS_COLORS[summary.statusColor] }}
          triggerLabel={`${dayDetail}${summary.isPartial ? ' (peu de données)' : ''}, afficher le détail`}
          popoverClassName="day-status-popover"
          tooltipsEnabled={tooltipsEnabled}
          preventDefaultClick
        >
          <div className="hour-tooltip-heading">
            <div>
              <span className="hour-tooltip-kicker">Ponctualité du jour</span>
              <strong>{formatServiceDate(date)}</strong>
            </div>
            <span className="day-status-percent">
              {summary.onTimePercentage === null ? '—' : `${summary.onTimePercentage} %`}
            </span>
          </div>
          {summary.onTimePercentage === null ? (
            <span className="hour-tooltip-no-observations">
              Aucune arrivée estimée ce jour-là (hors heures de coupure).
            </span>
          ) : (
            <>
              {summary.isPartial ? (
                <span className="hour-tooltip-partial-note">
                  Pourcentage fondé sur {Math.round((summary.arrivalEstimatedTrips / summary.plannedTrips) * 100)} %
                  {' '}des courses prévues seulement : peu fiable.
                </span>
              ) : null}
              <div className="day-status-bar" aria-hidden="true">
                <span
                  style={{
                    width: `${summary.onTimePercentage}%`,
                    backgroundColor: STATUS_COLORS[summary.statusColor],
                  }}
                />
              </div>
              <div className="hour-tooltip-metrics">
                <div className="hour-tooltip-metric">
                  <span>À l’heure (±5 min)</span>
                  <strong>
                    {formatCount(summary.arrivalOnTimeTrips)} / {formatCount(summary.arrivalEstimatedTrips)}
                  </strong>
                </div>
                <div className="hour-tooltip-metric">
                  <span>Arrivées estimées</span>
                  <strong>
                    {formatCount(summary.arrivalEstimatedTrips)} / {formatCount(summary.plannedTrips)} prévues
                  </strong>
                </div>
              </div>
            </>
          )}
          <ul className="day-status-scale" aria-label="Seuils de la pastille">
            {([
              ['vert', `≥ ${GREEN_PERCENT} %`],
              ['orange', `${ORANGE_PERCENT}–${GREEN_PERCENT} %`],
              ['rouge', `< ${ORANGE_PERCENT} %`],
            ] as const).map(([status, label]) => (
              <li key={status} className={status === summary.statusColor ? 'is-current' : undefined}>
                <span style={{ backgroundColor: STATUS_COLORS[status] }} />
                {label}
              </li>
            ))}
          </ul>
          <span className="day-status-note">Heures de coupure de collecte exclues.</span>
        </HoverPopover>
        {summary.collectionGaps.length > 0 ? (
          // Même bouton « pause » que dans la grille, avec le détail des coupures au survol.
          // preventDefault : sur mobile, le clic ne replie pas la journée (<summary>).
          <span className="day-collection-gap" onClick={(event) => event.preventDefault()}>
            <CollectionGapBadge stats={dayStats} tooltipsEnabled={tooltipsEnabled} />
          </span>
        ) : null}
        {/* Offre réduite par un plan publié au dernier moment (grève) : « Offre −35 % », seule sur sa ligne. */}
        {dayOffer(dayStats).line ? (
          <span className="day-offer" onClick={(event) => event.preventDefault()}>
            <OfferBadge offer={dayOffer(dayStats)} serviceDate={date} tooltipsEnabled={tooltipsEnabled} />
          </span>
        ) : null}
        {/* Toutes les alertes du jour ; les créneaux ne répètent pas celles de toute la journée. */}
        {collectAlerts(dayStats).count > 0 ? (
          <span className="day-alert" onClick={(event) => event.preventDefault()}>
            <AlertBadge stats={dayStats} tooltipsEnabled={tooltipsEnabled} scope="de la journée" />
          </span>
        ) : null}
      </>
    );
  };

  /** Seconde ligne de l'en-tête : date comparée, sa pastille et ses coupures. */
  const renderComparedHeading = (date: string) => {
    const hasData = comparedSummaries.get(date)?.plannedTrips || comparedStats.some(
      (stat) => stat.service_date === date,
    );
    return (
      <div className="day-heading is-compared">
        {onOpenDay && hasData ? (
          <button
            type="button"
            className="day-open"
            onClick={() => openDay(date, true)}
            aria-label={`Comparaison : ${formatServiceDate(date)}, afficher le détail de la journée`}
          >
            <time dateTime={date}>{formatServiceDate(date)}</time>
          </button>
        ) : <time dateTime={date}>{formatServiceDate(date)}</time>}
        {compareLoading ? null : hasData ? renderDailySummary(date, true) : (
          <span className="day-heading-empty">sans données</span>
        )}
      </div>
    );
  };

  if (loading) {
    return <p className="status-message" role="status">Chargement des statistiques…</p>;
  }

  if (dates.length === 0) {
    return <p className="status-message">Aucune statistique disponible pour cette sélection.</p>;
  }

  return (
    <div className="hourly-grid">
      <div className="hourly-grid-desktop" role="region" aria-label="Grille horaire par date">
        <table className="hourly-table">
          <thead>
            <tr>
              <th scope="col">Heure</th>
              {chronologicalDates.map((date) => (
                <th scope="col" key={date}>
                  <div className="day-heading">
                    {onOpenDay && dailySummaries.get(date) ? (
                      <button
                        type="button"
                        className="day-open"
                        onClick={() => openDay(date)}
                        aria-label={`${formatServiceDate(date)}, afficher le détail de la journée`}
                      >
                        <time dateTime={date}>{formatServiceDate(date)}</time>
                      </button>
                    ) : <time dateTime={date}>{formatServiceDate(date)}</time>}
                    {renderDailySummary(date)}
                  </div>
                  {comparing ? renderComparedHeading(comparedDate(date)) : null}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {Array.from({ length: 24 }, (_, hour) => (
              <tr key={hour}>
                <th scope="row">{`${String(hour).padStart(2, '0')}:00`}</th>
                {chronologicalDates.map((date) => (
                  <td key={`${date}:${hour}`}>{renderHourContent(date, hour)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="hourly-grid-mobile" role="region" aria-label="Grille horaire par journée">
        {/* Jour le plus récent déplié d'emblée : une grille visible sans toucher. Comparaison :
            date comparée sous l'en-tête, seconde barre sous chaque heure, détail de chaque jour. */}
        {dates.map((date, index) => {
          const compareDate = comparedDate(date);
          const compareHasData = comparing && (Boolean(comparedSummaries.get(compareDate)?.plannedTrips)
            || comparedStats.some((stat) => stat.service_date === compareDate));
          return (
            <details className="mobile-day-card" key={date} open={index === 0}>
              <summary>
                <time dateTime={date}>{formatServiceDate(date)}</time>
                <span className="mobile-day-summary">{renderDailySummary(date)}</span>
              </summary>
              {comparing ? (
                <div className="mobile-day-compared">
                  <span>
                    comparé au <time dateTime={compareDate}>{formatServiceDate(compareDate)}</time>
                  </span>
                  <span className="mobile-day-summary">
                    {compareLoading ? null : compareHasData ? renderDailySummary(compareDate, true) : (
                      <span className="day-heading-empty">sans données</span>
                    )}
                  </span>
                </div>
              ) : null}
              {onOpenDay && dailySummaries.get(date) ? (
                <button type="button" className="day-open-mobile" onClick={() => openDay(date)}>
                  {comparing ? `Détail du ${formatServiceDate(date)}` : 'Détail de la journée'}
                </button>
              ) : null}
              {onOpenDay && compareHasData && comparedSummaries.get(compareDate) ? (
                <button
                  type="button"
                  className="day-open-mobile is-compared"
                  onClick={() => openDay(compareDate, true)}
                >
                  Détail du {formatServiceDate(compareDate)}
                </button>
              ) : null}
              <table className="mobile-hour-table">
                <tbody>
                  {Array.from({ length: 24 }, (_, hour) => (
                    <tr key={hour}>
                      <th scope="row">{`${String(hour).padStart(2, '0')}:00`}</th>
                      <td>{renderHourContent(date, hour)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </details>
          );
        })}
      </div>
    </div>
  );
}