// Familles de lignes, d'après leur code : choix de la ligne et présentation.
export const LINE_GROUPS = [
  { id: 'tramway', label: 'Tramway' },
  { id: 'rhonexpress', label: 'Rhônexpress' },
  { id: 'c-lines', label: 'Lignes C (Chrono)' },
  { id: 'tb-lines', label: 'Trolleybus TB' },
  { id: 'bus', label: 'Bus' },
  { id: 'shuttles', label: 'Navettes' },
  { id: 'replacement-bus', label: 'Bus relais' },
  { id: 'coaches', label: 'Cars (codes d’exploitation)' },
  { id: 'other', label: 'Autres lignes' },
  { id: 'metro', label: 'Métro', noRealtime: true },
  { id: 'funicular', label: 'Funiculaire', noRealtime: true },
  { id: 'full-moon', label: 'Pleine Lune (nuit)', noRealtime: true },
  { id: 'river-shuttle', label: 'Navette fluviale', noRealtime: true },
  { id: 'school', label: 'Lignes scolaires', noRealtime: true },
] as const satisfies readonly { id: string; label: string; noRealtime?: boolean }[];

export type LineGroupId = (typeof LINE_GROUPS)[number]['id'];

/** Famille d'une ligne d'après son code (codes relevés dans le GTFS TCL de décembre 2026). */
export function getLineGroupId(lineId: string): LineGroupId {
  const normalizedLineId = lineId.trim().toUpperCase();

  if (/^[A-D]$/.test(normalizedLineId)) return 'metro';
  if (/^F\d+$/.test(normalizedLineId)) return 'funicular';
  if (/^T[1-9]$/.test(normalizedLineId) || normalizedLineId === 'TS') return 'tramway';
  if (normalizedLineId === 'RX') return 'rhonexpress';
  if (/^C\d+(EX)?$/.test(normalizedLineId)) return 'c-lines';
  if (/^TB\d+$/.test(normalizedLineId)) return 'tb-lines';
  if (/^PL\d+$/.test(normalizedLineId)) return 'full-moon';
  if (/^NAVI\d+$/.test(normalizedLineId)) return 'river-shuttle';
  if (/^N\d+$/.test(normalizedLineId)) return 'shuttles';
  if (/^BR/.test(normalizedLineId)) return 'replacement-bus';
  if (/^JD\d+$/.test(normalizedLineId)) return 'school';
  if (/^\d{4,}$/.test(normalizedLineId)) return 'coaches';
  // 2, 52EX, 104A, 106., T36, A32…
  if (/^(\d{1,3}|[AT]\d{2,3})[A-Z.]*$/.test(normalizedLineId)) return 'bus';

  return 'other';
}
