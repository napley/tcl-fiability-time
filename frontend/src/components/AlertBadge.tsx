'use client';

import HoverPopover from './HoverPopover';
import type { HourlyStat, ServiceAlert } from '@/types';

interface AlertBadgeProps {
  stats: HourlyStat[];
  tooltipsEnabled: boolean;
}

export default function AlertBadge({ stats, tooltipsEnabled }: AlertBadgeProps) {
  const alerts = [...new Map(
    stats.flatMap((stat) => stat.alerts ?? []).map((alert) => [alert.alert_id, alert]),
  ).values()];
  const fallbackLabels = [...new Set(
    stats
      .filter((stat) => stat.has_alert && stat.alert_label && (stat.alerts?.length ?? 0) === 0)
      .map((stat) => stat.alert_label),
  )];

  const alertCount = alerts.length + fallbackLabels.length;

  function renderAlert(alert: ServiceAlert) {
    return (
      <div className="hour-tooltip-alert" key={alert.alert_id}>
        <strong>{alert.title}</strong>
        {alert.cause || alert.severity || alert.starts_at || alert.ends_at ? (
          <p className="hour-tooltip-alert-detail">
            {[
              alert.cause,
              alert.severity,
              alert.starts_at || alert.ends_at
                ? `Période : ${alert.starts_at ?? 'début inconnu'} — ${alert.ends_at ?? 'fin inconnue'}`
                : null,
            ].filter(Boolean).join(' · ')}
          </p>
        ) : null}
      </div>
    );
  }

  if (alertCount === 0) {
    return null;
  }

  return (
    <HoverPopover
      triggerClassName="alert-badge"
      triggerLabel={`${alertCount} alerte(s) de service, afficher les détails`}
      triggerContent={`${'\u26A0\uFE0F'} ${alertCount}`}
      popoverClassName="alert-popover"
      tooltipsEnabled={tooltipsEnabled}
    >
      <div className="hour-tooltip-heading">
        <div>
          <span className="hour-tooltip-kicker">Alertes du créneau</span>
          <strong>{alertCount} alerte(s)</strong>
        </div>
      </div>
      <div className="hour-tooltip-alerts alert-tooltip-alerts">
        {alerts.map(renderAlert)}
        {fallbackLabels.map((label) => (
          <div className="hour-tooltip-alert" key={label}><strong>{label}</strong></div>
        ))}
      </div>
    </HoverPopover>
  );
}
