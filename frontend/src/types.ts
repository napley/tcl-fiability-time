import type { DelayStatus } from '@/lib/delays';

export interface LineOption {
  line_id: string;
}

export interface ServiceAlert {
  alert_id: string;
  title: string;
  cause: string;
  severity: string;
  /** Texte détaillé de l'alerte (vide pour les alertes importées avant le 04/12/2026). */
  message?: string;
  starts_at: string | null;
  ends_at: string | null;
}

/**
 * `collecte` : serveur ou collecteur arrêté ; `api` : appels à l'API Grand Lyon en échec ;
 * `flux_vide` : flux temps réel vide alors que des courses sont prévues.
 */
export type CollectionGapCause = 'collecte' | 'api' | 'flux_vide';

export interface CollectionGap {
  gap_start_at: string;
  gap_end_at: string;
  duration_seconds: number;
  cause: CollectionGapCause;
}

export interface HourlyStat {
  service_date: string;
  line_id: string;
  direction_id: string;
  hour_slot: number;
  trip_count: number;
  scheduled_trip_count: number;
  median_duration_delta_sec: number | null;
  median_end_delay_sec: number | null;
  estimated_trip_count: number;
  arrival_estimated_trip_count: number;
  /** Courses dont l'arrivée estimée est à ±ON_TIME_MAX_SEC de l'horaire. */
  arrival_on_time_trip_count: number;
  /** Courses à l'annonce incohérente (avance de plus de 20 min), exclues des statistiques. */
  suspect_trip_count: number;
  /** Trajets modifiés (demi-tour avant le terminus ou départ en cours de route, mesurés par GPS). */
  modified_trip_count: number;
  arrival_status_color: DelayStatus;
  has_alert: boolean;
  alert_label: string;
  alerts: ServiceAlert[];
  collection_gaps: CollectionGap[];
}

export interface TripJourney {
  direction_id: string;
  departure_time_sec: number | null;
  scheduled_departure_time_sec: number | null;
  effective_departure_time_sec: number | null;
  scheduled_arrival_time_sec: number | null;
  effective_arrival_time_sec: number | null;
  trip_id: string;
  vehicle_label: string;
  start_stop_id: string | null;
  end_stop_id: string | null;
  scheduled_duration_sec: number | null;
  effective_duration_sec: number | null;
  duration_delta_sec: number | null;
  start_delay_sec: number | null;
  end_delay_sec: number | null;
  /** Arrêt où le retard au départ a été estimé (premier arrêt ou suivant proche). */
  start_delay_stop_id: string | null;
  /** Arrêt où le retard à l'arrivée a été estimé (terminus ou arrêt précédent proche). */
  end_delay_stop_id: string | null;
  /** Durée prévue entre l'arrêt où l'arrivée a été estimée et le terminus (repli jusqu'à 20 min). */
  end_delay_lead_sec: number | null;
  /** Annonce incohérente : heures publiées conservées, course exclue des statistiques. */
  is_suspect: boolean;
  is_observed: boolean;
  /** V2 : retard mesuré par la position GPS du véhicule ou estimé par le flux (null : aucun, ou fiche antérieure). */
  start_delay_source: DelaySource | null;
  end_delay_source: DelaySource | null;
  /**
   * Trajet modifié (demi-tour avant le terminus, ou départ en cours de route), constaté par
   * la position du véhicule : les heures, écarts et durée portent sur la partie desservie.
   */
  route_modified: boolean;
  /** Décalage prévu du premier arrêt desservi après le départ de la course (0 : départ normal). */
  served_start_offset_sec: number;
}

export type DelaySource = 'mesure' | 'estimation';