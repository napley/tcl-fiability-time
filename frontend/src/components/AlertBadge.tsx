'use client';

import HoverPopover from './HoverPopover';
import type { HourlyStat, ServiceAlert } from '@/types';

interface AlertBadgeProps {
  stats: HourlyStat[];
  tooltipsEnabled: boolean;
}

/**
 * Clé d'une alerte d'après son contenu : `alert_id` (champ `n` de l'API) est le rang de
 * l'alerte dans la réponse, pas un identifiant stable ; une même alerte est donc
 * enregistrée sous plusieurs `alert_id` (167 à 177 le 02/12/2026 pour une déviation de la 115).
 */
function alertContentKey(alert: ServiceAlert): string {
  return JSON.stringify([alert.title, alert.cause, alert.severity, alert.starts_at, alert.ends_at]);
}

/** Alertes distinctes des statistiques, et libellés seuls des alertes sans détail. */
export function collectAlerts(stats: HourlyStat[]) {
  const alerts = [...new Map(
    stats.flatMap((stat) => stat.alerts ?? []).map((alert) => [alertContentKey(alert), alert]),
  ).values()];
  const fallbackLabels = [...new Set(
    stats
      .filter((stat) => stat.has_alert && stat.alert_label && (stat.alerts?.length ?? 0) === 0)
      .map((stat) => stat.alert_label),
  )];
  return { alerts, fallbackLabels, count: alerts.length + fallbackLabels.length };
}

function renderAlert(alert: ServiceAlert) {
  return (
    <div className="hour-tooltip-alert" key={alertContentKey(alert)}>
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

/** Liste des alertes (popover du badge ⚠️ et panneaux latéraux). */
export function AlertList({ stats }: { stats: HourlyStat[] }) {
  const { alerts, fallbackLabels } = collectAlerts(stats);
  return (
    <div className="hour-tooltip-alerts alert-tooltip-alerts">
      {alerts.map(renderAlert)}
      {fallbackLabels.map((label) => (
        <div className="hour-tooltip-alert" key={label}><strong>{label}</strong></div>
      ))}
    </div>
  );
}

export default function AlertBadge({ stats, tooltipsEnabled }: AlertBadgeProps) {
  const alertCount = collectAlerts(stats).count;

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
      <AlertList stats={stats} />
    </HoverPopover>
  );
}
