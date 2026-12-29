'use client';

import { useCallback, useEffect, useId, useRef, useState } from 'react';
import type { LineOption } from '@/types';

interface LineSelectorProps {
  lines: LineOption[];
  value: string;
  onChange: (lineId: string) => void;
  onOpenChange?: (isOpen: boolean) => void;
  disabled?: boolean;
  /** Aucune ligne choisie : le bouton est mis en évidence pour inviter à en choisir une. */
  invite?: boolean;
}

// Ordre d'affichage : d'abord les familles qui publient des estimations temps réel (réseau
// lourd, bus, puis lignes spéciales), en dernier celles dont on sait que le flux n'en publie
// aucune (relevé du 27 et du 28/11/2026) : métro, funiculaire et Pleine Lune n'y ont que
// l'horaire théorique (`type` = `T`) ; navette fluviale et scolaires n'y figurent pas.
const LINE_GROUPS = [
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

type LineGroupId = (typeof LINE_GROUPS)[number]['id'];

/** Famille d'une ligne d'après son code (codes relevés dans le GTFS TCL de décembre 2026). */
function getLineGroupId(lineId: string): LineGroupId {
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

/** Ligne à prendre pour la recherche : celle qui a exactement ce nom, sinon la seule trouvée. */
function lineToSelect(found: LineOption[], search: string): string | null {
  const wanted = search.trim().toUpperCase();
  const exact = found.find(({ line_id }) => line_id.toUpperCase() === wanted);
  return exact?.line_id ?? (found.length === 1 ? found[0].line_id : null);
}

/** Choix de la ligne, en tête de page : tout le reste en dépend. */
export default function LineSelector({
  lines, value, onChange, onOpenChange, disabled = false, invite = false,
}: LineSelectorProps) {
  const [isOpen, setIsOpen] = useState(false);
  const [expandedGroup, setExpandedGroup] = useState<LineGroupId | null>(null);
  const [searchTerm, setSearchTerm] = useState('');
  const selectorRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const searchInputRef = useRef<HTMLInputElement>(null);
  const hasInitializedGroups = useRef(false);
  const menuId = useId();
  const groupedLines = LINE_GROUPS.map((group) => ({
    ...group,
    lines: lines
      .filter(({ line_id }) => getLineGroupId(line_id) === group.id)
      .sort((a, b) => a.line_id.localeCompare(b.line_id, 'fr', { numeric: true, sensitivity: 'base' })),
  })).filter((group) => group.lines.length > 0);
  const filteredGroups = groupedLines
    .map((group) => ({
      ...group,
      lines: group.lines.filter(({ line_id }) => line_id.toLocaleLowerCase('fr').includes(searchTerm.trim().toLocaleLowerCase('fr'))),
    }))
    .filter((group) => group.lines.length > 0);

  const updateOpenState = useCallback((isOpen: boolean) => {
    setIsOpen(isOpen);
    onOpenChange?.(isOpen);
  }, [onOpenChange]);

  const selectLine = (lineId: string) => {
    onChange(lineId);
    setSearchTerm('');
    updateOpenState(false);
    triggerRef.current?.focus();
  };

  useEffect(() => {
    if (!hasInitializedGroups.current && groupedLines.length > 0) {
      const selectedGroup = groupedLines.find((group) => group.lines.some(({ line_id }) => line_id === value));
      setExpandedGroup(selectedGroup?.id ?? groupedLines[0].id);
      hasInitializedGroups.current = true;
    }
  }, [groupedLines, value]);

  useEffect(() => {
    if (isOpen) searchInputRef.current?.focus();
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen) return;

    function closeOnOutsidePointer(event: PointerEvent) {
      if (event.target instanceof Node && !selectorRef.current?.contains(event.target)) {
        updateOpenState(false);
      }
    }

    function closeOnEscape(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        updateOpenState(false);
        triggerRef.current?.focus();
      }
    }

    document.addEventListener('pointerdown', closeOnOutsidePointer);
    document.addEventListener('keydown', closeOnEscape);
    return () => {
      document.removeEventListener('pointerdown', closeOnOutsidePointer);
      document.removeEventListener('keydown', closeOnEscape);
    };
  }, [isOpen, updateOpenState]);

  return (
    <div
      className="line-selector"
      ref={selectorRef}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
          updateOpenState(false);
        }
      }}
    >
      <button
        ref={triggerRef}
        type="button"
        className={`line-selector-trigger${invite && !isOpen ? ' is-inviting' : ''}`}
        aria-label={value ? `Ligne ${value}, changer de ligne` : 'Choisir une ligne'}
        aria-expanded={isOpen}
        aria-controls={menuId}
        disabled={disabled || lines.length === 0}
        onClick={() => updateOpenState(!isOpen)}
      >
        <svg className="line-selector-icon" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
          <circle cx="11" cy="11" r="7" />
          <path d="m20 20-4-4" />
        </svg>
        <span className="line-selector-value">{value ? `Ligne ${value}` : 'Choisir une ligne'}</span>
        {value ? <span className="line-selector-change">Changer</span> : null}
        <svg className={`line-selector-chevron${isOpen ? ' is-open' : ''}`} aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
          <path d="m6 9 6 6 6-6" />
        </svg>
      </button>
      <div id={menuId} className="line-selector-menu" hidden={!isOpen}>
        <div className="line-selector-search">
          <input
            ref={searchInputRef}
            type="search"
            aria-label="Rechercher une ligne"
            placeholder="Rechercher une ligne…"
            value={searchTerm}
            onChange={(event) => setSearchTerm(event.target.value)}
            onKeyDown={(event) => {
              // Entrée : la ligne tapée, ou la seule qui reste.
              if (event.key !== 'Enter' || !searchTerm.trim()) return;
              event.preventDefault();
              const match = lineToSelect(filteredGroups.flatMap((group) => group.lines), searchTerm);
              if (match) selectLine(match);
            }}
          />
          {searchTerm ? (
            <button
              type="button"
              className="line-selector-search-clear"
              aria-label="Effacer la recherche"
              title="Effacer la recherche"
              onClick={() => {
                setSearchTerm('');
                searchInputRef.current?.focus();
              }}
            >
              <svg aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
                <path d="M4 4l8 8M12 4l-8 8" />
              </svg>
            </button>
          ) : null}
        </div>
        {filteredGroups.length === 0 ? <p className="line-selector-empty">Aucune ligne trouvée.</p> : null}
        {filteredGroups.map((group) => (
          <details
            className="line-selector-group"
            key={group.id}
            open={searchTerm.trim() ? true : expandedGroup === group.id}
          >
            <summary
              onClick={(event) => {
                event.preventDefault();
                if (searchTerm.trim()) {
                  setSearchTerm('');
                  setExpandedGroup(group.id);
                  return;
                }
                setExpandedGroup((currentGroup) => currentGroup === group.id ? null : group.id);
              }}
            >
              <span>
                {group.label}
                {'noRealtime' in group ? (
                  <span className="line-selector-no-realtime"> · sans temps réel</span>
                ) : null}
              </span>
              <span className="line-selector-count">{group.lines.length}</span>
            </summary>
            <div className="line-selector-options">
              {group.lines.map(({ line_id }) => (
                <button
                  type="button"
                  className={`line-selector-option${line_id === value ? ' is-selected' : ''}`}
                  aria-current={line_id === value ? 'true' : undefined}
                  key={line_id}
                  onClick={() => selectLine(line_id)}
                >
                  <span>{line_id}</span>
                  {line_id === value ? <span aria-hidden="true">✓</span> : null}
                </button>
              ))}
            </div>
          </details>
        ))}
      </div>
    </div>
  );
}