'use client';

import { useState } from 'react';
import { causeLabel } from '@/lib/collectionGaps';
import { formatOfferChange } from '@/lib/offer';
import type { AboutResponse, ChangelogInline, CollectionGapCause } from '@/types';

const numberFormat = new Intl.NumberFormat('fr-FR');

// Journées recalculées avec les calculs actuels : les précédentes gardent l'ancienne méthode
// (journée de 03:01 à 03:00), faute de GTFS de novembre 2026 pour les recalculer (README).
const FULL_CALCULATION_SINCE = '2026-12-01';

function frenchDate(isoDate: string | null): string {
  if (!isoDate) {
    return '—';
  }
  const [year, month, day] = isoDate.slice(0, 10).split('-');
  return `${day}/${month}/${year}`;
}

function percent(value: number | null, digits = 0): string {
  if (value === null) {
    return '—';
  }
  return `${(value * 100).toLocaleString('fr-FR', { minimumFractionDigits: digits, maximumFractionDigits: digits })} %`;
}

function duration(seconds: number): string {
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) {
    return `${minutes} min`;
  }
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return rest ? `${hours} h ${String(rest).padStart(2, '0')}` : `${hours} h`;
}

function Inline({ parts }: { parts: ChangelogInline[] }) {
  return (
    <>
      {parts.map((part, index) => {
        if (part.kind === 'strong') {
          return <strong key={index}>{part.text}</strong>;
        }
        if (part.kind === 'code') {
          return <code key={index}>{part.text}</code>;
        }
        if (part.kind === 'link') {
          return <a key={index} href={part.href} rel="noreferrer">{part.text}</a>;
        }
        return <span key={index}>{part.text}</span>;
      })}
    </>
  );
}

function DataSection({ about }: { about: AboutResponse }) {
  const data = about.data;
  if (!data) {
    return <p className="project-info-note">État des données indisponible pour le moment.</p>;
  }
  const gaps = (Object.entries(data.gap_seconds) as [CollectionGapCause, number][]).filter(([, seconds]) => seconds > 0);
  return (
    <dl className="project-info-list">
      <dt>Journées calculées</dt>
      <dd>
        {numberFormat.format(data.day_count)}, du {frenchDate(data.first_service_date)} au{' '}
        {frenchDate(data.last_service_date)} (la veille est calculée chaque matin vers 6h)
        {data.first_service_date && data.first_service_date < FULL_CALCULATION_SINCE ? (
          <>
            . Calcul complet depuis le {frenchDate(FULL_CALCULATION_SINCE)} ; les journées précédentes suivent
            l’ancienne méthode (journée de 03h01 à 03h00, sans les corrections de calcul de décembre), leurs
            chiffres sont moins fiables
          </>
        ) : null}
      </dd>
      {data.last_import_at ? (
        <>
          <dt>Dernier calcul</dt>
          <dd>
            Le {frenchDate(data.last_import_at)} à {data.last_import_at.slice(11, 16).replace(':', 'h')}
            {data.last_import_service_date ? <> (journée du {frenchDate(data.last_import_service_date)})</> : null}
            {data.last_service_date_gtfs ? (
              <>
                ; horaire théorique de la dernière journée publié par TCL le {frenchDate(data.last_service_date_gtfs)}
              </>
            ) : null}
          </dd>
        </>
      ) : null}
      {data.missing_dates.length > 0 ? (
        <>
          <dt>Journées manquantes</dt>
          <dd>{data.missing_dates.map(frenchDate).join(', ')} (aucun calcul ce jour-là)</dd>
        </>
      ) : null}
      <dt>Courses suivies</dt>
      <dd>
        {numberFormat.format(data.followed_trip_count)} sur {numberFormat.format(data.line_count)} lignes
        (départ et arrivée mesurés ou estimés)
      </dd>
      <dt>Collecte</dt>
      <dd>
        Annonces temps réel relevées toutes les 2 min
        {data.first_gps_date ? <>, positions GPS des véhicules toutes les 30 s depuis le {frenchDate(data.first_gps_date)}</> : null}
      </dd>
      {data.gps_departure_share !== null || data.gps_arrival_share !== null ? (
        <>
          <dt>Mesuré par GPS</dt>
          <dd>
            {percent(data.gps_departure_share)} des départs et {percent(data.gps_arrival_share)} des arrivées
            connus, sur les 7 dernières journées ; les autres sont estimés par TCL
          </dd>
        </>
      ) : null}
      {data.reduced_offer_days.length > 0 ? (
        <>
          <dt>Journées à offre réduite</dt>
          <dd>
            Plan de transport publié au dernier moment (grève, perturbation), comparé à l’horaire
            publié une semaine avant :
            <ul>
              {data.reduced_offer_days.map((day) => (
                <li key={day.service_date}>
                  {frenchDate(day.service_date)} : {numberFormat.format(day.planned_trip_count)} courses
                  au lieu de {numberFormat.format(day.reference_trip_count)}
                  {' '}({formatOfferChange(day.planned_trip_count / day.reference_trip_count - 1)})
                  {day.removed_line_count > 0 ? `, ${day.removed_line_count} lignes retirées` : ''}
                </li>
              ))}
            </ul>
          </dd>
        </>
      ) : null}
      {data.availability_share !== null ? (
        <>
          <dt>Disponibilité de la collecte</dt>
          <dd>
            {percent(data.availability_share, 1)} du temps sur les {data.availability_days} dernières journées
            {gaps.length > 0 ? (
              <ul>
                {gaps.map(([cause, seconds]) => (
                  <li key={cause}>
                    {causeLabel(cause)} :{' '}
                    {duration(seconds)}
                  </li>
                ))}
              </ul>
            ) : null}
          </dd>
        </>
      ) : null}
    </dl>
  );
}

function VersionSection({ about }: { about: AboutResponse }) {
  const version = about.version;
  return (
    <p className="project-info-note">
      {version ? (
        <>
          Version{' '}
          <a href={`${about.repository_url}/tree/${version.commit}`} rel="noreferrer">
            {version.version || version.commit.slice(0, 12)}
          </a>{' '}
          du {frenchDate(version.committed_at)}.{' '}
        </>
      ) : (
        <>Version de développement. </>
      )}
      Code source public :{' '}
      <a href={about.repository_url} rel="noreferrer">dépôt GitHub</a>.
    </p>
  );
}

function ChangelogSection({ about }: { about: AboutResponse }) {
  if (about.changelog.length === 0) {
    return null;
  }
  return (
    <div className="project-info-changelog">
      {about.changelog.map((day) => (
        <section key={day.date}>
          <h4>{day.date}</h4>
          {day.sections.map((section, index) => (
            <div key={`${section.title}-${index}`}>
              {section.title ? <h5>{section.title}</h5> : null}
              <ul>
                {section.items.map((item, itemIndex) => (
                  <li key={itemIndex}><Inline parts={item} /></li>
                ))}
              </ul>
            </div>
          ))}
        </section>
      ))}
      {about.changelog_day_count > about.changelog.length ? (
        <p className="project-info-note">
          <a href={`${about.repository_url}/blob/main/CHANGELOG.md`} rel="noreferrer">
            Journal complet des changements
          </a>
        </p>
      ) : null}
    </div>
  );
}

/** Encart replié « Les données du projet » : état des données, version et derniers changements. */
export default function ProjectInfo() {
  const [about, setAbout] = useState<AboutResponse | null>(null);
  const [state, setState] = useState<'idle' | 'loading' | 'error'>('idle');

  const load = () => {
    if (about || state === 'loading') {
      return;
    }
    setState('loading');
    fetch('/api/about')
      .then((response) => {
        if (!response.ok) {
          throw new Error(`HTTP ${response.status}`);
        }
        return response.json() as Promise<AboutResponse>;
      })
      .then((body) => {
        setAbout(body);
        setState('idle');
      })
      .catch(() => setState('error'));
  };

  return (
    <details
      className="page-help project-info"
      onToggle={(event) => {
        if (event.currentTarget.open) {
          load();
        }
      }}
    >
      <summary>Les données du projet : collecte, version, changements</summary>
      {state === 'loading' ? <p className="project-info-note">Chargement…</p> : null}
      {state === 'error' ? <p className="project-info-note">Informations indisponibles pour le moment.</p> : null}
      {about ? (
        <div className="project-info-body">
          <h3>État des données</h3>
          <DataSection about={about} />
          <h3>Version</h3>
          <VersionSection about={about} />
          <h3>Derniers changements</h3>
          <ChangelogSection about={about} />
        </div>
      ) : null}
    </details>
  );
}
