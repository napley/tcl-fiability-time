import type { HourlyStat } from '@/types';

type ObservedCounts = Pick<HourlyStat, 'trip_count' | 'estimated_trip_count' | 'arrival_estimated_trip_count'>;

/**
 * Courses d'un créneau qui ont du temps réel : vues dans le flux des passages, ou suivies par GPS
 * seulement. Certains cars (217) sont absents du flux alors que leurs positions sont connues.
 */
export function observedTrips(stat: ObservedCounts): number {
  return Math.max(
    Number(stat.trip_count) || 0,
    Number(stat.estimated_trip_count) || 0,
    Number(stat.arrival_estimated_trip_count) || 0,
  );
}
