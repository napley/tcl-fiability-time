import { collectionGapCauseLabel } from '@/lib/collectionGaps';
import { delayStatus, STATUS_COLORS } from '@/lib/delays';
import type { HourlyStat } from '@/types';
import HourlyBar from './HourlyBar';

interface HourlyGridProps {
  stats: HourlyStat[];
  loading: boolean;
  tooltipsEnabled: boolean;
}

interface DailySummary {
  statusColor: HourlyStat['arrival_status_color'];
  /** Part des arrivées estimées à l'heure (±5 min), hors heures touchées par une coupure. */
  onTimePercentage: number | null;
  arrivalEstimatedTrips: number;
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

function median(values: number[]): number | null {
  if (values.length === 0) {
    return null;
  }

  const sorted = [...values].sort((a, b) => a - b);
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 0
    ? (sorted[middle - 1] + sorted[middle]) / 2
    : sorted[middle];
}

/** Volume d'un créneau : départs prévus, ou courses observées si elles sont plus nombreuses. */
function tripVolume(hourStats: HourlyStat[]): number {
  const scheduled = hourStats.reduce((total, stat) => total + Number(stat.scheduled_trip_count), 0);
  const observed = hourStats.reduce((total, stat) => total + Number(stat.trip_count), 0);
  return Math.max(scheduled, observed);
}

function formatCaptureTime(value: string): string {
  const captureTime = new Date(value);
  if (!Number.isFinite(captureTime.getTime())) {
    return value;
  }

  return new Intl.DateTimeFormat('fr-FR', {
    timeZone: 'Europe/Paris',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).format(captureTime);
}

export default function HourlyGrid({ stats, loading, tooltipsEnabled }: HourlyGridProps) {
  const dates = [...new Set(stats.map((stat) => stat.service_date))].sort((a, b) => b.localeCompare(a));
  const statsByDateAndHour = new Map<string, HourlyStat[]>();

  for (const stat of stats) {
    const key = `${stat.service_date}:${stat.hour_slot}`;
    statsByDateAndHour.set(key, [...(statsByDateAndHour.get(key) ?? []), stat]);
  }

  const maxTrips = Math.max(
    0,
    ...Array.from(statsByDateAndHour.values(), tripVolume),
  );
  const dailySummaries = new Map<string, DailySummary>();

  for (const date of dates) {
    const observedDailyHours = Array.from({ length: 24 }, (_, hour) =>
      statsByDateAndHour.get(`${date}:${hour}`) ?? [],
    ).filter((hourStats) => hourStats.some((stat) => stat.trip_count > 0));
    const dailyHours = observedDailyHours.filter((hourStats) =>
      !hourStats.some((stat) => (stat.collection_gaps ?? []).length > 0),
    );
    const hourlyMedianArrivalDelays = dailyHours
      .map((hourStats) => median(hourStats
        .map((stat) => stat.median_end_delay_sec)
        .filter((delay): delay is number => delay !== null && Number.isFinite(delay))))
      .filter((delay): delay is number => delay !== null);
    // Part de courses, pas d'heures : un sens sans arrivée estimée (terminus sans
    // temps réel) ne fait plus échouer toute l'heure.
    const dailyStats = dailyHours.flat();
    const arrivalEstimatedTrips = dailyStats.reduce(
      (total, stat) => total + Number(stat.arrival_estimated_trip_count), 0,
    );
    const arrivalOnTimeTrips = dailyStats.reduce(
      (total, stat) => total + Number(stat.arrival_on_time_trip_count), 0,
    );
    const collectionGaps = [...new Map(
      stats
        .filter((stat) => stat.service_date === date)
        .flatMap((stat) => stat.collection_gaps ?? [])
        .map((gap) => [`${gap.gap_start_at}:${gap.gap_end_at}`, gap]),
    ).values()];

    dailySummaries.set(date, {
      statusColor: delayStatus(median(hourlyMedianArrivalDelays)),
      onTimePercentage: arrivalEstimatedTrips > 0
        ? Math.round((arrivalOnTimeTrips / arrivalEstimatedTrips) * 100)
        : null,
      arrivalEstimatedTrips,
      collectionGaps,
    });
  }

  const renderHourContent = (date: string, hour: number) => {
    const hourStats = statsByDateAndHour.get(`${date}:${hour}`) ?? [];
    return hourStats.length > 0 ? (
      <HourlyBar
        key={`${date}:${hour}:${hourStats[0].line_id}:${hourStats.map((stat) => stat.direction_id).join(',')}`}
        lineId={hourStats[0].line_id}
        serviceDate={date}
        hour={hour}
        stats={hourStats}
        maxTrips={maxTrips}
        tooltipsEnabled={tooltipsEnabled}
      />
    ) : <span className="empty-cell" aria-label="Aucune donnée">—</span>;
  };

  const renderDailySummary = (date: string) => {
    const summary = dailySummaries.get(date);
    if (!summary) return null;

    return (
      <>
        <span
          className="day-summary"
          title={`Sur ${summary.arrivalEstimatedTrips} arrivées estimées (hors heures de coupure)`}
        >
          <span
            className="day-status"
            style={{ backgroundColor: STATUS_COLORS[summary.statusColor] }}
            aria-label={`Journée ${summary.statusColor}`}
          />
          {summary.onTimePercentage === null
            ? '—'
            : `${summary.onTimePercentage}%`} des courses arrivées à l’heure (±5 min)
        </span>
        {summary.collectionGaps.length > 0 ? (
          <span className="day-collection-gap" role="note">
            ⚠ Collecte interrompue : {summary.collectionGaps.map((gap) =>
              `${formatCaptureTime(gap.gap_start_at)}–${formatCaptureTime(gap.gap_end_at)}`
                + ` (${collectionGapCauseLabel(gap).toLowerCase()})`,
            ).join(', ')}
          </span>
        ) : null}
      </>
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
              {dates.map((date) => (
                <th scope="col" key={date}>
                  <div className="day-heading">
                    <time dateTime={date}>{formatServiceDate(date)}</time>
                    {renderDailySummary(date)}
                  </div>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {Array.from({ length: 24 }, (_, hour) => (
              <tr key={hour}>
                <th scope="row">{`${String(hour).padStart(2, '0')}:00`}</th>
                {dates.map((date) => (
                  <td key={`${date}:${hour}`}>{renderHourContent(date, hour)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="hourly-grid-mobile" role="region" aria-label="Grille horaire par journée">
        {dates.map((date) => (
          <details className="mobile-day-card" key={date}>
            <summary>
              <time dateTime={date}>{formatServiceDate(date)}</time>
              <span className="mobile-day-summary">{renderDailySummary(date)}</span>
            </summary>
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
        ))}
      </div>
    </div>
  );
}