'use client';

import { useEffect, useState } from 'react';
import HourlyGrid from './HourlyGrid';
import EndDatePicker from './EndDatePicker';
import LineSelector from './LineSelector';
import { STATUS_COLORS, STATUS_LABELS, type DelayStatus } from '@/lib/delays';
import type { HourlyStat, LineOption } from '@/types';

const LEGEND_ORDER: DelayStatus[] = ['bleu', 'vert', 'orange', 'rouge', 'indisponible'];

interface LinesResponse {
  lines?: LineOption[];
  error?: string;
}

function getInitialUrlParameter(name: string) {
  if (typeof window === 'undefined') {
    return '';
  }

  return new URLSearchParams(window.location.search).get(name)?.trim() ?? '';
}

function getInitialDateParameter(name: string) {
  const value = getInitialUrlParameter(name);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) {
    return '';
  }

  const date = new Date(`${value}T00:00:00.000Z`);
  return Number.isNaN(date.getTime()) || date.toISOString().slice(0, 10) !== value ? '' : value;
}

function updateFiltersInUrl(filters: { line: string; direction: string; from: string; to: string }) {
  const url = new URL(window.location.href);

  for (const [parameter, value] of Object.entries(filters)) {
    if (value) {
      url.searchParams.set(parameter, value);
    } else {
      url.searchParams.delete(parameter);
    }
  }

  window.history.replaceState(window.history.state, '', `${url.pathname}${url.search}${url.hash}`);
}

export default function Dashboard() {
  const [lines, setLines] = useState<LineOption[]>([]);
  const [selectedLine, setSelectedLine] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [selectedDirection, setSelectedDirection] = useState('');
  const [filtersInitialized, setFiltersInitialized] = useState(false);
  const [lineSelectorOpen, setLineSelectorOpen] = useState(false);
  const [nativeFilterOpen, setNativeFilterOpen] = useState(false);
  const [endDatePickerOpen, setEndDatePickerOpen] = useState(false);
  const [stats, setStats] = useState<HourlyStat[]>([]);
  const [loadingLines, setLoadingLines] = useState(true);
  const [loadingStats, setLoadingStats] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    const controller = new AbortController();

    async function loadLines() {
      try {
        const response = await fetch('/api/lines', { signal: controller.signal });
        const data = await response.json() as LinesResponse;
        if (!response.ok) {
          throw new Error(data.error ?? 'Impossible de charger les lignes.');
        }

        const availableLines = data.lines ?? [];
        const searchParams = new URLSearchParams(window.location.search);
        const requestedLine = searchParams.get('line')?.trim() ?? '';
        const initialLine = requestedLine && availableLines.some(({ line_id }) => line_id === requestedLine)
          ? requestedLine
          : availableLines[0]?.line_id ?? '';

        setLines(availableLines);
        setSelectedLine(initialLine);
        setDateFrom(getInitialDateParameter('from'));
        setDateTo(getInitialDateParameter('to'));
        setSelectedDirection(
          requestedLine && requestedLine === initialLine
            ? searchParams.get('direction')?.trim() ?? ''
            : '',
        );
        setFiltersInitialized(true);
      } catch (loadError) {
        if (!controller.signal.aborted) {
          setError(loadError instanceof Error ? loadError.message : 'Erreur de chargement des lignes.');
          setSelectedLine(new URLSearchParams(window.location.search).get('line')?.trim() ?? '');
          setDateFrom(getInitialDateParameter('from'));
          setDateTo(getInitialDateParameter('to'));
          setSelectedDirection(new URLSearchParams(window.location.search).get('direction')?.trim() ?? '');
          setFiltersInitialized(true);
        }
      } finally {
        if (!controller.signal.aborted) {
          setLoadingLines(false);
        }
      }
    }

    void loadLines();
    return () => controller.abort();
  }, []);

  useEffect(() => {
    if (!filtersInitialized) {
      return;
    }

    updateFiltersInUrl({
      line: selectedLine,
      direction: selectedDirection,
      from: dateFrom,
      to: dateTo,
    });
  }, [filtersInitialized, selectedLine, selectedDirection, dateFrom, dateTo]);

  useEffect(() => {
    if (!selectedLine) {
      return;
    }

    const controller = new AbortController();
    const query = new URLSearchParams({ line: selectedLine });
    if (dateFrom) {
      query.set('from', dateFrom);
    }
    if (dateTo) {
      query.set('to', dateTo);
    }

    async function loadStats() {
      setLoadingStats(true);
      setError('');
      try {
        const response = await fetch(`/api/stats?${query.toString()}`, { signal: controller.signal });
        const data = await response.json() as HourlyStat[] | { error?: string };
        if (!response.ok || !Array.isArray(data)) {
          throw new Error(!Array.isArray(data) ? data.error ?? 'Impossible de charger les statistiques.' : 'Réponse API invalide.');
        }
        setStats(data);
      } catch (loadError) {
        if (!controller.signal.aborted) {
          setStats([]);
          setError(loadError instanceof Error ? loadError.message : 'Erreur de chargement des statistiques.');
        }
      } finally {
        if (!controller.signal.aborted) {
          setLoadingStats(false);
        }
      }
    }

    void loadStats();
    return () => controller.abort();
  }, [selectedLine, dateFrom, dateTo]);

  const availableDirections = [...new Set(stats.map((stat) => stat.direction_id))]
    .sort((a, b) => a.localeCompare(b, 'fr', { numeric: true }));
  const directions = selectedDirection && !availableDirections.includes(selectedDirection)
    ? [...availableDirections, selectedDirection].sort((a, b) => a.localeCompare(b, 'fr', { numeric: true }))
    : availableDirections;
  const visibleStats = selectedDirection
    ? stats.filter((stat) => stat.direction_id === selectedDirection)
    : stats;
  const alertCount = visibleStats.filter((stat) => stat.has_alert || stat.alerts?.length > 0).length;
  const hasActiveFilters = selectedLine !== (lines[0]?.line_id ?? '')
    || selectedDirection !== ''
    || dateFrom !== ''
    || dateTo !== '';

  return (
    <section className="dashboard-card" aria-label="Statistiques horaires">
      <div className="toolbar">
        <button
          className="reset-filters-button"
          type="button"
          aria-label="Réinitialiser les filtres"
          title="Réinitialiser les filtres"
          onClick={() => {
            setSelectedLine(lines[0]?.line_id ?? '');
            setSelectedDirection('');
            setDateFrom('');
            setDateTo('');
          }}
          disabled={loadingLines || !hasActiveFilters}
        >
          <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
            <path d="M3 12a9 9 0 1 0 2.64-6.36L3 8" />
            <path d="M3 3v5h5" />
          </svg>
        </button>
        <LineSelector
          lines={lines}
          value={selectedLine}
          onOpenChange={setLineSelectorOpen}
          onChange={(lineId) => {
            setSelectedLine(lineId);
            setSelectedDirection('');
          }}
          disabled={loadingLines}
        />
        <label className="field">
          Sens de circulation
          <select
            value={selectedDirection}
            onFocus={() => setNativeFilterOpen(true)}
            onBlur={() => setNativeFilterOpen(false)}
            onKeyDown={(event) => {
              if (event.key === 'Escape') setNativeFilterOpen(false);
            }}
            onChange={(event) => {
              setSelectedDirection(event.target.value);
              setNativeFilterOpen(false);
            }}
            disabled={loadingStats || (directions.length === 0 && !selectedDirection)}
          >
            <option value="">Tous les sens</option>
            {directions.map((direction) => (
              <option key={direction} value={direction}>
                Sens {direction}{availableDirections.includes(direction) ? '' : ' (aucune donnée)'}
              </option>
            ))}
          </select>
        </label>
        <fieldset className="period-filter" aria-describedby="period-help">
          <legend>Période de service</legend>
          <label className="field">
            Du
            <input
              type="date"
              value={dateFrom}
              max={dateTo || undefined}
              onFocus={() => setNativeFilterOpen(true)}
              onBlur={() => setNativeFilterOpen(false)}
              onKeyDown={(event) => {
                if (event.key === 'Escape') setNativeFilterOpen(false);
              }}
              onChange={(event) => {
                const startDate = event.target.value;
                setDateFrom(startDate);
                setNativeFilterOpen(false);
                setEndDatePickerOpen(Boolean(startDate));
              }}
              aria-label="Date de début de la période"
              disabled={loadingLines}
            />
          </label>
          <label className="field">
            Au
            <EndDatePicker
              key={dateFrom}
              value={dateTo}
              minDate={dateFrom}
              open={endDatePickerOpen}
              disabled={loadingLines}
              onChange={setDateTo}
              onOpenChange={setEndDatePickerOpen}
            />
          </label>
          <span id="period-help" className="field-help">Bornes inclusives. Laisser les deux dates vides pour afficher les 15 dernières dates.</span>
        </fieldset>
      </div>

      {loadingLines ? <p className="status-message" role="status">Chargement des lignes…</p> : null}
      {error ? <p className="status-message status-error" role="alert">{error}</p> : null}
      {!loadingLines && lines.length === 0 && !error ? (
        <p className="status-message">Aucune ligne disponible. Importez d’abord des statistiques dans PostgreSQL.</p>
      ) : null}

      <div className="legend" aria-label="Légende des couleurs">
        {LEGEND_ORDER.map((status) => (
          <span className="legend-item" key={status}>
            <span className="legend-swatch" style={{ backgroundColor: STATUS_COLORS[status] }} />
            {STATUS_LABELS[status]}
          </span>
        ))}
        <span className="legend-item">
          <span className="legend-swatch is-partial" style={{ backgroundColor: STATUS_COLORS.vert }} />
          Hachures : moins de la moitié des courses prévues ont une arrivée estimée (couleur peu fiable)
        </span>
        <span className="legend-item">
          Pastille du jour : courses arrivées à l’heure (±5 min) ≥ 90 % vert, 75–90 % orange, &lt; 75 % rouge
        </span>
        <span className="legend-item">Dans le popover, la durée totale est colorée selon son écart au GTFS.</span>
        <span className="legend-item">Largeur de la barre = courses par heure (prévues, ou vues dans le flux si plus nombreuses)</span>
        <span>{alertCount} créneau(x) avec alerte</span>
      </div>

      <HourlyGrid
        stats={visibleStats}
        loading={loadingStats}
        tooltipsEnabled={!lineSelectorOpen && !nativeFilterOpen && !endDatePickerOpen}
      />
    </section>
  );
}