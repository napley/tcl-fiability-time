import type { HourlyStat } from '@/types';

export default function AlertBadge({ stats }: { stats: HourlyStat[] }) {
  const alerts = [...new Map(
    stats.flatMap((stat) => stat.alerts ?? []).map((alert) => [alert.alert_id, alert]),
  ).values()];
  const fallbackLabels = [...new Set(
    stats
      .filter((stat) => stat.has_alert && stat.alert_label && (stat.alerts?.length ?? 0) === 0)
      .map((stat) => stat.alert_label),
  )];

  if (alerts.length === 0 && fallbackLabels.length === 0) {
    return null;
  }

  const alertCount = alerts.length + fallbackLabels.length;

  return (
    <span
      className="alert-badge"
      tabIndex={0}
      aria-label={`${alertCount} alerte(s) de service`}
    >
      ⚠ {alertCount}
    </span>
  );
}