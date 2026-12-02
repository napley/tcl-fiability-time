'use client';

import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import type { HourlyStat, ServiceAlert } from '@/types';

interface AlertBadgeProps {
  stats: HourlyStat[];
  tooltipsEnabled: boolean;
}

interface TooltipPosition {
  left: number;
  top: number;
}

export default function AlertBadge({ stats, tooltipsEnabled }: AlertBadgeProps) {
  const tooltipId = useId();
  const triggerRef = useRef<HTMLButtonElement>(null);
  const tooltipRef = useRef<HTMLDivElement>(null);
  const closeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [tooltipOpen, setTooltipOpen] = useState(false);
  const [tooltipPosition, setTooltipPosition] = useState<TooltipPosition | null>(null);
  const alerts = [...new Map(
    stats.flatMap((stat) => stat.alerts ?? []).map((alert) => [alert.alert_id, alert]),
  ).values()];
  const fallbackLabels = [...new Set(
    stats
      .filter((stat) => stat.has_alert && stat.alert_label && (stat.alerts?.length ?? 0) === 0)
      .map((stat) => stat.alert_label),
  )];

  const alertCount = alerts.length + fallbackLabels.length;
  const tooltipVisible = tooltipOpen && tooltipsEnabled;

  function cancelClose() {
    if (closeTimer.current !== null) {
      clearTimeout(closeTimer.current);
      closeTimer.current = null;
    }
  }

  function scheduleClose() {
    cancelClose();
    closeTimer.current = setTimeout(() => {
      setTooltipOpen(false);
      closeTimer.current = null;
    }, 140);
  }

  function openTooltip() {
    if (!tooltipsEnabled) return;
    cancelClose();
    setTooltipOpen(true);
  }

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

  useEffect(() => () => {
    if (closeTimer.current !== null) {
      clearTimeout(closeTimer.current);
    }
  }, []);

  useEffect(() => {
    if (!tooltipVisible) return;

    const closeOnOutsideClick = (event: PointerEvent) => {
      const target = event.target;
      if (!(target instanceof Node)
        || (!triggerRef.current?.contains(target) && !tooltipRef.current?.contains(target))) {
        setTooltipOpen(false);
      }
    };
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setTooltipOpen(false);
      }
    };

    document.addEventListener('pointerdown', closeOnOutsideClick);
    document.addEventListener('keydown', closeOnEscape);
    return () => {
      document.removeEventListener('pointerdown', closeOnOutsideClick);
      document.removeEventListener('keydown', closeOnEscape);
    };
  }, [tooltipVisible]);

  useLayoutEffect(() => {
    if (!tooltipVisible) return;

    const updatePosition = () => {
      const trigger = triggerRef.current;
      const tooltip = tooltipRef.current;
      if (!trigger || !tooltip) return;

      const anchor = trigger.getBoundingClientRect();
      const bounds = tooltip.getBoundingClientRect();
      const margin = 12;
      const gap = 8;
      const maxLeft = Math.max(margin, window.innerWidth - bounds.width - margin);
      const left = Math.min(maxLeft, Math.max(margin, anchor.right - bounds.width));
      const spaceAbove = anchor.top - margin;
      const spaceBelow = window.innerHeight - anchor.bottom - margin;
      let top: number;

      if (spaceAbove >= bounds.height + gap) {
        top = anchor.top - bounds.height - gap;
      } else if (spaceBelow >= bounds.height + gap) {
        top = anchor.bottom + gap;
      } else if (spaceAbove >= spaceBelow) {
        top = anchor.top - bounds.height - gap;
      } else {
        top = anchor.bottom + gap;
      }

      top = Math.max(margin, Math.min(top, window.innerHeight - bounds.height - margin));
      setTooltipPosition({ left, top });
    };

    updatePosition();
    window.addEventListener('resize', updatePosition);
    window.addEventListener('scroll', updatePosition, true);
    return () => {
      window.removeEventListener('resize', updatePosition);
      window.removeEventListener('scroll', updatePosition, true);
    };
  }, [tooltipVisible, alertCount]);

  if (alertCount === 0) {
    return null;
  }

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        className="alert-badge"
        aria-label={`${alertCount} alerte(s) de service, afficher les détails`}
        aria-describedby={tooltipVisible ? tooltipId : undefined}
        aria-expanded={tooltipVisible}
        onMouseEnter={openTooltip}
        onMouseLeave={scheduleClose}
        onFocus={openTooltip}
        onBlur={scheduleClose}
        onClick={openTooltip}
      >
        {'\u26A0\uFE0F'} {alertCount}
      </button>
      {tooltipVisible && typeof document !== 'undefined' ? createPortal(
        <div
          ref={tooltipRef}
          id={tooltipId}
          className="hour-tooltip alert-popover"
          role="tooltip"
          style={tooltipPosition
            ? { left: `${tooltipPosition.left}px`, top: `${tooltipPosition.top}px` }
            : { left: '-10000px', top: '-10000px', visibility: 'hidden' }}
          onMouseEnter={cancelClose}
          onMouseLeave={scheduleClose}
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
        </div>,
        document.body,
      ) : null}
    </>
  );
}