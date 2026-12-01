import type { CollectionGap } from '@/types';

const CAUSE_LABELS: Record<CollectionGap['cause'], string> = {
  collecte: 'Serveur ou collecteur arrêté',
  api: 'API Grand Lyon indisponible',
};

/** Libellé de la cause d'une coupure (anciennes données sans cause : arrêt de collecte). */
export function collectionGapCauseLabel(gap: CollectionGap): string {
  return CAUSE_LABELS[gap.cause] ?? CAUSE_LABELS.collecte;
}
