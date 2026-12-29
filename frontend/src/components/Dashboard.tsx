'use client';

import { useCallback, useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react';
import HourlyGrid from './HourlyGrid';
import DayPanel, { type DayPanelTarget } from './DayPanel';
import TripsPanel, { type TripsPanelTarget } from './TripsPanel';
import EndDatePicker from './EndDatePicker';
import LinePresentation from './LinePresentation';
import LineSelector from './LineSelector';
import type { LineCard } from '@/lib/lineSummary';
import SlowSegments from './SlowSegments';
import {
  DAY_ON_TIME_GREEN_MIN,
  DAY_ON_TIME_ORANGE_MIN,
  STATUS_COLORS,
  STATUS_LABELS,
  type DelayStatus,
} from '@/lib/delays';
import {
  addDays,
  clampPeriod,
  COMPARE_PRESETS,
  daysBetween,
  MAX_PERIOD_DAYS,
  maxPeriodEnd,
  minPeriodStart,
  parseCompareOffset,
} from '@/lib/period';
import { audienceSignal, sendAudienceSignal } from '@/lib/audience';
import { KIND_PARAM } from '@/lib/networkSummary';
import { HOURLY_DETAIL_ID, LINE_CHANGE_EVENT, SITE_NAME, lineTitle } from '@/lib/seo';
import type { HourlyStat, LineOption, RemovedLineDay } from '@/types';

/** Temps laissé aux encarts pour se charger, à l'arrivée par un lien vers le détail. */
const DETAIL_SCROLL_MS = 8000;
const LEGEND_ORDER: DelayStatus[] = ['bleu', 'vert', 'orange', 'rouge', 'indisponible'];
/** Libellés courts de la légende ; le libellé complet (STATUS_LABELS) s'affiche au survol. */
const LEGEND_SHORT_LABELS: Record<DelayStatus, string> = {
  bleu: 'Avance > 5 min',
  vert: '± 5 min',
  orange: '+5 à +15 min',
  rouge: 'Retard > 15 min',
  indisponible: 'Inconnu',
};
const GREEN_PERCENT = Math.round(DAY_ON_TIME_GREEN_MIN * 100);
const ORANGE_PERCENT = Math.round(DAY_ON_TIME_ORANGE_MIN * 100);

interface LinesResponse {
  lines?: LineOption[];
  error?: string;
}

const COARSE_POINTER = '(pointer: coarse)';

function subscribeCoarsePointer(onChange: () => void) {
  const query = window.matchMedia(COARSE_POINTER);
  query.addEventListener('change', onChange);
  return () => query.removeEventListener('change', onChange);
}

/**
 * Écran tactile : la date de fin utilise le sélecteur natif du téléphone (roue iOS,
 * calendrier Android) plutôt que le calendrier maison. Faux au rendu serveur.
 */
function useCoarsePointer(): boolean {
  return useSyncExternalStore(
    subscribeCoarsePointer,
    () => window.matchMedia(COARSE_POINTER).matches,
    () => false,
  );
}

/**
 * Date de fin saisie dans le sélecteur natif, ramenée dans la période autorisée : iOS
 * n'applique pas toujours `min` et `max`.
 */
function clampEndDate(value: string, startDate: string): string {
  if (!value || !startDate) return value;
  if (value < startDate) return startDate;
  const maxEnd = maxPeriodEnd(startDate);
  return value > maxEnd ? maxEnd : value;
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

/**
 * Dates de service au format `AAAA-MM-JJ` : l'API les renvoie en horodatage
 * (`2026-12-03T00:00:00.000Z`), ce qui fausserait l'appariement des dates comparées.
 */
function withPlainServiceDates(stats: HourlyStat[]): HourlyStat[] {
  return stats.map((stat) => ({ ...stat, service_date: stat.service_date.slice(0, 10) }));
}

/**
 * Lien vers une course (`…&date=2026-12-04&hour=8&trip=<trip_id>`, ajouté par la vue d'une
 * course) : panneau du créneau ouvert directement sur elle. Null si le lien est incomplet.
 */
function getLinkedTrip(): { serviceDate: string; hour: number; tripId: string } | null {
  const serviceDate = getInitialDateParameter('date');
  const hour = getInitialUrlParameter('hour');
  const tripId = getInitialUrlParameter('trip');
  if (!serviceDate || !tripId || !/^\d{1,2}$/.test(hour) || Number(hour) > 23) return null;
  return { serviceDate, hour: Number(hour), tripId };
}

function formatShortDate(value: string): string {
  return new Intl.DateTimeFormat('fr-FR').format(new Date(`${value}T12:00:00`));
}

function updateFiltersInUrl(
  filters: { line: string; direction: string; from: string; to: string; compare: string },
) {
  const url = new URL(window.location.href);

  for (const [parameter, value] of Object.entries(filters)) {
    if (value) {
      url.searchParams.set(parameter, value);
    } else {
      url.searchParams.delete(parameter);
    }
  }

  // Filtre de l'accueil (NetworkCards), sans objet sur la page d'une ligne.
  if (filters.line) url.searchParams.delete(KIND_PARAM);

  window.history.replaceState(window.history.state, '', `${url.pathname}${url.search}${url.hash}`);
}

// Résumé de la ligne de l'URL, rendu côté serveur (référencement, `app/page.tsx`) : affiché
// tant que la ligne choisie est celle-là, masqué dès qu'on en change sans recharger la page.
export type InitialLineSummary = { lineId: string; card: LineCard | null };

interface DashboardProps {
  initialSummary?: InitialLineSummary | null;
  /** État du réseau, rendu par le serveur : affiché tant qu'aucune ligne n'est choisie. */
  overview?: ReactNode;
}

export default function Dashboard({ initialSummary = null, overview = null }: DashboardProps) {
  const [lines, setLines] = useState<LineOption[]>([]);
  const [selectedLine, setSelectedLine] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [selectedDirection, setSelectedDirection] = useState('');
  const [filtersInitialized, setFiltersInitialized] = useState(false);
  const [lineSelectorOpen, setLineSelectorOpen] = useState(false);
  const [nativeFilterOpen, setNativeFilterOpen] = useState(false);
  const [endDatePickerOpen, setEndDatePickerOpen] = useState(false);
  const [legendOpen, setLegendOpen] = useState(false);
  // Mobile : période et comparaison repliées derrière « Plus de filtres » (CSS) ; toujours visibles au-delà.
  const [moreFiltersOpen, setMoreFiltersOpen] = useState(false);
  const coarsePointer = useCoarsePointer();
  const [stats, setStats] = useState<HourlyStat[]>([]);
  // Comparaison : chaque date affichée face à la date décalée de compareOffset jours (0 : aucune).
  const [compareOffset, setCompareOffset] = useState(0);
  const [compareCustom, setCompareCustom] = useState(false);
  const [compareStats, setCompareStats] = useState<HourlyStat[] | null>(null);
  // Journées où la ligne a été retirée (plan de transport adapté) : aucune statistique ce jour-là.
  // Gardées avec leur requête : une autre ligne ou période ne réutilise pas l'ancienne réponse.
  const [removedResponse, setRemovedResponse] = useState<{ key: string; days: RemovedLineDay[] }>({ key: '', days: [] });
  const [loadingCompare, setLoadingCompare] = useState(false);
  const [compareError, setCompareError] = useState('');
  const [loadingLines, setLoadingLines] = useState(true);
  const [loadingStats, setLoadingStats] = useState(false);
  const [error, setError] = useState('');
  // Panneau des courses d'un créneau : ouvert par un clic sur sa barre.
  const [tripsPanel, setTripsPanel] = useState<TripsPanelTarget | null>(null);
  const closeTripsPanel = useCallback(() => setTripsPanel(null), []);
  // Panneau d'une journée : ouvert par un clic sur l'en-tête du jour.
  const [dayPanel, setDayPanel] = useState<DayPanelTarget | null>(null);
  const closeDayPanel = useCallback(() => setDayPanel(null), []);
  // Lien vers une course, lu une fois au chargement : ouvert dès que la ligne est choisie.
  const [linkedTrip, setLinkedTrip] = useState<ReturnType<typeof getLinkedTrip>>(null);
  // Résumé de la ligne : rendu par le serveur pour la ligne de l'URL, rechargé par
  // /api/lines/summary quand on change de ligne (`card` null : pas de données).
  const [lineSummary, setLineSummary] = useState<InitialLineSummary | null>(initialSummary);

  useEffect(() => {
    const controller = new AbortController();

    /** Période de l'URL, raccourcie à MAX_PERIOD_DAYS jours (lien ancien ou modifié à la main). */
    function setInitialPeriod() {
      const from = getInitialDateParameter('from');
      const to = getInitialDateParameter('to');
      setDateFrom(from);
      setDateTo(from && to && to > maxPeriodEnd(from) ? maxPeriodEnd(from) : to);
      const offset = parseCompareOffset(new URLSearchParams(window.location.search).get('compare'));
      setCompareOffset(offset);
      setCompareCustom(offset !== 0 && !COMPARE_PRESETS.some((preset) => preset.offset === offset));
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
        setLinkedTrip(initialLine ? getLinkedTrip() : null);
        setInitialPeriod();
        setSelectedDirection(
          requestedLine && requestedLine === initialLine
            ? searchParams.get('direction')?.trim() ?? ''
            : '',
        );
        setFiltersInitialized(true);
        sendAudienceSignal(audienceSignal('visite', initialLine));
      } catch (loadError) {
        if (!controller.signal.aborted) {
          setError(loadError instanceof Error ? loadError.message : 'Erreur de chargement des lignes.');
          setSelectedLine(new URLSearchParams(window.location.search).get('line')?.trim() ?? '');
          setInitialPeriod();
          setSelectedDirection(new URLSearchParams(window.location.search).get('direction')?.trim() ?? '');
          setFiltersInitialized(true);
          sendAudienceSignal(audienceSignal('visite', ''));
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
      compare: compareOffset ? String(compareOffset) : '',
    });
  }, [filtersInitialized, selectedLine, selectedDirection, dateFrom, dateTo, compareOffset]);

  // Lien vers le détail heure par heure : les encarts du dessus, chargés après la page, le repoussent
  // vers le bas. Il est ramené à l'écran à chaque changement de hauteur, tant que rien n'est touché.
  useEffect(() => {
    if (window.location.hash !== `#${HOURLY_DETAIL_ID}`) return;
    const observer = new ResizeObserver(() => {
      document.getElementById(HOURLY_DETAIL_ID)?.scrollIntoView({ block: 'start' });
    });
    const events = ['wheel', 'touchstart', 'pointerdown', 'keydown'] as const;
    const stop = () => {
      observer.disconnect();
      window.clearTimeout(timer);
      events.forEach((name) => window.removeEventListener(name, stop));
    };
    const timer = window.setTimeout(stop, DETAIL_SCROLL_MS);
    events.forEach((name) => window.addEventListener(name, stop, { passive: true }));
    observer.observe(document.body);
    return stop;
  }, []);

  // Mesure d'audience : une fois par ligne affichée, pas à chaque changement de filtre.
  const countedLine = useRef('');
  useEffect(() => {
    if (!filtersInitialized || !selectedLine || countedLine.current === selectedLine) return;
    countedLine.current = selectedLine;
    sendAudienceSignal(audienceSignal('ligne', selectedLine));
  }, [filtersInitialized, selectedLine]);

  // Titre de l'onglet : celui que le serveur donne à la page de la ligne (lib/seo.ts).
  useEffect(() => {
    if (filtersInitialized) {
      document.title = selectedLine ? lineTitle(selectedLine) : SITE_NAME;
      window.dispatchEvent(new CustomEvent(LINE_CHANGE_EVENT, { detail: selectedLine }));
    }
  }, [filtersInitialized, selectedLine]);

  useEffect(() => {
    if (!filtersInitialized || !selectedLine || lineSummary?.lineId === selectedLine) {
      return;
    }
    const controller = new AbortController();
    fetch(`/api/lines/summary?${new URLSearchParams({ line: selectedLine })}`, { signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) return;
        const data = await response.json() as InitialLineSummary;
        if (data.lineId === selectedLine) setLineSummary(data);
      })
      .catch(() => {
        // Résumé facultatif : la grille s'affiche sans lui.
      });
    return () => controller.abort();
  }, [filtersInitialized, selectedLine, lineSummary]);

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
        setStats(withPlainServiceDates(data));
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

  // Lien vers une course : statistiques de son créneau (la date peut être hors de la période
  // affichée), puis panneau du créneau ouvert sur la course (TripsPanel, HourTrips).
  useEffect(() => {
    if (!filtersInitialized || !linkedTrip || !selectedLine) {
      return;
    }

    const controller = new AbortController();
    const target = linkedTrip;
    const query = new URLSearchParams({ line: selectedLine, date: target.serviceDate });
    fetch(`/api/stats?${query.toString()}`, { signal: controller.signal })
      .then(async (response) => {
        const data = await response.json() as HourlyStat[] | { error?: string };
        return response.ok && Array.isArray(data) ? withPlainServiceDates(data) : [];
      })
      .catch(() => [] as HourlyStat[])
      .then((dayStats) => {
        if (controller.signal.aborted) return;
        setLinkedTrip(null);
        setTripsPanel({
          lineId: selectedLine,
          serviceDate: target.serviceDate,
          hour: target.hour,
          stats: dayStats.filter((stat) => stat.service_date === target.serviceDate
            && stat.hour_slot === target.hour
            && (!selectedDirection || stat.direction_id === selectedDirection)),
          tripId: target.tripId,
        });
      });
    return () => controller.abort();
  }, [filtersInitialized, linkedTrip, selectedLine, selectedDirection]);

  // Période de comparaison : les dates affichées, décalées de compareOffset jours.
  const displayedDates = [...new Set(stats.map((stat) => stat.service_date))].sort();
  const displayedFrom = displayedDates[0] ?? '';
  const displayedTo = displayedDates[displayedDates.length - 1] ?? '';
  const comparing = Boolean(selectedLine) && compareOffset !== 0 && displayedFrom !== '';
  const compareFrom = comparing ? addDays(displayedFrom, compareOffset) : '';
  const compareTo = comparing ? addDays(displayedTo, compareOffset) : '';

  // Période demandée (comme /api/stats), sinon à partir de la première date affichée : une
  // journée retirée après la dernière date calculée de la ligne apparaît aussi.
  const requestedPeriod = clampPeriod(dateFrom, dateTo);
  const removedFrom = requestedPeriod.from || displayedFrom;
  const removedTo = requestedPeriod.to;
  const removedKey = selectedLine && removedFrom && !loadingStats
    ? new URLSearchParams({ line: selectedLine, from: removedFrom, ...(removedTo ? { to: removedTo } : {}) }).toString()
    : '';
  const removedDays = removedKey && removedResponse.key === removedKey ? removedResponse.days : [];

  useEffect(() => {
    if (!removedKey) {
      return;
    }

    const controller = new AbortController();
    fetch(`/api/offer?${removedKey}`, { signal: controller.signal })
      .then(async (response) => {
        const data = await response.json() as RemovedLineDay[] | { error?: string };
        setRemovedResponse({ key: removedKey, days: response.ok && Array.isArray(data) ? data : [] });
      })
      .catch(() => {
        // Information secondaire : la grille reste affichée sans les journées retirées.
        if (!controller.signal.aborted) {
          setRemovedResponse({ key: removedKey, days: [] });
        }
      });
    return () => controller.abort();
  }, [removedKey]);

  useEffect(() => {
    if (!compareFrom || loadingStats) {
      return;
    }

    const controller = new AbortController();
    const query = new URLSearchParams({ line: selectedLine, from: compareFrom, to: compareTo });

    async function loadCompareStats() {
      setLoadingCompare(true);
      setCompareError('');
      try {
        const response = await fetch(`/api/stats?${query.toString()}`, { signal: controller.signal });
        const data = await response.json() as HourlyStat[] | { error?: string };
        if (!response.ok || !Array.isArray(data)) {
          throw new Error(!Array.isArray(data) ? data.error ?? 'Impossible de charger la comparaison.' : 'Réponse API invalide.');
        }
        setCompareStats(withPlainServiceDates(data));
      } catch (loadError) {
        if (!controller.signal.aborted) {
          setCompareStats([]);
          setCompareError(loadError instanceof Error ? loadError.message : 'Erreur de chargement de la comparaison.');
        }
      } finally {
        if (!controller.signal.aborted) {
          setLoadingCompare(false);
        }
      }
    }

    void loadCompareStats();
    return () => controller.abort();
  }, [selectedLine, compareFrom, compareTo, loadingStats]);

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
  // Avant la lecture de l'URL par le navigateur : la ligne rendue par le serveur.
  const shownLine = filtersInitialized ? selectedLine : initialSummary?.lineId ?? '';
  const visibleCompareStats = comparing && compareStats
    ? compareStats.filter((stat) => !selectedDirection || stat.direction_id === selectedDirection)
    : null;
  const hasActiveFilters = compareOffset !== 0
    || selectedDirection !== ''
    || dateFrom !== ''
    || dateTo !== '';

  return (
    <section className="dashboard-card" aria-label="Statistiques horaires">
      <LineSelector
        lines={lines}
        value={shownLine}
        onOpenChange={setLineSelectorOpen}
        onChange={(lineId) => {
          setSelectedLine(lineId);
          setSelectedDirection('');
        }}
        disabled={loadingLines}
        invite={!loadingLines && lines.length > 0 && !shownLine}
      />

      {loadingLines ? <p className="status-message" role="status">Chargement des lignes…</p> : null}
      {error ? <p className="status-message status-error" role="alert">{error}</p> : null}
      {!loadingLines && lines.length === 0 && !error ? (
        <p className="status-message">Aucune ligne disponible. Importez d’abord des statistiques dans PostgreSQL.</p>
      ) : null}

      {shownLine ? null : overview}
      {lineSummary?.card && (!filtersInitialized || selectedLine === lineSummary.lineId)
        ? <LinePresentation card={lineSummary.card} /> : null}
      {filtersInitialized && selectedLine ? <SlowSegments key={selectedLine} lineId={selectedLine} /> : null}
      {/* Sans ligne, ni filtres, ni légende, ni grille : il n'y a encore rien à filtrer. */}
      {shownLine ? (
        <section id={HOURLY_DETAIL_ID} className="hourly-detail" aria-labelledby="hourly-detail-title">
        <h2 id="hourly-detail-title">Détail heure par heure</h2>
        <p className="hourly-detail-intro">
          Comment la ligne a-t-elle roulé, jour après jour ? Chaque barre est une heure de la journée : plus
          elle est large, plus il y a de courses, et sa couleur dit si elles sont arrivées à l’heure.
          Choisissez une barre pour voir ses courses, ou un jour pour la journée entière.
        </p>
        <div className={`toolbar${moreFiltersOpen ? ' is-more-open' : ''}`}>
          <button
            className="reset-filters-button"
            type="button"
            aria-label="Réinitialiser les filtres"
            title="Réinitialiser les filtres"
            onClick={() => {
              setSelectedDirection('');
              setCompareOffset(0);
              setCompareCustom(false);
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
          <button
            type="button"
            className="more-filters-toggle"
            aria-expanded={moreFiltersOpen}
            aria-controls="period-filter compare-filter"
            onClick={() => setMoreFiltersOpen((open) => !open)}
          >
            Plus de filtres
            {(() => {
              const active = (dateFrom || dateTo ? 1 : 0) + (compareOffset !== 0 ? 1 : 0);
              return active ? <span className="more-filters-count"> · {active} actif{active > 1 ? 's' : ''}</span> : null;
            })()}
            <span className="more-filters-hint">période, comparaison</span>
          </button>
          <div id="period-filter" className="filter period-filter" role="group" aria-labelledby="period-label" aria-describedby="period-help">
            <span id="period-label" className="filter-label">Période de service</span>
            <div className="filter-controls">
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
                  // Calendrier maison seulement : le sélecteur natif ne s'ouvre pas sans geste.
                  setEndDatePickerOpen(Boolean(startDate) && !coarsePointer);
                }}
                aria-label="Date de début de la période"
                title="Date de début"
                disabled={loadingLines}
              />
              <span className="filter-separator" aria-hidden="true">→</span>
              {coarsePointer ? (
                <input
                  type="date"
                  value={dateTo}
                  min={dateFrom || undefined}
                  max={dateFrom ? maxPeriodEnd(dateFrom) : undefined}
                  onFocus={() => setNativeFilterOpen(true)}
                  onBlur={() => setNativeFilterOpen(false)}
                  onChange={(event) => {
                    setDateTo(clampEndDate(event.target.value, dateFrom));
                    setNativeFilterOpen(false);
                  }}
                  aria-label="Date de fin de la période"
                  title="Date de fin"
                  disabled={loadingLines}
                />
              ) : (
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
              )}
            </div>
          </div>
          <div id="compare-filter" className="filter compare-filter" role="group" aria-labelledby="compare-label" aria-describedby="compare-help">
            <span id="compare-label" className="filter-label">Comparer avec</span>
            <div className="filter-controls">
              <select
                aria-labelledby="compare-label"
                value={compareCustom ? 'custom' : String(compareOffset)}
                onFocus={() => setNativeFilterOpen(true)}
                onBlur={() => setNativeFilterOpen(false)}
                onChange={(event) => {
                  const { value } = event.target;
                  setNativeFilterOpen(false);
                  if (value === 'custom') {
                    setCompareCustom(true);
                    setCompareOffset((offset) => offset || -7);
                    return;
                  }
                  setCompareCustom(false);
                  setCompareOffset(Number(value));
                }}
                disabled={loadingLines || !selectedLine}
              >
                <option value="0">Aucune comparaison</option>
                {COMPARE_PRESETS.map((preset) => (
                  <option key={preset.offset} value={preset.offset}>{preset.label}</option>
                ))}
                <option value="custom">Autre date…</option>
              </select>
              {compareCustom && displayedFrom ? (
                <input
                  type="date"
                  value={addDays(displayedFrom, compareOffset)}
                  max={addDays(displayedFrom, -1)}
                  onFocus={() => setNativeFilterOpen(true)}
                  onBlur={() => setNativeFilterOpen(false)}
                  onChange={(event) => {
                    const offset = event.target.value ? daysBetween(displayedFrom, event.target.value) : 0;
                    if (offset < 0) setCompareOffset(offset);
                  }}
                  aria-label="Date de début de la période de comparaison"
                  title="Début de la comparaison"
                />
              ) : null}
            </div>
          </div>
          <div className="filter-hints">
            <span id="period-help">
              Période : {MAX_PERIOD_DAYS} jours au plus ; sans date, les {MAX_PERIOD_DAYS} dernières.
            </span>
            <span id="compare-help">
              {comparing
                ? `Comparaison : barre pâle, même heure du ${formatShortDate(compareFrom)}`
                  + `${compareFrom !== compareTo ? ` au ${formatShortDate(compareTo)}` : ''}.`
                  + (compareOffset % 7 !== 0
                    ? ` Décalage de ${-compareOffset} jours : les jours de la semaine ne correspondent pas.`
                    : '')
                : 'Comparaison : chaque jour face au même jour d’une autre période.'}
            </span>
          </div>
        </div>

        {comparing && compareError ? (
          <p className="status-message status-error" role="alert">Comparaison : {compareError}</p>
        ) : null}

        {/* Sur mobile, légende repliée derrière ce bouton (CSS) ; toujours visible au-delà. */}
        <button
          type="button"
          className="legend-toggle"
          aria-expanded={legendOpen}
          aria-controls="dashboard-legend"
          onClick={() => setLegendOpen((open) => !open)}
        >
          Légende
        </button>
        <section id="dashboard-legend" className={`legend${legendOpen ? ' is-open' : ''}`} aria-label="Légende">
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
                title="Moins de la moitié des courses prévues ont une arrivée connue : couleur peu fiable"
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
                title="Moins de la moitié des courses prévues ont une arrivée connue : pourcentage peu fiable"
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
                Alerte trafic
              </li>
              {comparing ? (
                <li className="legend-item" title="Même heure de la période de comparaison, sous la barre de la date affichée">
                  <span className="legend-swatch is-compared" style={{ backgroundColor: STATUS_COLORS.vert }} aria-hidden="true" />
                  Barre pâle : comparaison (−{-compareOffset} j)
                </li>
              ) : null}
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

        <HourlyGrid
          stats={visibleStats}
          loading={loadingStats}
          tooltipsEnabled={!lineSelectorOpen && !nativeFilterOpen && !endDatePickerOpen
            && tripsPanel === null && dayPanel === null}
          onOpenTrips={setTripsPanel}
          onOpenDay={setDayPanel}
          compareStats={visibleCompareStats}
          compareOffsetDays={comparing ? compareOffset : 0}
          compareLoading={loadingCompare}
          removedDays={removedDays}
        />
        </section>
      ) : null}
      {tripsPanel ? (
        <TripsPanel
          key={`${tripsPanel.lineId}:${tripsPanel.serviceDate}:${tripsPanel.hour}:${tripsPanel.tripId ?? ''}`}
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