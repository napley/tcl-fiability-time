import type { Metadata } from 'next';
import { headers } from 'next/headers';
import { notFound } from 'next/navigation';
import AudienceVisitsChart from '@/components/AudienceVisitsChart';
import { parisDay, type AudienceKind } from '@/lib/audience';
import { audiencePassword, isAudienceAuthorized } from '@/lib/audienceAuth';
import {
  AUDIENCE_PERIOD_DAYS,
  audienceSummary,
  shiftDay,
  type AudienceRow,
  type AudienceSummary,
} from '@/lib/audienceSummary';
import { pool } from '@/lib/db';
import { SITE_NAME } from '@/lib/seo';

export const dynamic = 'force-dynamic';

export const metadata: Metadata = {
  title: `Audience · ${SITE_NAME}`,
  robots: { index: false, follow: false },
};

const KIND_LABELS: Record<AudienceKind, string> = {
  visite: 'Visites (chargements du site)',
  ligne: 'Lignes affichées',
  journee: 'Journées ouvertes',
  course: 'Courses ouvertes',
  carte: 'Cartes ouvertes',
};

const NUMBER = new Intl.NumberFormat('fr-FR');

function frenchDate(day: string): string {
  return `${day.slice(8, 10)}/${day.slice(5, 7)}/${day.slice(0, 4)}`;
}

async function loadSummary(today: string): Promise<AudienceSummary> {
  const result = await pool.query<AudienceRow>(
    `SELECT day::text AS day, kind, line_id, consulted_date::text AS consulted_date, count
       FROM site_audience
      WHERE day >= $1::date`,
    [shiftDay(today, -(AUDIENCE_PERIOD_DAYS - 1))],
  );
  return audienceSummary(result.rows, today);
}

/**
 * Page privée de la mesure d'audience (doc/site.md, « Mesure d'audience ») : 404 sans
 * `AUDIENCE_PASSWORD` ou sans le bon mot de passe (le proxy le demande avant).
 */
export default async function AudiencePage() {
  const password = audiencePassword();
  if (!isAudienceAuthorized((await headers()).get('authorization'), password)) notFound();

  const today = parisDay(new Date());
  let summary: AudienceSummary | null = null;
  try {
    summary = await loadSummary(today);
  } catch (error) {
    console.error('Failed to load the audience summary:', error);
  }

  return (
    <main className="page-shell audience-page">
      <h1>Audience du site</h1>
      <p className="audience-note">
        Compteurs par jour (heure de Paris), sans cookie ni donnée sur les visiteurs. Une visite est un chargement du
        site, pas une personne : à lire en tendance. Les navigateurs qui refusent le suivi ne sont pas comptés.
      </p>
      {summary === null ? (
        <p className="audience-note">Chiffres indisponibles pour le moment (base injoignable).</p>
      ) : (
        <>
          <section className="audience-section" aria-labelledby="audience-visits">
            <h2 id="audience-visits">Visites par jour, {AUDIENCE_PERIOD_DAYS} derniers jours</h2>
            <AudienceVisitsChart visits={summary.visitsByDay} />
          </section>

          <section className="audience-section" aria-labelledby="audience-totals">
            <h2 id="audience-totals">Totaux</h2>
            <table className="audience-table">
              <thead>
                <tr><th scope="col">Signal</th><th scope="col">7 jours</th><th scope="col">{AUDIENCE_PERIOD_DAYS} jours</th></tr>
              </thead>
              <tbody>
                {summary.totals.map((total) => (
                  <tr key={total.kind}>
                    <th scope="row">{KIND_LABELS[total.kind]}</th>
                    <td>{NUMBER.format(total.last7)}</td>
                    <td>{NUMBER.format(total.lastPeriod)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>

          <section className="audience-section" aria-labelledby="audience-lines">
            <h2 id="audience-lines">Lignes les plus consultées, {AUDIENCE_PERIOD_DAYS} jours</h2>
            {summary.topLines.length === 0 ? <p className="audience-note">Aucune ligne consultée.</p> : (
              <table className="audience-table">
                <thead>
                  <tr>
                    <th scope="col">Ligne</th><th scope="col">Total</th><th scope="col">Affichée</th>
                    <th scope="col">Journées</th><th scope="col">Courses</th><th scope="col">Cartes</th>
                  </tr>
                </thead>
                <tbody>
                  {summary.topLines.map((line) => (
                    <tr key={line.line}>
                      <th scope="row">{line.line}</th>
                      <td>{NUMBER.format(line.total)}</td>
                      <td>{NUMBER.format(line.ligne)}</td>
                      <td>{NUMBER.format(line.journee)}</td>
                      <td>{NUMBER.format(line.course)}</td>
                      <td>{NUMBER.format(line.carte)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>

          <section className="audience-section" aria-labelledby="audience-dates">
            <h2 id="audience-dates">Journées de service les plus consultées, {AUDIENCE_PERIOD_DAYS} jours</h2>
            <p className="audience-note">Panneaux de journée, courses et cartes ouverts pour cette journée.</p>
            {summary.topDates.length === 0 ? <p className="audience-note">Aucune journée consultée.</p> : (
              <table className="audience-table">
                <thead><tr><th scope="col">Journée</th><th scope="col">Consultations</th></tr></thead>
                <tbody>
                  {summary.topDates.map((date) => (
                    <tr key={date.date}>
                      <th scope="row">{frenchDate(date.date)}</th>
                      <td>{NUMBER.format(date.count)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>
        </>
      )}
    </main>
  );
}
