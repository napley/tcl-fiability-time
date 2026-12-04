'use client';

import { useEffect, useState } from 'react';
import { fetchTrips } from '@/lib/journeys';
import type { HourlyStat, TripJourney } from '@/types';
import SlotSummary from './SlotSummary';
import TripTable from './TripTable';

/** Courses d'un créneau, chargées à l'affichage (panneau d'un créneau, heure dépliée d'une journée). */
export default function HourTrips({ lineId, serviceDate, hour, directionId, stats = [] }: {
  lineId: string;
  serviceDate: string;
  hour: number;
  /** Un seul terminus affiché (filtre de la grille) : seulement ses courses. */
  directionId?: string;
  /** Statistiques du créneau : en-têtes des terminus (récapitulatif seul pendant le chargement). */
  stats?: HourlyStat[];
}) {
  const [journeys, setJourneys] = useState<TripJourney[] | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    // Composant recréé pour chaque créneau (key chez l'appelant) : état initial vide.
    const controller = new AbortController();
    fetchTrips({ lineId, serviceDate, hour, directionId }, controller.signal)
      .then(setJourneys)
      .catch((loadError: unknown) => {
        if (!controller.signal.aborted) {
          setError(loadError instanceof Error ? loadError.message : 'Erreur de chargement des courses.');
        }
      });
    return () => controller.abort();
  }, [lineId, serviceDate, hour, directionId]);

  if (error) return <p className="status-message status-error" role="alert">{error}</p>;
  if (!journeys) {
    return (
      <>
        {stats.length > 0 ? <SlotSummary stats={stats} /> : null}
        <p className="status-message" role="status">Chargement des courses…</p>
      </>
    );
  }
  if (journeys.length === 0 && stats.length === 0) {
    return <p className="status-message">Aucune course pour ce créneau.</p>;
  }
  return <TripTable journeys={journeys} stats={stats} />;
}
