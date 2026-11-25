'use client';

import { useEffect, useState } from 'react';
import HourlyGrid from './HourlyGrid';
import LineSelector from './LineSelector';
import type { HourlyStat, LineOption } from '@/types';

interface LinesResponse {
  lines?: LineOption[];
  error?: string;
}

function updateSelectedLineInUrl(lineId: string) {
  const url = new URL(window.location.href);
  if (lineId) {
    url.searchParams.set('line', lineId);
  } else {
    url.searchParams.delete('line');
  }

  window.history.replaceState(window.history.state, '', `${url.pathname}${url.search}${url.hash}`);
}

export default function Dashboard() {
  const [lines, setLines] = useState<LineOption[]>([]);
  const [selectedLine, setSelectedLine] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [selectedDirection, setSelectedDirection] = useState('');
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
        const requestedLine = new URLSearchParams(window.location.search).get('line');
        const initialLine = requestedLine && availableLines.some(({ line_id }) => line_id === requestedLine)
          ? requestedLine
          : availableLines[0]?.line_id ?? '';

        setLines(availableLines);
        setSelectedLine(initialLine);
        updateSelectedLineInUrl(initialLine);
      } catch (loadError) {
        if (!controller.signal.aborted) {
          setError(loadError instanceof Error ? loadError.message : 'Erreur de chargement des lignes.');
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

  const directions = [...new Set(stats.map((stat) => stat.direction_id))]
    .sort((a, b) => a.localeCompare(b, 'fr', { numeric: true }));
  const activeDirection = directions.includes(selectedDirection) ? selectedDirection : '';
  const visibleStats = activeDirection
    ? stats.filter((stat) => stat.direction_id === activeDirection)
    : stats;
  const alertCount = visibleStats.filter((stat) => stat.has_alert || stat.alerts?.length > 0).length;

  return (
    <section className="dashboard-card" aria-label="Statistiques horaires">
      <div className="toolbar">
        <LineSelector
          lines={lines}
          value={selectedLine}
          onChange={(lineId) => {
            setSelectedLine(lineId);
            setSelectedDirection('');
            updateSelectedLineInUrl(lineId);
          }}
          disabled={loadingLines}
        />
        <label className="field">
          Sens de circulation
          <select
            value={activeDirection}
            onChange={(event) => setSelectedDirection(event.target.value)}
            disabled={loadingStats || directions.length === 0}
          >
            <option value="">Tous les sens</option>
            {directions.map((direction) => (
              <option key={direction} value={direction}>Sens {direction}</option>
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
              onChange={(event) => setDateFrom(event.target.value)}
              aria-label="Date de début de la période"
            />
          </label>
          <label className="field">
            Au
            <input
              type="date"
              value={dateTo}
              min={dateFrom || undefined}
              onChange={(event) => setDateTo(event.target.value)}
              aria-label="Date de fin de la période"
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
        <span className="legend-item"><span className="legend-swatch" style={{ backgroundColor: '#3b82f6' }} />Plus de 5 min gagnées</span>
        <span className="legend-item"><span className="legend-swatch" style={{ backgroundColor: '#22c55e' }} />Écart de durée entre −5 et +5 min</span>
        <span className="legend-item"><span className="legend-swatch" style={{ backgroundColor: '#f97316' }} />Durée allongée de plus de 5 à 15 min</span>
        <span className="legend-item"><span className="legend-swatch" style={{ backgroundColor: '#ef4444' }} />Durée allongée de plus de 15 min</span>
        <span className="legend-item"><span className="legend-swatch" style={{ backgroundColor: '#94a3b8' }} />Durée non estimable</span>
        <span className="legend-item">Largeur de la barre = courses par heure</span>
        <span>{alertCount} créneau(x) avec alerte</span>
      </div>

      <HourlyGrid stats={visibleStats} loading={loadingStats} />
    </section>
  );
}