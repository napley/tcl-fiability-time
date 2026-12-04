'use client';

import { useCallback, useEffect, useState } from 'react';
import HourlyGrid from './HourlyGrid';
import DayPanel, { type DayPanelTarget } from './DayPanel';
import TripsPanel, { type TripsPanelTarget } from './TripsPanel';
import EndDatePicker from './EndDatePicker';
import LineSelector from './LineSelector';
import {
  DAY_ON_TIME_GREEN_MIN,
  DAY_ON_TIME_ORANGE_MIN,
  STATUS_COLORS,
  STATUS_LABELS,
  type DelayStatus,
} from '@/lib/delays';
import { MAX_PERIOD_DAYS, maxPeriodEnd, minPeriodStart } from '@/lib/period';
import type { HourlyStat, LineOption } from '@/types';

const LEGEND_ORDER: DelayStatus[] = ['bleu', 'vert', 'orange', 'rouge', 'indisponible'];
/** Libellés courts de la légende ; le libellé complet (STATUS_LABELS) s'affiche au survol. */
const LEGEND_SHORT_LABELS: Record<DelayStatus, string> = {
  bleu: 'Avance > 5 min',
  vert: '± 5 min',
  orange: '+5 à +15 min',
  rouge: 'Retard > 15 min',
  indisponible: 'Non estimé',
};
const GREEN_PERCENT = Math.round(DAY_ON_TIME_GREEN_MIN * 100);
const ORANGE_PERCENT = Math.round(DAY_ON_TIME_ORANGE_MIN * 100);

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
  // Panneau des courses d'un créneau : ouvert par un clic sur sa barre.
  const [tripsPanel, setTripsPanel] = useState<TripsPanelTarget | null>(null);
  const closeTripsPanel = useCallback(() => setTripsPanel(null), []);
  // Panneau d'une journée : ouvert par un clic sur l'en-tête du jour.
  const [dayPanel, setDayPanel] = useState<DayPanelTarget | null>(null);
  const closeDayPanel = useCallback(() => setDayPanel(null), []);

  useEffect(() => {
    const controller = new AbortController();

    /** Période de l'URL, raccourcie à MAX_PERIOD_DAYS jours (lien ancien ou modifié à la main). */
    function setInitialPeriod() {
      const from = getInitialDateParameter('from');
      const to = getInitialDateParameter('to');
      setDateFrom(from);
      setDateTo(from && to && to > maxPeriodEnd(from) ? maxPeriodEnd(from) : to);
    }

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
        // Sans paramètre `line` valide, aucune ligne : la vue invite à en choisir une.
        const initialLine = requestedLine && availableLines.some(({ line_id }) => line_id === requestedLine)
          ? requestedLine
          : '';

        setLines(availableLines);
        setSelectedLine(initialLine);
        setInitialPeriod();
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
          setInitialPeriod();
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

  // Statistiques de la ligne choisie (après réinitialisation, `stats` garde l'ancienne ligne).
  const lineStats = selectedLine ? stats : [];
  const availableDirections = [...new Set(lineStats.map((stat) => stat.direction_id))]
    .sort((a, b) => a.localeCompare(b, 'fr', { numeric: true }));
  const directions = selectedDirection && !availableDirections.includes(selectedDirection)
    ? [...availableDirections, selectedDirection].sort((a, b) => a.localeCompare(b, 'fr', { numeric: true }))
    : availableDirections;
  const visibleStats = selectedDirection
    ? lineStats.filter((stat) => stat.direction_id === selectedDirection)
    : lineStats;
  const showLineInvite = !loadingLines && !error && lines.length > 0 && !selectedLine;
  const alertCount = visibleStats.filter((stat) => stat.has_alert || stat.alerts?.length > 0).length;
  const hasActiveFilters = selectedLine !== ''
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
            setSelectedLine('');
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
          invite={showLineInvite}
        />
        <label className="field">
          Terminus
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
            <option value="">Tous les terminus</option>
            {directions.map((direction) => (
              <option key={direction} value={direction}>
                {direction}{availableDirections.includes(direction) ? '' : ' (aucune donnée)'}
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
              min={dateTo ? minPeriodStart(dateTo) : undefined}
              max={dateTo || undefined}
              onFocus={() => setNativeFilterOpen(true)}
              onBlur={() => setNativeFilterOpen(false)}
              onKeyDown={(event) => {
                if (event.key === 'Escape') setNativeFilterOpen(false);
              }}
              onChange={(event) => {
                const startDate = event.target.value;
                setDateFrom(startDate);
                // Période limitée à MAX_PERIOD_DAYS jours : la fin suit le début si besoin.
                if (startDate && dateTo && dateTo > maxPeriodEnd(startDate)) {
                  setDateTo(maxPeriodEnd(startDate));
                }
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
              maxDate={dateFrom ? maxPeriodEnd(dateFrom) : ''}
              open={endDatePickerOpen}
              disabled={loadingLines}
              onChange={setDateTo}
              onOpenChange={setEndDatePickerOpen}
            />
          </label>
          <span id="period-help" className="field-help">Bornes inclusives, {MAX_PERIOD_DAYS} jours au maximum (une date seule donne {MAX_PERIOD_DAYS} jours à partir d’elle ou jusqu’à elle). Laisser les deux dates vides pour afficher les {MAX_PERIOD_DAYS} dernières dates.</span>
        </fieldset>
      </div>

      {loadingLines ? <p className="status-message" role="status">Chargement des lignes…</p> : null}
      {error ? <p className="status-message status-error" role="alert">{error}</p> : null}
      {!loadingLines && lines.length === 0 && !error ? (
        <p className="status-message">Aucune ligne disponible. Importez d’abord des statistiques dans PostgreSQL.</p>
      ) : null}
      {showLineInvite ? (
        <div className="line-invite" role="status">
          <strong>Choisissez une ligne</strong>
          Sélectionnez une ligne dans le filtre « Ligne » ci-dessus pour afficher la ponctualité
          de ses courses, heure par heure, sur les {MAX_PERIOD_DAYS} dernières dates.
        </div>
      ) : null}

      <section className="legend" aria-label="Légende">
        <div className="legend-group">
          <h2 className="legend-title">Créneaux · retard médian à l’arrivée</h2>
          <ul className="legend-items">
            {LEGEND_ORDER.map((status) => (
              <li className="legend-item" key={status} title={STATUS_LABELS[status]}>
                <span className="legend-swatch" style={{ backgroundColor: STATUS_COLORS[status] }} />
                {LEGEND_SHORT_LABELS[status]}
              </li>
            ))}
            <li
              className="legend-item"
              title="Moins de la moitié des courses prévues ont une arrivée estimée : couleur peu fiable"
            >
              <span className="legend-swatch is-partial" style={{ backgroundColor: STATUS_COLORS.vert }} />
              Peu de données
            </li>
          </ul>
        </div>
        <div className="legend-group">
          <h2 className="legend-title">Journée · courses arrivées à l’heure</h2>
          <ul className="legend-items">
            <li className="legend-item">
              <span className="legend-dot" style={{ backgroundColor: STATUS_COLORS.vert }} />
              ≥ {GREEN_PERCENT} %
            </li>
            <li className="legend-item">
              <span className="legend-dot" style={{ backgroundColor: STATUS_COLORS.orange }} />
              {ORANGE_PERCENT}–{GREEN_PERCENT} %
            </li>
            <li className="legend-item">
              <span className="legend-dot" style={{ backgroundColor: STATUS_COLORS.rouge }} />
              &lt; {ORANGE_PERCENT} %
            </li>
            <li
              className="legend-item"
              title="Moins de la moitié des courses prévues ont une arrivée estimée : pourcentage peu fiable"
            >
              <span className="legend-dot is-partial" style={{ backgroundColor: STATUS_COLORS.vert }} />
              Peu de données
            </li>
          </ul>
        </div>
        <div className="legend-group">
          <h2 className="legend-title">Repères</h2>
          <ul className="legend-items">
            <li className="legend-item">
              <span className="legend-icon" aria-hidden="true">{'\u23F8\uFE0F'}</span>
              Collecte interrompue ou flux vide
            </li>
            <li className="legend-item">
              <span className="legend-icon" aria-hidden="true">{'\u26A0\uFE0F'}</span>
              Alerte trafic ({alertCount} créneau{alertCount > 1 ? 'x' : ''})
            </li>
            <li
              className="legend-item"
              title="Courses prévues, ou vues dans le flux si elles sont plus nombreuses"
            >
              <span className="legend-width" aria-hidden="true"><span /></span>
              Largeur = nombre de courses
            </li>
          </ul>
        </div>
      </section>

      {showLineInvite ? null : <HourlyGrid
        stats={visibleStats}
        loading={loadingStats}
        tooltipsEnabled={!lineSelectorOpen && !nativeFilterOpen && !endDatePickerOpen
          && tripsPanel === null && dayPanel === null}
        onOpenTrips={setTripsPanel}
        onOpenDay={setDayPanel}
      />}
      {tripsPanel ? (
        <TripsPanel
          key={`${tripsPanel.lineId}:${tripsPanel.serviceDate}:${tripsPanel.hour}`}
          {...tripsPanel}
          onClose={closeTripsPanel}
        />
      ) : null}
      {dayPanel ? (
        <DayPanel
          key={`${dayPanel.lineId}:${dayPanel.serviceDate}`}
          {...dayPanel}
          onClose={closeDayPanel}
        />
      ) : null}
    </section>
  );
}