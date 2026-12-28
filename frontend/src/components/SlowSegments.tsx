'use client';

import dynamic from 'next/dynamic';
import { useEffect, useRef, useState } from 'react';
import { summaryPeriod } from '@/lib/lineSummary';
import {
  CALM_HOURS,
  EVENING_PEAK,
  formatLostTime,
  formatRunTime,
  MORNING_PEAK,
  slowdownLevel,
  slowdownsHeadline,
  slowSegmentsHeadline,
} from '@/lib/slowSegments';
import { sectionKey } from '@/lib/slowSegmentsMap';
import { driftClass } from '@/lib/tripStops';
import type { EmptyGroupReason, SlowdownGroup, SlowSegmentGroup, SlowSegmentsResponse } from '@/types';

// Chargée au premier clic, comme la carte d'une course : MapLibre n'alourdit pas la page.
const SlowSegmentsMap = dynamic(() => import('./SlowSegmentsMap'), {
  ssr: false,
  loading: () => <p className="status-message" role="status">Chargement de la carte…</p>,
});

const MORNING_LABEL = `${MORNING_PEAK.from} h–${MORNING_PEAK.to} h`;
const CALM_LABEL = 'Calme';
const EVENING_LABEL = `${EVENING_PEAK.from} h–${EVENING_PEAK.to} h`;

function periodText(data: SlowSegmentsResponse): string {
  if (!data.firstDate || !data.lastDate) return '';
  const period = summaryPeriod({ firstDate: data.firstDate, lastDate: data.lastDate });
  const holidays = data.schoolHolidayCount > 0 ? `, dont ${data.schoolHolidayCount} de vacances scolaires` : '';
  return `Du lundi au vendredi, ${period} (${data.dayCount} journée${data.dayCount > 1 ? 's' : ''}${holidays}).`;
}

export type SlowView = 'slowdown' | 'schedule';

const VIEW_LABELS: Record<SlowView, string> = {
  slowdown: 'Ralentissements',
  schedule: 'Retard sur l’horaire',
};

interface CardRow {
  key: string;
  name: string;
  values: { label: string; text: string; className: string }[];
}

/** Lignes d'un bloc : temps de parcours réels, ou temps perdu sur l'horaire. */
function slowdownRows(group: SlowdownGroup): CardRow[] {
  return group.segments.map((segment) => ({
    key: sectionKey(segment),
    name: `${segment.from_name} → ${segment.to_name}`,
    values: [
      { label: CALM_LABEL, text: formatRunTime(segment.calm_sec), className: '' },
      ...([[MORNING_LABEL, segment.morning_sec], [EVENING_LABEL, segment.evening_sec]] as const).map(([label, seconds]) => ({
        label, text: formatRunTime(seconds), className: slowdownLevel(segment.calm_sec, seconds),
      })),
    ],
  }));
}

function scheduleRows(group: SlowSegmentGroup): CardRow[] {
  return group.segments.map((segment) => ({
    key: sectionKey(segment),
    name: `${segment.from_name} → ${segment.to_name}`,
    values: ([
      ['Journée', segment.mean_sec], [MORNING_LABEL, segment.morning_sec], [EVENING_LABEL, segment.evening_sec],
    ] as const).map(([label, seconds]) => ({ label, text: formatLostTime(seconds), className: driftClass(seconds) })),
  }));
}

const HEADINGS: Record<SlowView, string[]> = {
  slowdown: [CALM_LABEL, MORNING_LABEL, EVENING_LABEL],
  schedule: ['Journée', MORNING_LABEL, EVENING_LABEL],
};

/** Bloc d'un terminus sans tronçon retenu : pourquoi. */
function emptyText(view: SlowView, reason: EmptyGroupReason | undefined): string {
  if (reason?.kind === 'shared') return `Tronçons communs avec le sens vers ${reason.direction_id} : voir son bloc.`;
  if (reason?.kind === 'insufficient') return 'Pas assez de passages mesurés pour le dire.';
  return view === 'slowdown' ? 'Aucun ralentissement marqué dans ce sens.' : 'Aucun retard marqué dans ce sens.';
}

interface GroupCardProps {
  lineId: string;
  view: SlowView;
  group: SlowSegmentGroup | SlowdownGroup;
  rows: CardRow[];
  mapOpen: boolean;
  onMapOpen: (open: boolean) => void;
}

/** Bloc d'un terminus : ses tronçons et, à la demande, la carte de ce sens. */
function GroupCard({ lineId, view, group, rows, mapOpen, onMapOpen }: GroupCardProps) {
  const [selected, setSelected] = useState<string | null>(null);
  const mapRef = useRef<HTMLDivElement>(null);

  // Tronçon choisi dans la liste : la carte s'ouvre dessus, ramenée à l'écran si elle en est sortie.
  const showOnMap = (key: string) => {
    setSelected(key);
    onMapOpen(true);
    requestAnimationFrame(() => mapRef.current?.scrollIntoView({ block: 'nearest' }));
  };

  return (
    <div className="slow-segments-group">
      <div className="slow-segments-row is-head">
        <h3>Vers {group.direction_id}</h3>
        {rows.length > 0 ? (
          <div className="slow-segments-values" aria-hidden="true">
            {HEADINGS[view].map((label) => <span key={label}>{label}</span>)}
          </div>
        ) : null}
      </div>
      {rows.length === 0 ? <p className="slow-segments-empty">{emptyText(view, group.empty)}</p> : null}
      <ul>
        {rows.map((row) => (
          <li key={row.key} className={`slow-segments-row${mapOpen && selected === row.key ? ' is-selected' : ''}`}>
            <button
              type="button"
              className="slow-segments-name"
              title="Voir ce tronçon sur la carte"
              onClick={() => showOnMap(row.key)}
            >
              {row.name}
            </button>
            <div className="slow-segments-values">
              {row.values.map(({ label, text, className }) => (
                <span key={label} className={`slow-segments-value ${className}`}>
                  <span className="visually-hidden">{label} : </span>
                  {text}
                </span>
              ))}
            </div>
          </li>
        ))}
      </ul>
      <button
        type="button"
        className="slow-segments-map-toggle"
        aria-expanded={mapOpen}
        aria-label={`${mapOpen ? 'Masquer' : 'Voir'} la carte vers ${group.direction_id}`}
        onClick={() => {
          onMapOpen(!mapOpen);
          setSelected(null);
        }}
      >
        {mapOpen ? 'Masquer la carte' : view === 'slowdown' ? 'Voir la carte des vitesses' : 'Voir la carte'}
      </button>
      <div ref={mapRef}>
        {mapOpen ? (
          <SlowSegmentsMap lineId={lineId} view={view} group={group} selected={selected} onSelect={setSelected} />
        ) : null}
      </div>
    </div>
  );
}

const TITLE = 'Où la ligne perd du temps';

/**
 * Encart « Où la ligne perd du temps » (doc/site.md), sous le résumé de la ligne et comme lui
 * indépendant des filtres : une phrase, les tronçons à déplier. Facultatif : rien ne s'affiche
 * en cas d'erreur ou sans assez de courses suivies par GPS.
 */
export default function SlowSegments({ lineId }: { lineId: string }) {
  const [data, setData] = useState<SlowSegmentsResponse | null>(null);
  const [failed, setFailed] = useState(false);
  const [chosenView, setChosenView] = useState<SlowView>('slowdown');
  // Cartes ouvertes, par terminus : elles le restent d'un onglet à l'autre.
  const [openMaps, setOpenMaps] = useState<string[]>([]);

  useEffect(() => {
    const controller = new AbortController();
    fetch(`/api/lines/slow-segments?${new URLSearchParams({ line: lineId })}`, { signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error();
        setData(await response.json() as SlowSegmentsResponse);
      })
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true);
      });
    return () => controller.abort();
  }, [lineId]);

  if (failed || data?.evaluatedSegments === 0) return null;
  // Place gardée pendant le chargement : les filtres et la grille ne descendent pas après coup.
  if (!data) return <p className="slow-segments is-line"><strong>{TITLE}</strong> : calcul en cours…</p>;
  const headline = slowdownsHeadline(data.slowdowns) ?? slowSegmentsHeadline(data.groups);
  // Sans assez de courses aux heures calmes, pas de comparaison possible : seul le retard sur l'horaire.
  const views = (['slowdown', 'schedule'] as const)
    .filter((item) => (item === 'slowdown' ? data.slowdowns : data.groups).length > 0);
  if (views.length === 0) return null;
  const view = views.includes(chosenView) ? chosenView : views[0];
  const cards = view === 'slowdown'
    ? data.slowdowns.map((group) => ({ group, rows: slowdownRows(group) }))
    : data.groups.map((group) => ({ group, rows: scheduleRows(group) }));
  return (
    <details className="slow-segments">
      <summary><strong>{TITLE}</strong> : {headline ? `surtout ${headline}` : 'aucun point noir marqué'}</summary>
      {views.length > 1 ? (
        <div className="trip-view-tabs" role="group" aria-label="Mesure affichée">
          {views.map((item) => (
            <button
              key={item}
              type="button"
              className={`trip-view-tab${item === view ? ' is-active' : ''}`}
              aria-pressed={item === view}
              onClick={() => setChosenView(item)}
            >
              {VIEW_LABELS[item]}
            </button>
          ))}
        </div>
      ) : null}
      <p className="slow-segments-period">
        {view === 'slowdown'
          ? `Temps réel entre deux arrêts, comparé aux heures calmes (avant ${CALM_HOURS.before} h et après ${CALM_HOURS.from} h). `
          : 'Temps perdu en moyenne entre deux arrêts par rapport à l’horaire prévu. '}
        {periodText(data)}
      </p>
      <div className="slow-segments-groups">
        {cards.map(({ group, rows }) => (
          <GroupCard
            key={`${view}:${group.direction_id}`}
            lineId={lineId}
            view={view}
            group={group}
            rows={rows}
            mapOpen={openMaps.includes(group.direction_id)}
            onMapOpen={(open) => setOpenMaps((current) => [
              ...current.filter((item) => item !== group.direction_id), ...(open ? [group.direction_id] : []),
            ])}
          />
        ))}
      </div>
      <p className="slow-segments-note">
        {view === 'slowdown'
          ? 'Médianes des courses mesurées par GPS, temps à l’arrêt compris ; en couleur à partir de 45 s et 30 % de plus qu’aux heures calmes.'
          : `Moyennes des courses mesurées par GPS ; en couleur au-delà d’une minute.${data.roundedSchedule
            ? ' Horaires arrondis à la minute sur cette ligne : un écart d’une minute environ peut venir de l’arrondi.' : ''}`}
      </p>
    </details>
  );
}
