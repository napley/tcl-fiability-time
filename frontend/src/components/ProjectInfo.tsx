'use client';

import { useState, type ReactNode } from 'react';
import { causeLabel } from '@/lib/collectionGaps';
import { formatOfferChange } from '@/lib/offer';
import type { AboutResponse, ChangelogInline, CollectionGapCause } from '@/types';

const numberFormat = new Intl.NumberFormat('fr-FR');

// Journées recalculées avec les calculs actuels : les précédentes gardent l'ancienne méthode
// (journée de 03:01 à 03:00), faute de GTFS de novembre 2026 pour les recalculer (doc/calculs.md).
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

function Stat({ value, label }: { value: string; label: string }) {
  return (
    <span className="project-info-stat">
      <b>{value}</b> {label}
    </span>
  );
}

function DataSection({ about }: { about: AboutResponse }) {
  const data = about.data;
  if (!data) {
    return <p className="project-info-note">État des données indisponible pour le moment.</p>;
  }
  const gaps = (Object.entries(data.gap_seconds) as [CollectionGapCause, number][]).filter(([, seconds]) => seconds > 0);
  const hasGps = data.gps_departure_share !== null || data.gps_arrival_share !== null;
  return (
    <>
      <div className="project-info-stats">
        <Stat value={numberFormat.format(data.day_count)} label={data.day_count > 1 ? 'journées calculées' : 'journée calculée'} />
        <Stat value={numberFormat.format(data.followed_trip_count)} label={`courses suivies sur ${numberFormat.format(data.line_count)} lignes`} />
        {hasGps ? (
          <Stat
            value={`${percent(data.gps_departure_share)} / ${percent(data.gps_arrival_share)}`}
            label="départs / arrivées mesurés par GPS"
          />
        ) : null}
        {data.availability_share !== null ? (
          <Stat value={percent(data.availability_share, 1)} label="de collecte disponible" />
        ) : null}
      </div>
      <p className="project-info-meta">
        Du {frenchDate(data.first_service_date)} au {frenchDate(data.last_service_date)}, la veille calculée chaque
        matin vers 6h
        {data.last_import_at ? (
          <>
            {' '}· dernier calcul le {frenchDate(data.last_import_at)} à{' '}
            {data.last_import_at.slice(11, 16).replace(':', 'h')}
            {data.last_import_service_date ? <> (journée du {frenchDate(data.last_import_service_date)})</> : null}
          </>
        ) : null}
        {data.last_service_date_gtfs ? (
          <> · horaire théorique publié par TCL le {frenchDate(data.last_service_date_gtfs)}</>
        ) : null}
      </p>
      <p className="project-info-meta">
        Annonces temps réel relevées toutes les 2 min
        {data.first_gps_date ? <>, positions GPS des véhicules toutes les 30 s depuis le {frenchDate(data.first_gps_date)}</> : null}
        {hasGps ? <> ; GPS sur les 7 dernières journées, les autres départs et arrivées sont estimés (annonces de TCL, quelques arrivées d’après la dernière position GPS)</> : null}
        {data.availability_share !== null ? <> ; disponibilité sur les {data.availability_days} dernières journées</> : null}.
      </p>
      {gaps.length > 0 ? (
        <p className="project-info-detail">
          <span className="project-info-detail-label">Coupures de collecte</span>
          {gaps.map(([cause, seconds]) => (
            <span key={cause} className="project-info-chip">
              {causeLabel(cause)} : {duration(seconds)}
            </span>
          ))}
        </p>
      ) : null}
      {data.missing_dates.length > 0 ? (
        <p className="project-info-detail">
          <span className="project-info-detail-label">Journées manquantes (aucun calcul)</span>
          {data.missing_dates.map((day) => (
            <span key={day} className="project-info-chip">{frenchDate(day)}</span>
          ))}
        </p>
      ) : null}
      {data.reduced_offer_days.length > 0 ? (
        <div className="project-info-detail">
          <span className="project-info-detail-label">
            Offre réduite (plan de transport publié au dernier moment, comparé à l’horaire publié une semaine avant)
          </span>
          {data.reduced_offer_days.map((day) => (
            <span
              key={day.service_date}
              className="project-info-chip is-offer"
              title={`${numberFormat.format(day.planned_trip_count)} courses au lieu de ${numberFormat.format(day.reference_trip_count)}${day.removed_line_count > 0 ? `, ${day.removed_line_count} lignes retirées` : ''}`}
            >
              {frenchDate(day.service_date).slice(0, 5)}{' '}
              {formatOfferChange(day.planned_trip_count / day.reference_trip_count - 1)}
              {day.removed_line_count > 0 ? ` · ${day.removed_line_count} lignes retirées` : ''}
            </span>
          ))}
        </div>
      ) : null}
      {data.first_service_date && data.first_service_date < FULL_CALCULATION_SINCE ? (
        <p className="project-info-note">
          Calcul complet depuis le {frenchDate(FULL_CALCULATION_SINCE)} ; les journées précédentes suivent l’ancienne
          méthode (journée de 03h01 à 03h00, sans les corrections de calcul de décembre), leurs chiffres sont moins
          fiables.
        </p>
      ) : null}
    </>
  );
}

function VersionSection({ about }: { about: AboutResponse }) {
  const version = about.version;
  return (
    <p className="project-info-line">
      {version ? (
        <>
          <a href={`${about.repository_url}/tree/${version.commit}`} rel="noreferrer">
            {version.version || version.commit.slice(0, 12)}
          </a>{' '}
          du {frenchDate(version.committed_at)}
        </>
      ) : (
        <>Version de développement</>
      )}
      {' '}· code source public sur le <a href={about.repository_url} rel="noreferrer">dépôt GitHub</a>
    </p>
  );
}

function ChangelogSection({ about }: { about: AboutResponse }) {
  if (about.changelog.length === 0) {
    return <p className="project-info-line">Aucun changement publié.</p>;
  }
  return (
    <div className="project-info-changelog">
      {about.changelog.map((day) => (
        <section key={day.date} className="project-info-day">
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
        <p className="project-info-line">
          <a href={`${about.repository_url}/blob/main/CHANGELOG.md`} rel="noreferrer">
            Journal complet des changements →
          </a>
        </p>
      ) : null}
    </div>
  );
}

function PanelRow({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="project-info-row">
      <h3>{title}</h3>
      <div>{children}</div>
    </section>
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
          <PanelRow title="Données">
            <DataSection about={about} />
          </PanelRow>
          <PanelRow title="Version">
            <VersionSection about={about} />
          </PanelRow>
          <PanelRow title="Changements">
            <ChangelogSection about={about} />
          </PanelRow>
        </div>
      ) : null}
      {/* Mesure d'audience (lib/audience.ts) : transparence, sans bandeau de consentement. */}
      <p className="project-info-note">
        Le site compte ses visites et les pages consultées, sans cookie ni donnée sur les visiteurs.
      </p>
    </details>
  );
}
