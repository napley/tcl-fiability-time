'use client';

import dynamic from 'next/dynamic';
import { useEffect, useRef, useState } from 'react';
import { summaryPeriod } from '@/lib/lineSummary';
import { EVENING_PEAK, formatLostTime, MORNING_PEAK, slowSegmentsHeadline } from '@/lib/slowSegments';
import { sectionKey } from '@/lib/slowSegmentsMap';
import { driftClass } from '@/lib/tripStops';
import type { SlowSegmentGroup, SlowSegmentsResponse } from '@/types';

// Chargée au premier clic, comme la carte d'une course : MapLibre n'alourdit pas la page.
const SlowSegmentsMap = dynamic(() => import('./SlowSegmentsMap'), {
  ssr: false,
  loading: () => <p className="status-message" role="status">Chargement de la carte…</p>,
});

const MORNING_LABEL = `${MORNING_PEAK.from} h–${MORNING_PEAK.to} h`;
const EVENING_LABEL = `${EVENING_PEAK.from} h–${EVENING_PEAK.to} h`;

function periodText(data: SlowSegmentsResponse): string {
  if (!data.firstDate || !data.lastDate) return '';
  const period = summaryPeriod({ firstDate: data.firstDate, lastDate: data.lastDate });
  const holidays = data.schoolHolidayCount > 0 ? `, dont ${data.schoolHolidayCount} de vacances scolaires` : '';
  return `Du lundi au vendredi, ${period} (${data.dayCount} journée${data.dayCount > 1 ? 's' : ''}${holidays}).`;
}

function LostTime({ label, seconds }: { label: string; seconds: number | null }) {
  return (
    <span className={`slow-segments-value ${driftClass(seconds)}`}>
      <span className="visually-hidden">{label} : </span>
      {formatLostTime(seconds)}
    </span>
  );
}

/** Bloc d'un terminus : ses tronçons et, à la demande, la carte de ce sens. */
function GroupCard({ lineId, group }: { lineId: string; group: SlowSegmentGroup }) {
  const [mapOpen, setMapOpen] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const mapRef = useRef<HTMLDivElement>(null);

  // Tronçon choisi dans la liste : la carte s'ouvre dessus, ramenée à l'écran si elle en est sortie.
  const showOnMap = (key: string) => {
    setSelected(key);
    setMapOpen(true);
    requestAnimationFrame(() => mapRef.current?.scrollIntoView({ block: 'nearest' }));
  };

  return (
    <div className="slow-segments-group">
      <div className="slow-segments-row is-head">
        <h3>Vers {group.direction_id}</h3>
        <div className="slow-segments-values" aria-hidden="true">
          <span>Journée</span>
          <span>{MORNING_LABEL}</span>
          <span>{EVENING_LABEL}</span>
        </div>
      </div>
      <ul>
        {group.segments.map((segment) => (
          <li
            key={sectionKey(segment)}
            className={`slow-segments-row${mapOpen && selected === sectionKey(segment) ? ' is-selected' : ''}`}
          >
            <button
              type="button"
              className="slow-segments-name"
              title="Voir ce tronçon sur la carte"
              onClick={() => showOnMap(sectionKey(segment))}
            >
              {segment.from_name} → {segment.to_name}
            </button>
            <div className="slow-segments-values">
              <LostTime label="Journée" seconds={segment.mean_sec} />
              <LostTime label={MORNING_LABEL} seconds={segment.morning_sec} />
              <LostTime label={EVENING_LABEL} seconds={segment.evening_sec} />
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
          setMapOpen(!mapOpen);
          setSelected(null);
        }}
      >
        {mapOpen ? 'Masquer la carte' : 'Voir la carte'}
      </button>
      <div ref={mapRef}>
        {mapOpen ? (
          <SlowSegmentsMap lineId={lineId} group={group} selected={selected} onSelect={setSelected} />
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
  const headline = slowSegmentsHeadline(data.groups);
  if (!headline) {
    return (
      <p className="slow-segments is-line" title={periodText(data)}>
        <strong>{TITLE}</strong> : aucun point noir marqué, jamais plus d’une minute en moyenne entre deux arrêts.
      </p>
    );
  }
  return (
    <details className="slow-segments">
      <summary><strong>{TITLE}</strong> : surtout {headline}</summary>
      <p className="slow-segments-period">{periodText(data)}</p>
      <div className="slow-segments-groups">
        {data.groups.map((group) => <GroupCard key={group.direction_id} lineId={lineId} group={group} />)}
      </div>
      <p className="slow-segments-note">
        Temps perdu en moyenne entre deux arrêts par rapport à l’horaire, mesuré par GPS ; en couleur
        au-delà d’une minute. Cause inconnue : circulation, travaux ou horaire trop serré.
      </p>
    </details>
  );
}
