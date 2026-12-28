'use client';

import dynamic from 'next/dynamic';
import { useEffect, useRef, useState } from 'react';
import { summaryPeriod } from '@/lib/lineSummary';
import { EVENING_PEAK, formatLostTime, MORNING_PEAK } from '@/lib/slowSegments';
import { sectionKey } from '@/lib/slowSegmentsMap';
import { driftClass } from '@/lib/tripStops';
import type { SlowSegmentsResponse } from '@/types';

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
  return `Du lundi au vendredi, ${period} (${data.dayCount} journée${data.dayCount > 1 ? 's' : ''}${holidays}). `
    + 'Les filtres ne s’appliquent pas ici.';
}

function LostTime({ label, seconds }: { label: string; seconds: number | null }) {
  return (
    <span className={`slow-segments-value ${driftClass(seconds)}`}>
      <span className="visually-hidden">{label} : </span>
      {formatLostTime(seconds)}
    </span>
  );
}

/** Encart « Où la ligne perd du temps » (doc/site.md) ; facultatif : rien ne s'affiche en cas d'erreur. */
export default function SlowSegments({ lineId }: { lineId: string }) {
  const [data, setData] = useState<SlowSegmentsResponse | null>(null);
  const [mapOpen, setMapOpen] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const mapRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    fetch(`/api/lines/slow-segments?${new URLSearchParams({ line: lineId })}`, { signal: controller.signal })
      .then(async (response) => {
        if (response.ok) setData(await response.json() as SlowSegmentsResponse);
      })
      .catch(() => {
        // Encart facultatif : la grille s'affiche sans lui.
      });
    return () => controller.abort();
  }, [lineId]);

  // Tronçon choisi dans la liste : la carte s'ouvre dessus, ramenée à l'écran si elle en est sortie.
  const showOnMap = (key: string) => {
    setSelected(key);
    setMapOpen(true);
    requestAnimationFrame(() => mapRef.current?.scrollIntoView({ block: 'nearest' }));
  };

  if (!data) return null;
  return (
    <section className="slow-segments" aria-labelledby="slow-segments-title">
      <h2 id="slow-segments-title">Où la ligne {data.lineId} perd du temps</h2>
      {data.evaluatedSegments === 0 ? (
        <p>Pas assez de courses suivies par GPS pour le dire.</p>
      ) : (
        <>
          <p className="slow-segments-period">{periodText(data)}</p>
          {data.groups.length === 0 ? (
            <p><strong>Aucun point noir marqué</strong> : entre deux arrêts, la ligne ne perd jamais plus d’une minute en moyenne.</p>
          ) : (
            <>
              <button
                type="button"
                className="slow-segments-map-toggle"
                aria-expanded={mapOpen}
                onClick={() => setMapOpen((open) => !open)}
              >
                {mapOpen ? 'Masquer la carte' : 'Voir sur la carte'}
              </button>
              <div ref={mapRef}>
                {mapOpen ? (
                  <SlowSegmentsMap lineId={lineId} groups={data.groups} selected={selected} onSelect={setSelected} />
                ) : null}
              </div>
              <div className="slow-segments-groups">
                {data.groups.map((group) => (
                  <div key={group.direction_id} className="slow-segments-group">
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
                          className={`slow-segments-row${selected === sectionKey(segment) ? ' is-selected' : ''}`}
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
                  </div>
                ))}
              </div>
            </>
          )}
          <p className="slow-segments-note">
            Temps perdu en moyenne entre deux arrêts par rapport à l’horaire, mesuré par GPS ; en couleur
            au-delà d’une minute. Cause inconnue : circulation, travaux ou horaire trop serré.
          </p>
        </>
      )}
    </section>
  );
}
