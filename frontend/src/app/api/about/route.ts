import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { NextResponse } from 'next/server';
import { parseChangelog, REPOSITORY_URL } from '@/lib/changelog';
import { pool } from '@/lib/db';
import { REDUCED_OFFER_MAX_SHARE } from '@/lib/offer';
import type { AboutResponse, CollectionGapCause, DataStatus, DeployedVersion, ReducedOfferDay } from '@/types';

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

// Écrits par deployment/site_info.sh (make update, make site-info) : frontend/ est le seul
// dossier du dépôt monté dans le conteneur. Hors conteneur, repli sur le CHANGELOG du dépôt.
const GENERATED_DIR = path.join(process.cwd(), 'generated');
const CHANGELOG_PATHS = [path.join(GENERATED_DIR, 'CHANGELOG.md'), path.join(process.cwd(), '..', 'CHANGELOG.md')];
const CACHE_MS = 5 * 60 * 1000;
const CHANGELOG_DAYS = 3;
const AVAILABILITY_MAX_DAYS = 30;
const GPS_SHARE_DAYS = 7;
const REDUCED_OFFER_DAYS = 10;
const MISSING_DATES_SHOWN = 10;

let cache: { at: number; body: AboutResponse } | null = null;

async function readVersion(): Promise<DeployedVersion | null> {
  try {
    const info = JSON.parse(await readFile(path.join(GENERATED_DIR, 'version.json'), 'utf-8')) as DeployedVersion;
    return info.commit ? info : null;
  } catch {
    return null;
  }
}

async function readChangelog(): Promise<string> {
  for (const candidate of CHANGELOG_PATHS) {
    try {
      return await readFile(/*turbopackIgnore: true*/ candidate, 'utf-8');
    } catch {
      // fichier suivant
    }
  }
  return '';
}

const share = (part: number, total: number) => (total > 0 ? part / total : null);

async function readDataStatus(): Promise<DataStatus> {
  const totals = await pool.query<{
    first_service_date: string | null;
    last_service_date: string | null;
    day_count: number;
  }>(
    `SELECT to_char(min(service_date), 'YYYY-MM-DD') AS first_service_date,
            to_char(max(service_date), 'YYYY-MM-DD') AS last_service_date,
            count(DISTINCT service_date)::int AS day_count
     FROM hourly_line_stats`,
  );
  const { first_service_date, last_service_date, day_count } = totals.rows[0];

  const journeys = await pool.query<{
    followed_trip_count: number;
    line_count: number;
    first_gps_date: string | null;
    known_departures: number;
    gps_departures: number;
    known_arrivals: number;
    gps_arrivals: number;
  }>(
    `SELECT count(*) FILTER (WHERE followed)::int AS followed_trip_count,
            count(DISTINCT line_id) FILTER (WHERE followed)::int AS line_count,
            to_char(min(service_date) FILTER (
              WHERE start_delay_source = 'mesure' OR end_delay_source = 'mesure'), 'YYYY-MM-DD') AS first_gps_date,
            count(*) FILTER (WHERE recent AND start_delay_sec IS NOT NULL)::int AS known_departures,
            count(*) FILTER (WHERE recent AND start_delay_source = 'mesure')::int AS gps_departures,
            count(*) FILTER (WHERE recent AND end_delay_sec IS NOT NULL)::int AS known_arrivals,
            count(*) FILTER (WHERE recent AND end_delay_source = 'mesure')::int AS gps_arrivals
     FROM (
       SELECT line_id, service_date, start_delay_sec, end_delay_sec, start_delay_source, end_delay_source,
              start_delay_sec IS NOT NULL AND end_delay_sec IS NOT NULL AS followed,
              service_date > $1::date - $2::int AS recent
       FROM trip_journeys
       WHERE NOT is_suspect
     ) AS trips`,
    [last_service_date ?? '1970-01-01', GPS_SHARE_DAYS],
  );
  const trips = journeys.rows[0];

  // Coupures sur les 30 dernières journées calculées (heure de Paris), rognées à la fenêtre.
  const gapSeconds: Record<CollectionGapCause, number> = { collecte: 0, api: 0, flux_vide: 0 };
  let availabilityDays = 0;
  if (first_service_date && last_service_date) {
    const window = await pool.query<{ cause: CollectionGapCause; seconds: number; days: number }>(
      `WITH window_bounds AS (
         SELECT greatest($1::date, $2::date - ($3::int - 1)) AS first_day, $2::date AS last_day
       ), window_times AS (
         SELECT first_day, last_day,
                first_day::timestamp AT TIME ZONE 'Europe/Paris' AS starts_at,
                (last_day + 1)::timestamp AT TIME ZONE 'Europe/Paris' AS ends_at
         FROM window_bounds
       )
       SELECT gaps.cause,
              COALESCE(sum(extract(epoch FROM least(gaps.gap_end_at, w.ends_at) - greatest(gaps.gap_start_at, w.starts_at))), 0)::float AS seconds,
              (w.last_day - w.first_day + 1)::int AS days
       FROM window_times AS w
       LEFT JOIN collection_gaps AS gaps
         ON gaps.gap_end_at > w.starts_at AND gaps.gap_start_at < w.ends_at
       GROUP BY gaps.cause, w.first_day, w.last_day`,
      [first_service_date, last_service_date, AVAILABILITY_MAX_DAYS],
    );
    for (const row of window.rows) {
      availabilityDays = row.days;
      if (row.cause && row.cause in gapSeconds) {
        gapSeconds[row.cause] += Math.round(row.seconds);
      }
    }
  }
  // Journées à offre réduite sur tout le réseau (scripts/planned_offer.py, même seuil que la grille).
  const reduced = await pool.query<ReducedOfferDay>(
    `SELECT to_char(service_date, 'YYYY-MM-DD') AS service_date,
            sum(planned_trip_count)::int AS planned_trip_count,
            sum(reference_trip_count)::int AS reference_trip_count,
            count(*) FILTER (WHERE planned_trip_count = 0 AND reference_trip_count > 0)::int AS removed_line_count
     FROM planned_offer
     WHERE reference_trip_count IS NOT NULL
     GROUP BY service_date
     HAVING sum(planned_trip_count) < $1::float * sum(reference_trip_count)
     ORDER BY service_date DESC
     LIMIT $2`,
    [REDUCED_OFFER_MAX_SHARE, REDUCED_OFFER_DAYS],
  );

  // Dernier calcul (table service_date_imports, remplie depuis le 11/12/2026) et horaire utilisé.
  const imports = await pool.query<{
    last_import_at: string | null;
    last_import_service_date: string | null;
    last_service_date_gtfs: string | null;
  }>(
    `SELECT
       (SELECT to_char(imported_at AT TIME ZONE 'Europe/Paris', 'YYYY-MM-DD"T"HH24:MI')
        FROM service_date_imports ORDER BY imported_at DESC, service_date DESC LIMIT 1) AS last_import_at,
       (SELECT to_char(service_date, 'YYYY-MM-DD')
        FROM service_date_imports ORDER BY imported_at DESC, service_date DESC LIMIT 1) AS last_import_service_date,
       (SELECT to_char(gtfs_first_seen, 'YYYY-MM-DD')
        FROM service_date_imports WHERE service_date = $1::date) AS last_service_date_gtfs`,
    [last_service_date ?? '1970-01-01'],
  );

  // Journées sans aucune statistique entre la première et la dernière calculées.
  const missing = first_service_date && last_service_date
    ? await pool.query<{ service_date: string }>(
      `SELECT to_char(day, 'YYYY-MM-DD') AS service_date
       FROM generate_series($1::date, $2::date, INTERVAL '1 day') AS day
       WHERE NOT EXISTS (SELECT 1 FROM hourly_line_stats WHERE service_date = day::date)
       ORDER BY day DESC
       LIMIT $3`,
      [first_service_date, last_service_date, MISSING_DATES_SHOWN],
    )
    : { rows: [] };

  const windowSeconds = availabilityDays * 24 * 3600;
  const totalGapSeconds = Object.values(gapSeconds).reduce((sum, value) => sum + value, 0);

  return {
    first_service_date,
    last_service_date,
    day_count,
    line_count: trips.line_count,
    followed_trip_count: trips.followed_trip_count,
    first_gps_date: trips.first_gps_date,
    gps_departure_share: share(trips.gps_departures, trips.known_departures),
    gps_arrival_share: share(trips.gps_arrivals, trips.known_arrivals),
    availability_days: availabilityDays,
    gap_seconds: gapSeconds,
    availability_share: windowSeconds > 0 ? Math.max(0, 1 - totalGapSeconds / windowSeconds) : null,
    ...imports.rows[0],
    missing_dates: missing.rows.map((row) => row.service_date),
    reduced_offer_days: reduced.rows,
  };
}

export async function GET() {
  if (cache && Date.now() - cache.at < CACHE_MS) {
    return NextResponse.json(cache.body);
  }

  const [version, changelogText] = await Promise.all([readVersion(), readChangelog()]);
  const changelog = parseChangelog(changelogText);
  let data: DataStatus | null = null;
  try {
    data = await readDataStatus();
  } catch (error) {
    console.error('Failed to load data status:', error);
  }

  const body: AboutResponse = {
    version,
    repository_url: REPOSITORY_URL,
    data,
    changelog: changelog.slice(0, CHANGELOG_DAYS),
    changelog_day_count: changelog.length,
  };
  // Une erreur de base n'est pas gardée en cache : nouvel essai à la requête suivante.
  if (data) {
    cache = { at: Date.now(), body };
  }
  return NextResponse.json(body);
}
