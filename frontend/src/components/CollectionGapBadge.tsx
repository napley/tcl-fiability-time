'use client';

import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { collectionGapCauseLabel } from '@/lib/collectionGaps';
import type { CollectionGap, HourlyStat } from '@/types';

interface CollectionGapBadgeProps {
  stats: HourlyStat[];
  tooltipsEnabled: boolean;
}

interface TooltipPosition {
  left: number;
  top: number;
}

function formatCaptureTime(value: string): string {
  const captureTime = new Date(value);
  if (!Number.isFinite(captureTime.getTime())) {
    return value;
  }

  return new Intl.DateTimeFormat('fr-FR', {
    timeZone: 'Europe/Paris',
    day: '2-digit',
    month: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).format(captureTime);
}

function formatGapDuration(seconds: number): string {
  const totalMinutes = Math.max(1, Math.round(seconds / 60));
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;
  if (hours === 0) return `${totalMinutes} min`;
  return minutes === 0 ? `${hours} h` : `${hours} h ${minutes} min`;
}

export default function CollectionGapBadge({ stats, tooltipsEnabled }: CollectionGapBadgeProps) {
  const tooltipId = useId();
  const triggerRef = useRef<HTMLButtonElement>(null);
  const tooltipRef = useRef<HTMLDivElement>(null);
  const closeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [tooltipOpen, setTooltipOpen] = useState(false);
  const [tooltipPosition, setTooltipPosition] = useState<TooltipPosition | null>(null);
  const gaps = [...new Map(
    stats
      .flatMap((stat) => stat.collection_gaps ?? [])
      .map((gap) => [`${gap.gap_start_at}:${gap.gap_end_at}`, gap]),
  ).values()].sort((first, second) => first.gap_start_at.localeCompare(second.gap_start_at));
  const gapCount = gaps.length;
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

  useEffect(() => () => {
    if (closeTimer.current !== null) clearTimeout(closeTimer.current);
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
      if (event.key === 'Escape') setTooltipOpen(false);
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
  }, [tooltipVisible, gapCount]);

  if (gapCount === 0) return null;

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        className="collection-gap-badge"
        aria-label={`Collecte interrompue : ${gapCount} interruption(s), afficher les détails`}
        aria-describedby={tooltipVisible ? tooltipId : undefined}
        aria-expanded={tooltipVisible}
        onMouseEnter={openTooltip}
        onMouseLeave={scheduleClose}
        onFocus={openTooltip}
        onBlur={scheduleClose}
        onClick={openTooltip}
      >
        {'\u23F8\uFE0F'} {gapCount}
      </button>
      {tooltipVisible && typeof document !== 'undefined' ? createPortal(
        <div
          ref={tooltipRef}
          id={tooltipId}
          className="hour-tooltip collection-gap-popover"
          role="tooltip"
          style={tooltipPosition
            ? { left: `${tooltipPosition.left}px`, top: `${tooltipPosition.top}px` }
            : { left: '-10000px', top: '-10000px', visibility: 'hidden' }}
          onMouseEnter={cancelClose}
          onMouseLeave={scheduleClose}
        >
          <div className="hour-tooltip-heading">
            <div>
              <span className="hour-tooltip-kicker">Suivi de la collecte</span>
              <strong>{gapCount} interruption{gapCount > 1 ? 's' : ''}</strong>
            </div>
          </div>
          <div className="collection-gap-popover-list">
            {gaps.map((gap: CollectionGap) => (
              <div
                className="hour-tooltip-collection-gap"
                key={`${gap.gap_start_at}:${gap.gap_end_at}`}
              >
                <strong>{collectionGapCauseLabel(gap)}</strong>
                <span>
                  Du {formatCaptureTime(gap.gap_start_at)} au {formatCaptureTime(gap.gap_end_at)}
                </span>
                <span>Durée : {formatGapDuration(gap.duration_seconds)}</span>
                <span>Les statistiques de ce créneau peuvent être incomplètes.</span>
              </div>
            ))}
          </div>
        </div>,
        document.body,
      ) : null}
    </>
  );
}