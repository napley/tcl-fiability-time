'use client';

import { collectionGapCauseLabel } from '@/lib/collectionGaps';
import type { CollectionGap, HourlyStat } from '@/types';
import HoverPopover from './HoverPopover';

interface CollectionGapBadgeProps {
  stats: HourlyStat[];
  tooltipsEnabled: boolean;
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
  const gaps = [...new Map(
    stats
      .flatMap((stat) => stat.collection_gaps ?? [])
      .map((gap) => [`${gap.gap_start_at}:${gap.gap_end_at}`, gap]),
  ).values()].sort((first, second) => first.gap_start_at.localeCompare(second.gap_start_at));
  const gapCount = gaps.length;

  if (gapCount === 0) return null;

  return (
    <HoverPopover
      triggerClassName="collection-gap-badge"
      triggerLabel={`Collecte interrompue : ${gapCount} interruption(s), afficher les détails`}
      triggerContent={`${'\u23F8\uFE0F'} ${gapCount}`}
      popoverClassName="collection-gap-popover"
      tooltipsEnabled={tooltipsEnabled}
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
    </HoverPopover>
  );
}
