'use client';

import {
  alertDetailLine,
  alertSeverityLabel,
  cleanAlertTitle,
  isDisruption,
} from '@/lib/alerts';
import HoverPopover from './HoverPopover';
import type { HourlyStat, ServiceAlert } from '@/types';

interface AlertBadgeProps {
  stats: HourlyStat[];
  tooltipsEnabled: boolean;
  /** Clés (`alertKeys`) des alertes à ne pas compter : celles déjà signalées sur la journée. */
  excludeKeys?: ReadonlySet<string>;
  /** Portée affichée dans le popover (« du créneau », « de la journée »). */
  scope?: string;
}

/**
 * Clé d'une alerte d'après son contenu : `alert_id` (champ `n` de l'API) est le rang de
 * l'alerte dans la réponse, pas un identifiant stable ; une même alerte est donc
 * enregistrée sous plusieurs `alert_id` (167 à 177 le 02/12/2026 pour une déviation de la 115).
 */
function alertContentKey(alert: ServiceAlert): string {
  return JSON.stringify([alert.title, alert.cause, alert.severity, alert.starts_at, alert.ends_at]);
}

const fallbackKey = (label: string) => `label:${label}`;

/**
 * Alertes distinctes des statistiques, et libellés seuls des alertes sans détail, sauf
 * celles dont la clé est dans `excludeKeys`.
 */
export function collectAlerts(stats: HourlyStat[], excludeKeys?: ReadonlySet<string>) {
  const alerts = [...new Map(
    stats.flatMap((stat) => stat.alerts ?? []).map((alert) => [alertContentKey(alert), alert]),
  ).entries()].filter(([key]) => !excludeKeys?.has(key)).map(([, alert]) => alert);
  const fallbackLabels = [...new Set(
    stats
      .filter((stat) => stat.has_alert && stat.alert_label && (stat.alerts?.length ?? 0) === 0)
      .map((stat) => stat.alert_label),
  )].filter((label) => !excludeKeys?.has(fallbackKey(label)));
  return { alerts, fallbackLabels, count: alerts.length + fallbackLabels.length };
}

/** Clés des alertes d'un créneau (contenu, ou libellé seul), pour les comparer entre créneaux. */
export function alertKeys(stats: HourlyStat[]): Set<string> {
  const { alerts, fallbackLabels } = collectAlerts(stats);
  return new Set([...alerts.map(alertContentKey), ...fallbackLabels.map(fallbackKey)]);
}

function renderAlert(alert: ServiceAlert, compact: boolean) {
  const detail = alertDetailLine(alert);
  const message = alert.message?.trim();
  return (
    <div
      className={`hour-tooltip-alert${isDisruption(alert.severity) ? '' : ' is-information'}`}
      key={alertContentKey(alert)}
    >
      <div className="hour-tooltip-alert-heading">
        <span className="hour-tooltip-alert-kind">{alertSeverityLabel(alert.severity)}</span>
        <strong>{cleanAlertTitle(alert.title) || 'Alerte sans titre'}</strong>
      </div>
      {detail ? <p className="hour-tooltip-alert-detail">{detail}</p> : null}
      {message ? (
        <p
          className={`hour-tooltip-alert-message${compact ? ' is-compact' : ''}`}
          title={compact ? message : undefined}
        >
          {message}
        </p>
      ) : null}
    </div>
  );
}

/**
 * Liste des alertes : popover du badge ⚠️ (`compact`, message coupé à trois lignes)
 * et panneaux latéraux (message complet).
 */
export function AlertList({ stats, compact = false, excludeKeys }: {
  stats: HourlyStat[];
  compact?: boolean;
  excludeKeys?: ReadonlySet<string>;
}) {
  const { alerts, fallbackLabels } = collectAlerts(stats, excludeKeys);
  return (
    <div className="hour-tooltip-alerts alert-tooltip-alerts">
      {alerts.map((alert) => renderAlert(alert, compact))}
      {fallbackLabels.map((label) => (
        <div className="hour-tooltip-alert" key={label}>
          <div className="hour-tooltip-alert-heading"><strong>{cleanAlertTitle(label)}</strong></div>
        </div>
      ))}
    </div>
  );
}

export default function AlertBadge({
  stats, tooltipsEnabled, excludeKeys, scope = 'du créneau',
}: AlertBadgeProps) {
  const alertCount = collectAlerts(stats, excludeKeys).count;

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
          <span className="hour-tooltip-kicker">Alertes {scope}</span>
          <strong>{alertCount} alerte(s)</strong>
        </div>
      </div>
      <AlertList stats={stats} compact excludeKeys={excludeKeys} />
    </HoverPopover>
  );
}
