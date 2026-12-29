import { Suspense } from 'react';
import Dashboard from '@/components/Dashboard';
import LineLinks from '@/components/LineLinks';
import NetworkOverview from '@/components/NetworkOverview';
import PageHeading from '@/components/PageHeading';
import ProjectInfo from '@/components/ProjectInfo';
import StatusInfo from '@/components/StatusInfo';
import { DAY_ON_TIME_GREEN_MIN, DAY_ON_TIME_ORANGE_MIN, ON_TIME_MAX_SEC, PARTIAL_ARRIVAL_COVERAGE } from '@/lib/delays';
import type { Metadata } from 'next';
import { lineExists, loadLineSummary } from '@/lib/lines';
import { lineCard, SUMMARY_DAYS, summaryDescription, type LineSummaryData } from '@/lib/lineSummary';
import { SITE_DESCRIPTION, SITE_NAME, lineDescription, lineParam, linePath, lineTitle, siteUrl } from '@/lib/seo';

type PageProps = { searchParams: Promise<Record<string, string | string[] | undefined>> };

// Référencement (doc/site.md, « Référencement ») : un titre, une description, une URL canonique et
// un résumé rendu côté serveur par ligne. Une ligne inconnue ou une base injoignable
// retombent sur l'accueil.
async function resolveLine(
  searchParams: PageProps['searchParams'],
): Promise<{ lineId: string | null; summary: LineSummaryData | null }> {
  const requested = lineParam((await searchParams).line);
  if (!requested) return { lineId: null, summary: null };
  try {
    const summary = await loadLineSummary(requested);
    if (summary) return { lineId: requested, summary };
    return { lineId: (await lineExists(requested)) ? requested : null, summary: null };
  } catch (error) {
    console.error('Failed to load line summary:', error);
    return { lineId: null, summary: null };
  }
}

export async function generateMetadata({ searchParams }: PageProps): Promise<Metadata> {
  const { lineId, summary } = await resolveLine(searchParams);
  const base = siteUrl();
  const title = lineId ? lineTitle(lineId) : SITE_NAME;
  const extra = summary ? summaryDescription(summary) : null;
  const description = lineId ? [lineDescription(lineId), extra].filter(Boolean).join(' ') : SITE_DESCRIPTION;
  const path = linePath(lineId);
  return {
    title,
    description,
    ...(base
      ? {
          metadataBase: new URL(`${base}/`),
          alternates: { canonical: `${base}${path}` },
        }
      : {}),
    openGraph: {
      title,
      description,
      siteName: SITE_NAME,
      locale: 'fr_FR',
      type: 'website',
      ...(base ? { url: `${base}${path}` } : {}),
    },
  };
}

const percent = (share: number) => `${Math.round(share * 100)} %`;

export default async function HomePage({ searchParams }: PageProps) {
  const { lineId, summary } = await resolveLine(searchParams);
  return (
    <main className="page-shell">
      <header className="page-header">
        <div className="page-hero">
          <span className="page-hero-icon" aria-hidden="true">⏱️</span>
          <div>
            <PageHeading initialLine={lineId} />
            <p className="page-intro">
              Ponctualité, ralentissements et vitesse réelle des{' '}
              <strong>transports en commun lyonnais (TCL)</strong>, bus et trams, ligne par ligne, d’après
              les annonces temps réel et la position GPS des véhicules.
            </p>
          </div>
        </div>
        <ol className="page-steps">
          <li>Choisissez une ligne</li>
          <li>Voyez sa ponctualité et les tronçons où elle perd du temps</li>
          <li>Explorez heure par heure : un clic sur un jour ou une barre ouvre ses courses</li>
        </ol>
        <details className="page-help">
          <summary>Comment lire ces chiffres</summary>
          <h2>La ligne en général</h2>
          <ul>
            <li>
              La <strong>présentation</strong> porte sur les {SUMMARY_DAYS} dernières journées calculées : arrêts et
              temps du trajet le plus courant vers chaque terminus, ponctualité tous terminus confondus ; une arrivée est à l’heure à ±{ON_TIME_MAX_SEC / 60} min de l’horaire prévu.
            </li>
            <li>
              <strong>Où la ligne perd du temps</strong> : du lundi au vendredi sur quatre semaines,
              d’après les seules courses mesurées par GPS. Les <strong>ralentissements</strong> comparent
              le temps réel entre deux arrêts, matin et soir, à celui des heures calmes ;
              le <strong>retard sur l’horaire</strong> le compare au temps prévu, qui compte déjà une
              partie des ralentissements.
            </li>
            <li>
              La <strong>vitesse</strong> de la carte compte le temps passé aux arrêts : elle est plus basse
              que celle du véhicule quand il roule.
            </li>
            <li>La présentation et cet encart ne changent pas avec les filtres de terminus et de période.</li>
          </ul>
          <h2>Heure par heure</h2>
          <ul>
            <li>
              Les écarts comparent à l’horaire prévu le passage <strong>mesuré</strong> par la position
              GPS du véhicule (◉) quand il est suivi, sinon l’heure <strong>estimée</strong> en temps réel
              par TCL. Au départ, l’estimation reprend souvent l’heure prévue alors que le véhicule
              part 2 à 3 min plus tard : un écart au départ estimé est à lire avec prudence.
            </li>
            <li>
              Une course est <strong>suivie</strong> quand son départ et son arrivée sont mesurés ou estimés
              (l’arrivée peut être estimée jusqu’à 20 min avant le terminus, par TCL ou, à défaut,
              d’après la dernière position GPS du véhicule). Les courses sans
              temps réel ne comptent ni à l’heure ni en retard.
            </li>
            <li>
              Un créneau prend la couleur de son pire terminus, d’après l’écart médian des arrivées
              estimées. Il est <strong>hachuré</strong> si moins de {percent(PARTIAL_ARRIVAL_COVERAGE)} des
              courses prévues ont une arrivée estimée : la couleur repose alors sur peu de données.
            </li>
            <li>
              Une journée est verte si au moins {percent(DAY_ON_TIME_GREEN_MIN)} des arrivées estimées
              sont à ±{ON_TIME_MAX_SEC / 60} min, orange à partir de {percent(DAY_ON_TIME_ORANGE_MIN)},
              rouge en dessous.
            </li>
          </ul>
          <h2>Repères et cas particuliers</h2>
          <ul>
            <li>
              ⏸️ <strong>coupure de collecte</strong> : des relevés manquent, les statistiques peuvent
              être incomplètes. ⚠️ <strong>perturbation</strong> publiée par TCL sur la période ;
              ℹ️ <strong>information</strong> seulement (tarification, travaux à venir…).
            </li>
            <li>
              Les <strong>annonces incohérentes</strong> du flux (une course publiée sous l’identifiant
              d’une autre) sont affichées mais écartées des calculs.
            </li>
            <li>
              ↺ <strong>trajet modifié</strong> : d’après la position GPS du véhicule, la course a fait
              demi-tour avant son terminus ou est partie en cours de route (régulation). Ses heures,
              écarts et durée portent sur la partie desservie, et elle compte dans les statistiques.
            </li>
          </ul>
        </details>
      </header>
      <Dashboard
        initialSummary={summary ? { lineId: summary.lineId, card: lineCard(summary) } : null}
        overview={lineId ? null : (
          <Suspense fallback={<p className="status-message" role="status">Calcul de l’état du réseau…</p>}>
            <NetworkOverview />
          </Suspense>
        )}
      />
      <StatusInfo />
      <ProjectInfo />
      <LineLinks />
      <footer className="page-footer">
        Données : SYTRAL Mobilités et Métropole de Lyon,{' '}
        <a href="https://data.grandlyon.com" rel="noreferrer">data.grandlyon.com</a>.
        {' '}Projet indépendant, sans lien avec SYTRAL Mobilités, Keolis Lyon ou TCL.
      </footer>
    </main>
  );
}
