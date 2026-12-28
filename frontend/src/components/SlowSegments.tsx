'use client';

import { useEffect, useState } from 'react';
import { summaryPeriod } from '@/lib/lineSummary';
import {
  EVENING_PEAK,
  formatLostTime,
  MORNING_PEAK,
  SLOW_SEGMENTS_MIN_TRIPS,
} from '@/lib/slowSegments';
import { driftClass } from '@/lib/tripStops';
import type { SlowSegmentsResponse } from '@/types';

const MORNING_LABEL = `${MORNING_PEAK.from} h–${MORNING_PEAK.to} h`;
const EVENING_LABEL = `${EVENING_PEAK.from} h–${EVENING_PEAK.to} h`;

function periodText(data: SlowSegmentsResponse): string {
  if (!data.firstDate || !data.lastDate) return '';
  const period = summaryPeriod({ firstDate: data.firstDate, lastDate: data.lastDate });
  const holidays = data.schoolHolidayCount > 0
    ? `, dont ${data.schoolHolidayCount} pendant les vacances scolaires`
    : '';
  return `Du lundi au vendredi, ${period} (${data.dayCount} journée${data.dayCount > 1 ? 's' : ''}${holidays}), `
    + 'quels que soient les filtres ci-dessus.';
}

function LostTime({ label, seconds }: { label: string; seconds: number | null }) {
  return (
    <td data-label={label} className={`slow-segments-value ${driftClass(seconds)}`}>{formatLostTime(seconds)}</td>
  );
}

/** Encart « Où la ligne perd du temps » (doc/site.md) ; facultatif : rien ne s'affiche en cas d'erreur. */
export default function SlowSegments({ lineId }: { lineId: string }) {
  const [data, setData] = useState<SlowSegmentsResponse | null>(null);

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

  if (!data) return null;
  return (
    <section className="slow-segments" aria-labelledby="slow-segments-title">
      <h2 id="slow-segments-title">Où la ligne {data.lineId} perd du temps</h2>
      {data.evaluatedSegments === 0 ? (
        <p>Pas assez de courses suivies par GPS pour le dire.</p>
      ) : (
        <>
          <p>{periodText(data)}</p>
          {data.groups.length === 0 ? (
            <p><strong>Aucun point noir marqué</strong> : entre deux arrêts, la ligne ne perd jamais plus d’une minute en moyenne.</p>
          ) : data.groups.map((group) => (
            <table key={group.direction_id} className="slow-segments-table">
              <caption>Vers {group.direction_id}</caption>
              <thead>
                <tr>
                  <th scope="col">Entre deux arrêts</th>
                  <th scope="col">Journée</th>
                  <th scope="col">{MORNING_LABEL}</th>
                  <th scope="col">{EVENING_LABEL}</th>
                  <th scope="col">Plus d’1 min perdue</th>
                </tr>
              </thead>
              <tbody>
                {group.segments.map((segment, index) => (
                  <tr key={index}>
                    <th scope="row">{segment.from_name} → {segment.to_name}</th>
                    <LostTime label="Journée" seconds={segment.mean_sec} />
                    <LostTime label={MORNING_LABEL} seconds={segment.morning_sec} />
                    <LostTime label={EVENING_LABEL} seconds={segment.evening_sec} />
                    <td data-label="Plus d’1 min perdue" title={`${segment.trip_count} passages mesurés`}>
                      {Math.round(segment.slow_share * 100)} % des passages
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ))}
          <p className="slow-segments-note">
            Temps perdu en moyenne par rapport à l’horaire prévu, sur les courses mesurées par GPS.
            Seuls figurent les tronçons au-delà d’une minute, avec au moins {SLOW_SEGMENTS_MIN_TRIPS} passages.
            La cause n’est pas connue : circulation, travaux ou horaire trop serré.
          </p>
        </>
      )}
    </section>
  );
}
