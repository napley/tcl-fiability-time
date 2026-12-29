'use client';

import dynamic from 'next/dynamic';
import { useEffect, useRef, useState } from 'react';
import MapCredits from './MapCredits';
import { DRIFT_SLOW_MAX_SEC, DRIFT_STEADY_MAX_SEC } from '@/lib/delays';
import { formatAdvance, formatEarlyShare } from '@/lib/earlyPassages';
import { summaryPeriod } from '@/lib/lineSummary';
import {
  CALM_HOURS,
  delayText,
  EVENING_PEAK,
  formatExtraTime,
  formatLostTime,
  formatRunTime,
  isPeak,
  MORNING_PEAK,
  peakHours,
  SLOWDOWN_BAD_SEC,
  SLOWDOWN_MIN_SEC,
  SLOWDOWN_MIN_SHARE,
  slowdownLevel,
  slowdownsHeadline,
  slowSegmentsHeadline,
} from '@/lib/slowSegments';
import { NO_SPEED_COLOR, sectionKey, SPEED_CLASSES, type SpeedMoment } from '@/lib/slowSegmentsMap';
import { driftClass } from '@/lib/tripStops';
import type { DayMoment, EmptyGroupReason, SlowdownGroup, SlowSegmentGroup, SlowSegmentsResponse } from '@/types';

// Chargée quand un bloc approche de l'écran : ni MapLibre ni le fond de carte n'alourdissent la page avant.
const SlowSegmentsMap = dynamic(() => import('./SlowSegmentsMap'), {
  ssr: false,
  loading: () => <p className="status-message" role="status">Chargement de la carte…</p>,
});

const MORNING_LABEL = `Matin ${MORNING_PEAK.from}\u00a0h–${MORNING_PEAK.to}\u00a0h`;
const CALM_LABEL = 'Heures calmes';
const EVENING_LABEL = `Soir ${EVENING_PEAK.from}\u00a0h–${EVENING_PEAK.to}\u00a0h`;

const MOMENTS: { value: SpeedMoment; label: string }[] = [
  { value: 'calm', label: CALM_LABEL },
  { value: 'morning', label: MORNING_LABEL },
  { value: 'evening', label: EVENING_LABEL },
];

function periodText(data: SlowSegmentsResponse): string {
  if (!data.firstDate || !data.lastDate) return '';
  const period = summaryPeriod({ firstDate: data.firstDate, lastDate: data.lastDate });
  const holidays = data.schoolHolidayCount > 0 ? `, dont ${data.schoolHolidayCount} de vacances scolaires` : '';
  return `Du lundi au vendredi, ${period} (${data.dayCount} journée${data.dayCount > 1 ? 's' : ''}${holidays}).`;
}

export type SlowView = 'slowdown' | 'schedule';

const VIEW_LABELS: Record<SlowView, string> = {
  slowdown: 'Ralentissements',
  schedule: 'Retard sur l’horaire',
};

/** Question à laquelle répond chaque onglet, sous son nom. */
const VIEW_HINTS: Record<SlowView, string> = {
  slowdown: 'Où roule-t-elle moins vite aux heures de pointe ?',
  schedule: 'Où et quand prend-elle du retard ?',
};

interface CardValue {
  label: string;
  text: string;
  /** Couleur : du temps en plus (`extra`) s'il y en a un, sinon de la valeur elle-même. */
  className: string;
  /** Temps en plus qu'aux heures calmes, sous un temps de trajet ralenti. */
  extra?: string;
}

interface CardRow {
  key: string;
  from: string;
  to: string;
  values: CardValue[];
}

/** Lignes d'un bloc : temps de parcours réels, ou temps perdu sur l'horaire. */
function slowdownRows(group: SlowdownGroup): CardRow[] {
  return group.segments.map((segment) => ({
    key: sectionKey(segment),
    from: segment.from_name,
    to: segment.to_name,
    values: [
      { label: CALM_LABEL, text: formatRunTime(segment.calm_sec), className: '' },
      ...([[MORNING_LABEL, segment.morning_sec], [EVENING_LABEL, segment.evening_sec]] as const).map(([label, seconds]) => {
        const className = slowdownLevel(segment.calm_sec, seconds);
        const slowed = className === 'is-slow' || className === 'is-bad';
        return {
          label,
          text: formatRunTime(seconds),
          className,
          extra: slowed && seconds !== null ? formatExtraTime(segment.calm_sec, seconds) : undefined,
        };
      }),
    ],
  }));
}

function scheduleRows(group: SlowSegmentGroup, extra: DayMoment | null): CardRow[] {
  return group.segments.map((segment) => ({
    key: sectionKey(segment),
    from: segment.from_name,
    to: segment.to_name,
    values: ([
      ['Journée', segment.mean_sec], [MORNING_LABEL, segment.morning_sec], [EVENING_LABEL, segment.evening_sec],
      ...(extra ? [[`Pire moment, ${peakHours(extra)}`, segment.worst_sec] as const] : []),
    ] as const).map(([label, seconds]) => ({ label, text: formatLostTime(seconds), className: driftClass(seconds) })),
  }));
}

/** « 11 h–14 h », ou « avant 7 h » et « après 19 h » aux bouts de la journée. */
const hours = (moment: DayMoment) => (moment.from === 0 || moment.to === 24
  ? peakHours(moment).replace(/ h$/, '\u00a0h') : `${moment.from}\u00a0h–${moment.to}\u00a0h`);
const PEAK_HEADINGS = [
  { name: 'Matin', detail: hours(MORNING_PEAK) },
  { name: 'Soir', detail: hours(EVENING_PEAK) },
];
/** En-têtes sur deux lignes : le moment, puis ses heures. */
const HEADINGS: Record<SlowView, { name: string; detail: string }[]> = {
  slowdown: [{ name: 'Calme', detail: 'hors pointe' }, ...PEAK_HEADINGS],
  schedule: [{ name: 'Journée', detail: 'moyenne' }, ...PEAK_HEADINGS],
};

/** Valeur d'un tronçon : la couleur ne porte que sur le temps perdu, en pastille. */
function SegmentValue({ label, text, className, extra }: CardValue) {
  const pill = className === 'is-slow' || className === 'is-bad' ? `slow-segments-pill ${className}` : undefined;
  return (
    <span className="slow-segments-value">
      <span className="visually-hidden">{label} : </span>
      <span className={extra ? undefined : pill}>{text}</span>
      {extra ? <span className={pill}>{extra}</span> : null}
    </span>
  );
}

const LIST_TITLES: Record<SlowView, string> = {
  slowdown: 'Tronçons ralentis',
  schedule: 'Tronçons où le retard augmente',
};

const minutes = (seconds: number) => seconds / 60;

/** Couleurs du tableau : du temps perdu, à ne pas confondre avec les vitesses de la carte. */
function TableLegend({ view }: { view: SlowView }) {
  return (
    <p className="slow-segments-legend">
      <strong>Tableaux</strong>
      {view === 'slowdown' ? (
        <>
          <span>temps de trajet d’un arrêt au suivant</span>
          <span>
            <i className="is-cell is-slow" />
            au moins {SLOWDOWN_MIN_SEC} s et {Math.round(SLOWDOWN_MIN_SHARE * 100)} % de plus qu’aux heures calmes
          </span>
          <span><i className="is-cell is-bad" />plus de {minutes(SLOWDOWN_BAD_SEC)} min de plus</span>
        </>
      ) : (
        <>
          <span>retard pris d’un arrêt au suivant, en minutes</span>
          <span><i className="is-cell is-slow" />plus de {minutes(DRIFT_STEADY_MAX_SEC)} min</span>
          <span><i className="is-cell is-bad" />plus de {minutes(DRIFT_SLOW_MAX_SEC)} min</span>
        </>
      )}
    </p>
  );
}

/** Légende commune à toutes les cartes, affichée une fois au-dessus des blocs. */
function MapLegend({ view }: { view: SlowView }) {
  return (
    <p className="slow-segments-legend">
      <strong>Cartes</strong>
      {view === 'slowdown' ? (
        <>
          <span>vitesse réelle, arrêts compris</span>
          {SPEED_CLASSES.map(({ color, label }) => (
            <span key={label}><i style={{ backgroundColor: color }} />{label}</span>
          ))}
          <span><i style={{ backgroundColor: NO_SPEED_COLOR }} />non mesuré (premier tronçon) ou trop peu de passages</span>
          <span><i className="is-outlined" />tronçon du tableau</span>
        </>
      ) : (
        <>
          <span>retard pris au pire moment</span>
          <span><i className="is-slow" />plus de {minutes(DRIFT_STEADY_MAX_SEC)} min</span>
          <span><i className="is-bad" />plus de {minutes(DRIFT_SLOW_MAX_SEC)} min</span>
          <span><i className="is-route" />reste de la ligne</span>
        </>
      )}
      <span><b aria-hidden="true">➤</b> sens de circulation</span>
    </p>
  );
}

/** Bloc d'un terminus sans tronçon retenu : pourquoi. */
function emptyText(view: SlowView, reason: EmptyGroupReason | undefined): string {
  if (reason?.kind === 'shared') return `Tronçons communs avec le sens vers ${reason.direction_id} : voir son bloc.`;
  if (reason?.kind === 'insufficient') return 'Pas assez de passages mesurés pour le dire.';
  return view === 'slowdown' ? 'Aucun ralentissement marqué dans ce sens.'
    : 'Aucun tronçon ne fait perdre plus d’une minute à lui seul.';
}

interface GroupCardProps {
  lineId: string;
  view: SlowView;
  group: SlowSegmentGroup | SlowdownGroup;
  rows: CardRow[];
  moment: SpeedMoment;
  /** Pire moment de la ligne, quatrième colonne de « Retard sur l'horaire » hors heures de pointe. */
  extra: DayMoment | null;
}

/** Bloc d'un terminus : ses tronçons, puis la carte de ce sens. */
function GroupCard({ lineId, view, group, rows, moment, extra }: GroupCardProps) {
  const headings = view === 'schedule' && extra
    ? [...HEADINGS.schedule, { name: 'Pire moment', detail: hours(extra) }] : HEADINGS[view];
  const valuesClass = `slow-segments-values${headings.length > 3 ? ' is-four' : ''}`;
  const [selected, setSelected] = useState<string | null>(null);
  const mapRef = useRef<HTMLDivElement>(null);
  const [mapWanted, setMapWanted] = useState(false);

  // Carte demandée seulement quand sa place approche de l'écran.
  useEffect(() => {
    const element = mapRef.current;
    if (!element) return;
    const observer = new IntersectionObserver((entries) => {
      if (!entries.some((entry) => entry.isIntersecting)) return;
      setMapWanted(true);
      observer.disconnect();
    }, { rootMargin: '200px' });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  // Tronçon choisi dans la liste : la carte s'y cadre, ramenée à l'écran si elle en est sortie.
  const showOnMap = (key: string) => {
    setSelected(key);
    mapRef.current?.scrollIntoView({ block: 'nearest' });
  };

  return (
    <div className="slow-segments-group">
      <h3>Vers {group.direction_id}</h3>
      <div>
        {rows.length > 0 ? (
          <div className="slow-segments-row is-head" aria-hidden="true">
            <span className="slow-segments-name">{LIST_TITLES[view]}</span>
            <div className={valuesClass}>
              {headings.map(({ name, detail }) => <span key={name}><b>{name}</b>{detail}</span>)}
            </div>
          </div>
        ) : null}
        {rows.length === 0 ? <p className="slow-segments-empty">{emptyText(view, group.empty)}</p> : null}
        <ul>
          {rows.map((row) => (
            <li key={row.key} className={`slow-segments-row${selected === row.key ? ' is-selected' : ''}`}>
              <button
                type="button"
                className="slow-segments-name"
                title="Voir ce tronçon sur la carte"
                onClick={() => showOnMap(row.key)}
              >
                <span>{row.from}</span>{' '}
                <span><span aria-hidden="true">→ </span><span className="visually-hidden">vers </span>{row.to}</span>
              </button>
              <div className={valuesClass}>
                {row.values.map((value) => <SegmentValue key={value.label} {...value} />)}
              </div>
            </li>
          ))}
        </ul>
      </div>
      <div ref={mapRef} className="slow-segments-map-place">
        {mapWanted ? (
          <SlowSegmentsMap
            lineId={lineId}
            view={view}
            group={group}
            moment={moment}
            selected={selected}
            onSelect={setSelected}
          />
        ) : null}
      </div>
    </div>
  );
}

const TITLE = 'Où la ligne perd du temps';

/**
 * Encart « Où la ligne perd du temps » (doc/site.md), sous le résumé de la ligne et comme lui
 * indépendant des filtres : une phrase, puis un bloc par terminus. Facultatif : rien ne s'affiche
 * en cas d'erreur ou sans assez de courses suivies par GPS.
 */
export default function SlowSegments({ lineId }: { lineId: string }) {
  const [data, setData] = useState<SlowSegmentsResponse | null>(null);
  const [failed, setFailed] = useState(false);
  const [chosenView, setChosenView] = useState<SlowView>('slowdown');
  const [moment, setMoment] = useState<SpeedMoment>('evening');

  useEffect(() => {
    const controller = new AbortController();
    fetch(`/api/lines/slow-segments?${new URLSearchParams({ line: lineId })}`, { signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error();
        setData(await response.json() as SlowSegmentsResponse);
      })
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true);
      });
    return () => controller.abort();
  }, [lineId]);

  if (failed || data?.evaluatedSegments === 0) return null;
  if (!data) return <p className="slow-segments is-line"><strong>{TITLE}</strong> : calcul en cours…</p>;
  const { worstMoment } = data;
  const extra = worstMoment && !isPeak(worstMoment) ? worstMoment : null;
  const headline = slowdownsHeadline(data.slowdowns) ?? slowSegmentsHeadline(data.groups, extra);
  // Sans assez de courses aux heures calmes, pas de comparaison possible : seul le retard sur l'horaire.
  const views = (['slowdown', 'schedule'] as const)
    .filter((item) => (item === 'slowdown' ? data.slowdowns : data.groups).length > 0);
  if (views.length === 0) return null;
  const view = views.includes(chosenView) ? chosenView : views[0];
  const cards = view === 'slowdown'
    ? data.slowdowns.map((group) => ({ group, rows: slowdownRows(group) }))
    : data.groups.map((group) => ({ group, rows: scheduleRows(group, extra) }));
  return (
    <section className="slow-segments" aria-labelledby="slow-segments-title">
      <h2 id="slow-segments-title">{TITLE}</h2>
      <p className="slow-segments-headline">{headline ? `Surtout ${headline}.` : 'Aucun point noir marqué.'}</p>
      {views.length > 1 ? (
        <div className="slow-segments-views" role="group" aria-label="Mesure affichée">
          {views.map((item) => (
            <button
              key={item}
              type="button"
              className={`slow-segments-view${item === view ? ' is-active' : ''}`}
              aria-pressed={item === view}
              onClick={() => setChosenView(item)}
            >
              <strong>{VIEW_LABELS[item]}</strong>
              <span>{VIEW_HINTS[item]}</span>
            </button>
          ))}
        </div>
      ) : null}
      <p className="slow-segments-period">
        {view === 'slowdown'
          ? `Temps de trajet réel entre deux arrêts aux heures de pointe, comparé aux heures calmes (avant ${CALM_HOURS.before} h et après ${CALM_HOURS.from} h). `
          : 'Temps perdu en moyenne entre deux arrêts par rapport à l’horaire prévu. '}
        {periodText(data)}
      </p>
      {view === 'schedule' && worstMoment && data.delays.length > 0 ? (
        <div className="slow-segments-delays">
          <p><strong>Moment le plus en retard : {peakHours(worstMoment)}</strong> (retards médians)</p>
          <ul>
            {data.delays.map((delay) => (
              <li key={delay.direction_id}>
                Vers {delay.direction_id} : {delayText(delay, data.groups.find((group) => group.direction_id === delay.direction_id))}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      <div className="slow-segments-settings">
        <TableLegend view={view} />
        <MapLegend view={view} />
        {view === 'slowdown' ? (
          <div className="slow-segments-moment">
            <span id="slow-segments-moment-label">Vitesse affichée sur les cartes</span>
            <div className="trip-view-tabs" role="group" aria-labelledby="slow-segments-moment-label">
              {MOMENTS.map(({ value, label }) => (
                <button
                  key={value}
                  type="button"
                  className={`trip-view-tab${value === moment ? ' is-active' : ''}`}
                  aria-pressed={value === moment}
                  onClick={() => setMoment(value)}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>
        ) : null}
      </div>
      <div className="slow-segments-groups">
        {cards.map(({ group, rows }) => (
          <GroupCard
            key={`${view}:${group.direction_id}`}
            lineId={lineId}
            view={view}
            group={group}
            rows={rows}
            moment={moment}
            extra={extra}
          />
        ))}
      </div>
      {data.earlyStops.length > 0 ? (
        <div className="slow-segments-early">
          <h3>Arrêts où elle passe souvent en avance</h3>
          <p>
            Passages plus d’une minute avant l’horaire, sans attente avant l’arrêt suivant : en arrivant à l’heure, on rate
            son véhicule.
          </p>
          <div>
            {data.earlyStops.map(({ direction_id, stops }) => (
              <section key={direction_id}>
                <h4>Vers {direction_id}</h4>
                <ul>
                  {stops.map(({ stop_id, stop_name, share, delay_sec }) => (
                    <li key={stop_id}>
                      <span>{stop_name}</span>
                      <span><strong>{formatEarlyShare(share)}</strong> des passages, {formatAdvance(delay_sec)} d’avance</span>
                    </li>
                  ))}
                </ul>
              </section>
            ))}
          </div>
        </div>
      ) : null}
      <p className="slow-segments-note">
        {view === 'slowdown'
          ? 'Temps médians des courses mesurées par GPS, temps à l’arrêt compris.'
          : `Moyennes des courses mesurées par GPS.${data.roundedSchedule
            ? ' Horaires arrondis à la minute sur cette ligne : un écart d’une minute environ peut venir de l’arrondi.' : ''}`}
      </p>
      <MapCredits />
    </section>
  );
}
