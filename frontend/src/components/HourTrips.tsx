'use client';

import { useEffect, useRef, useState } from 'react';
import { fetchTrips } from '@/lib/journeys';
import type { HourlyStat, TripJourney } from '@/types';
import SlotSummary from './SlotSummary';
import TripTable from './TripTable';

/** Courses d'un créneau, chargées à l'affichage (panneau d'un créneau, heure dépliée d'une journée). */
export default function HourTrips({
  lineId, serviceDate, hour, directionId, stats = [], onOpenTrip, linkedTripId, onLinkedTripMissing,
}: {
  lineId: string;
  serviceDate: string;
  hour: number;
  /** Un seul terminus affiché (filtre de la grille) : seulement ses courses. */
  directionId?: string;
  /** Statistiques du créneau : en-têtes des terminus (récapitulatif seul pendant le chargement). */
  stats?: HourlyStat[];
  /** Clic sur une course (`fromLink` : course de l'URL, ouverte dès le chargement). */
  onOpenTrip: (journey: TripJourney, fromLink?: boolean) => void;
  /** Course d'un lien partagé (`&trip=`) : ouverte dès que les courses sont chargées. */
  linkedTripId?: string;
  /** Course du lien absente du créneau, ou courses impossibles à charger. */
  onLinkedTripMissing?: () => void;
}) {
  const [journeys, setJourneys] = useState<TripJourney[] | null>(null);
  const [error, setError] = useState('');
  const linkHandledRef = useRef(false);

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

  // Lien vers une course : ouverte une seule fois, une fois les courses chargées.
  useEffect(() => {
    if (!linkedTripId || linkHandledRef.current || (!journeys && !error)) return;
    linkHandledRef.current = true;
    const journey = journeys?.find((candidate) => candidate.trip_id === linkedTripId);
    if (journey) onOpenTrip(journey, true);
    else onLinkedTripMissing?.();
  }, [journeys, error, linkedTripId, onOpenTrip, onLinkedTripMissing]);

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
  return <TripTable journeys={journeys} stats={stats} onOpenTrip={onOpenTrip} />;
}
