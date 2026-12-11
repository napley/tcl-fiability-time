import type { CollectionGap } from '@/types';

const CAUSE_LABELS: Record<CollectionGap['cause'], string> = {
  collecte: 'Serveur ou collecteur arrêté',
  api: 'API Grand Lyon indisponible',
  flux_vide: 'Flux temps réel vide alors que des courses sont prévues',
};

/** Libellé de la cause d'une coupure (anciennes données sans cause : arrêt de collecte). */
export function collectionGapCauseLabel(gap: CollectionGap): string {
  return causeLabel(gap.cause);
}

export function causeLabel(cause: CollectionGap['cause']): string {
  return CAUSE_LABELS[cause] ?? CAUSE_LABELS.collecte;
}
