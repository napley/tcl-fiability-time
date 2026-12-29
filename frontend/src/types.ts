import type { TaskRun } from '@/lib/taskStatus';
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
  /**
   * Offre prévue de la ligne ce jour-là (version du GTFS du calcul) et celle prévue par la
   * version en vigueur une semaine avant (référence, null sans version assez ancienne) ;
   * null sans calcul de l'offre (`scripts/planned_offer.py`). Même valeur pour toute la journée.
   */
  offer_planned_trip_count: number | null;
  offer_reference_trip_count: number | null;
  offer_gtfs_first_seen: string | null;
  offer_reference_first_seen: string | null;
  /** Même comparaison pour tout le réseau. */
  network_planned_trip_count: number | null;
  network_reference_trip_count: number | null;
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
  start_delay_source: Exclude<DelaySource, 'repli_gps'> | null;
  end_delay_source: DelaySource | null;
  /**
   * Trajet modifié (demi-tour avant le terminus, ou départ en cours de route), constaté par
   * la position du véhicule : les heures, écarts et durée portent sur la partie desservie.
   */
  route_modified: boolean;
  /** Décalage prévu du premier arrêt desservi après le départ de la course (0 : départ normal). */
  served_start_offset_sec: number;
}

/**
 * Arrêt d'une course (V3, route `/api/trips/stops`) : rang dans la course à partir de 0 (une
 * boucle passe deux fois au même arrêt), horaire prévu (départ au premier arrêt, arrivée aux
 * autres, en secondes depuis le minuit du jour du calendrier GTFS, au-delà de 86 400 la nuit),
 * retard (null : inconnu, jamais 0 par défaut) et dérive du tronçon qui y mène (retard − retard
 * du dernier arrêt précédent connu ; null au premier arrêt connu et aux arrêts inconnus).
 */
export interface TripStop {
  position: number;
  stop_id: string;
  /** Nom du référentiel des arrêts (`stops`), l'identifiant à défaut. */
  stop_name: string;
  stop_lat: number | null;
  stop_lon: number | null;
  scheduled_sec: number;
  delay_sec: number | null;
  drift_sec: number | null;
}

/**
 * Retards par arrêt d'une course : une seule source par course, `mesure` (positions GPS) ou
 * `estimation` (annonces `E`) ; `source` null et aucun arrêt sans ligne dans `trip_stop_delays`.
 */
export interface TripStopsResponse {
  source: 'mesure' | 'estimation' | null;
  stops: TripStop[];
  /** Écarts au tracé officiel relevés par GPS (vide sans écart, ou course non mesurée). */
  detours: TripDetour[];
}

/**
 * Écart au tracé officiel (doc/calculs.md, « Écart au tracé officiel ») : de l'arrêt `from`
 * à l'arrêt `to` (rangs dans la course), trace GPS `points` en [longitude, latitude].
 */
export interface TripDetour {
  from: number;
  to: number;
  points: [number, number][];
}

/** Tronçon entre deux arrêts successifs (V4) : points [longitude, latitude], suit-il le tracé WFS. */
export interface TripShapeSegment {
  coordinates: [number, number][];
  on_route: boolean;
}

/**
 * Tracé d'une course pour la carte (`/api/trips/shape`, table `pattern_shapes`) : un tronçon
 * par paire d'arrêts, dans l'ordre de `/api/trips/stops` ; `route` : tracé WFS, segments droits
 * (aucun tracé convenable) ou null (pas de tracé calculé pour cette course).
 */
export interface TripShapeResponse {
  route: 'wfs' | 'segments-droits' | null;
  segments: TripShapeSegment[];
}

/**
 * Source d'un retard : `mesure` (position GPS), `estimation` (annonce `E` du flux) ou, à
 * l'arrivée seulement, `repli_gps` (arrivée estimée d'après la dernière position GPS, sans
 * mesure ni annonce : doc/calculs.md). `repli_gps` compte comme une estimation.
 */
export type DelaySource = 'mesure' | 'estimation' | 'repli_gps';
/** Morceau d'une ligne du journal des changements (`lib/changelog.ts`). */
export type ChangelogInline =
  | { kind: 'text' | 'strong' | 'code'; text: string }
  | { kind: 'link'; text: string; href: string };

export interface ChangelogDay {
  /** Date telle qu'écrite dans le CHANGELOG (JJ/MM/AAAA). */
  date: string;
  sections: { title: string; items: ChangelogInline[][] }[];
}

/** Version du code déployée (`deployment/site_info.sh`). */
export interface DeployedVersion {
  /** Tag (v2026.12.11.2), suivi du nombre de commits s'il y en a après (v2026.12.11.2-3-gabc1234). */
  version: string;
  commit: string;
  committed_at: string;
}

/** Chiffres publics de l'encart « Les données du projet » (`/api/about`). */
export interface DataStatus {
  first_service_date: string | null;
  last_service_date: string | null;
  day_count: number;
  line_count: number;
  /** Courses suivies : départ et arrivée mesurés ou estimés, hors annonces incohérentes. */
  followed_trip_count: number;
  /** Première journée avec au moins un retard mesuré par GPS. */
  first_gps_date: string | null;
  /** Sur les 7 dernières journées : part des départs et arrivées connus qui sont mesurés par GPS. */
  gps_departure_share: number | null;
  gps_arrival_share: number | null;
  /** Fenêtre de la disponibilité : 30 dernières journées calculées au plus. */
  availability_days: number;
  /** Durée des coupures de collecte dans la fenêtre, par cause (secondes). */
  gap_seconds: Record<CollectionGapCause, number>;
  /** Part du temps couverte par la collecte dans la fenêtre. */
  availability_share: number | null;
  /** Dernier calcul du pipeline (heure de Paris, AAAA-MM-JJTHH:MM) et la journée qu'il a calculée. */
  last_import_at: string | null;
  last_import_service_date: string | null;
  /** Date de publication de l'horaire théorique (GTFS) utilisé pour la dernière journée calculée. */
  last_service_date_gtfs: string | null;
  /** Journées sans calcul entre la première et la dernière (les plus récentes d'abord, 10 au plus). */
  missing_dates: string[];
  /** Journées à offre réduite sur le réseau (plan publié au dernier moment), les plus récentes d'abord. */
  reduced_offer_days: ReducedOfferDay[];
}

/** Journée où la ligne n'a aucune course prévue alors que l'horaire d'une semaine avant en prévoyait. */
export interface RemovedLineDay {
  service_date: string;
  reference_trip_count: number;
  gtfs_first_seen: string;
  reference_first_seen: string;
  network_planned_trip_count: number;
  network_reference_trip_count: number;
}

export interface ReducedOfferDay {
  service_date: string;
  planned_trip_count: number;
  reference_trip_count: number;
  /** Lignes prévues une semaine avant et sans aucune course ce jour-là. */
  removed_line_count: number;
}

export interface AboutResponse {
  version: DeployedVersion | null;
  repository_url: string;
  data: DataStatus | null;
  changelog: ChangelogDay[];
  changelog_day_count: number;
}

/** Dernières exécutions des tâches (table task_runs) ; null si la table est illisible. */
export interface StatusResponse {
  tasks: TaskRun[] | null;
}

/** Tronçon où la ligne perd du temps : moyennes en secondes, nulles sans assez de passages. */
export interface SlowSegment {
  from_stop_id: string;
  to_stop_id: string;
  from_name: string;
  to_name: string;
  trip_count: number;
  mean_sec: number;
  morning_sec: number | null;
  evening_sec: number | null;
  /** Au pire moment de la ligne, null s'il est inconnu ou déjà une heure de pointe. */
  worst_sec: number | null;
}

/** Arrêt où la ligne passe souvent en avance : part des passages et avance médiane (négative). */
export interface EarlyStop {
  stop_id: string;
  stop_name: string;
  share: number;
  delay_sec: number;
}

/** Plage d'heures, `from` inclus et `to` exclu. */
export interface DayMoment {
  from: number;
  to: number;
}

/** Retards médians vers un terminus au pire moment de la ligne, sur les mêmes courses. */
export interface DirectionDelay {
  direction_id: string;
  start_sec: number;
  end_sec: number;
}

/**
 * Pourquoi un terminus principal n'a aucun tronçon : rien de marqué, tronçons communs rangés sous
 * un autre terminus (`shared`), ou trop peu de passages pour conclure.
 */
export type EmptyGroupReason = { kind: 'none' | 'insufficient' } | { kind: 'shared'; direction_id: string };

export interface SlowSegmentGroup {
  direction_id: string;
  segments: SlowSegment[];
  empty?: EmptyGroupReason;
}

/** Temps de parcours réels d'un tronçon (médianes, secondes), nuls sans assez de passages. */
export interface SectionTimes {
  from_name: string;
  to_name: string;
  calm_sec: number | null;
  morning_sec: number | null;
  evening_sec: number | null;
}

/** Tronçon ralenti aux heures de pointe par rapport aux heures calmes. */
export interface SlowdownSegment extends SectionTimes {
  from_stop_id: string;
  to_stop_id: string;
  calm_sec: number;
}

export interface SlowdownGroup {
  direction_id: string;
  segments: SlowdownSegment[];
  empty?: EmptyGroupReason;
}

/** Réponse de `/api/lines/slow-segments`. */
export interface SlowSegmentsResponse {
  lineId: string;
  /** Journées avec au moins une course mesurée, bornes incluses (null sans aucune). */
  firstDate: string | null;
  lastDate: string | null;
  dayCount: number;
  schoolHolidayCount: number;
  /** Tronçons avec assez de passages pour une moyenne ; 0 : on ne peut rien conclure. */
  evaluatedSegments: number;
  /** Retard sur l'horaire : tronçons où la ligne perd plus d'une minute ; tous les terminus principaux. */
  groups: SlowSegmentGroup[];
  /** Ralentissements : tronçons nettement plus longs qu'aux heures calmes ; vide si rien n'est comparable. */
  slowdowns: SlowdownGroup[];
  /** Moment de la journée où la ligne arrive le plus en retard, null si elle n'en a pas. */
  worstMoment: DayMoment | null;
  /** Retards à ce moment, par terminus principal assez mesuré. */
  delays: DirectionDelay[];
  /** Arrêts où la ligne passe souvent en avance, par terminus ; vide s'il n'y en a pas. */
  earlyStops: { direction_id: string; stops: EarlyStop[] }[];
  /** Horaires ronds à la minute (bus) : un petit écart peut venir de l'arrondi. */
  roundedSchedule: boolean;
}

/** Tronçon du tracé officiel d'une ligne, d'un arrêt au suivant (`/api/lines/slow-segments/map`). */
export interface LineMapSection extends TripShapeSegment {
  from_stop_id: string;
  to_stop_id: string;
  /** Null sans assez de passages mesurés sur ce tronçon. */
  times: SectionTimes | null;
}

/** Premier ou dernier arrêt du trajet le plus courant vers un terminus. */
export interface LineMapEnd {
  name: string;
  coordinates: [number, number];
}

export interface LineMapDirection {
  direction_id: string;
  sections: LineMapSection[];
  start: LineMapEnd | null;
  /** Départs des autres branches vers ce terminus (120 : St Cyr et St Fortunat). */
  other_starts: LineMapEnd[];
  end: LineMapEnd | null;
}

export interface LineMapResponse {
  lineId: string;
  /** Un tracé par terminus de l'encart (`SlowSegmentGroup`). */
  directions: LineMapDirection[];
}
