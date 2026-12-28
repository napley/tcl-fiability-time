'use client';

import { useCallback, useEffect, useRef, type ReactNode, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import { PANEL_HISTORY_KEY, TRIP_HISTORY_KEY } from './TripView';

interface SidePanelProps {
  kicker: string;
  title: string;
  /** Ligne de chiffres sous le titre. */
  summary?: ReactNode;
  onClose: () => void;
  /**
   * Vue d'une course ouverte dans le panneau : Échap y revient d'abord à la liste (premier
   * appui), le panneau ne se ferme qu'au second.
   */
  onBack?: () => void;
  /** Libellé du retour à la liste (« Courses de 08 h »), affiché avec `onBack`. */
  backLabel?: string;
  /** Élément qui défile (position de la liste gardée pendant la vue d'une course). */
  panelRef?: RefObject<HTMLElement | null>;
  children: ReactNode;
}

/**
 * Coque des panneaux latéraux (courses d'un créneau, détail d'une journée) : fond
 * cliquable, bouton « Fermer », Échap, focus donné au bouton puis rendu à l'élément
 * d'origine à la fermeture. Le panneau a sa propre entrée d'historique : le « précédent »
 * du navigateur ou du téléphone le ferme (après la vue d'une course, s'il y en a une), et
 * une fermeture par le panneau retire ses entrées pour ne pas laisser de « précédent » vide.
 */
export default function SidePanel({ kicker, title, summary, onClose, onBack, backLabel, panelRef, children }: SidePanelProps) {
  const closeButtonRef = useRef<HTMLButtonElement>(null);
  const onCloseRef = useRef(onClose);
  const closedRef = useRef(false);

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  /** Fermeture une seule fois, que l'historique ou le secours y arrive le premier. */
  const finishClose = useCallback(() => {
    if (closedRef.current) return;
    closedRef.current = true;
    onCloseRef.current();
  }, []);

  // Entrée d'historique du panneau (pas en double si l'effet est rejoué) ; « précédent » le
  // ferme dès que l'entrée courante n'est plus la sienne.
  useEffect(() => {
    if (!window.history.state?.[PANEL_HISTORY_KEY]) {
      window.history.pushState({ ...window.history.state, [PANEL_HISTORY_KEY]: true }, '');
    }
    const onPopState = () => {
      if (!window.history.state?.[PANEL_HISTORY_KEY]) finishClose();
    };
    window.addEventListener('popstate', onPopState);
    return () => window.removeEventListener('popstate', onPopState);
  }, [finishClose]);

  /** Fermer, fond, Échap : retour avant le panneau (une ou deux entrées), puis fermeture. */
  const requestClose = useCallback(() => {
    const state = window.history.state;
    if (!state?.[PANEL_HISTORY_KEY]) {
      finishClose();
      return;
    }
    window.history.go(state[TRIP_HISTORY_KEY] ? -2 : -1);
    // Secours si popstate n'arrivait pas : le panneau se ferme quand même.
    window.setTimeout(finishClose, 400);
  }, [finishClose]);

  // Focus à l'ouverture seulement : l'écoute d'Échap change avec la vue, pas le focus.
  useEffect(() => {
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    closeButtonRef.current?.focus();
    return () => {
      previousFocus?.focus();
    };
  }, []);

  useEffect(() => {
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      if (onBack) onBack();
      else requestClose();
    };
    document.addEventListener('keydown', closeOnEscape);
    return () => document.removeEventListener('keydown', closeOnEscape);
  }, [requestClose, onBack]);

  if (typeof document === 'undefined') return null;
  const closeButton = (
    <button ref={closeButtonRef} type="button" className="trips-panel-close" onClick={requestClose}>
      Fermer
    </button>
  );
  return createPortal(
    <div className="trips-panel-backdrop" onClick={requestClose}>
      <aside
        ref={panelRef}
        className="trips-panel"
        role="dialog"
        aria-modal="true"
        aria-label={`${title}, ${kicker}`}
        onClick={(event) => event.stopPropagation()}
      >
        {/* Vue d'une course : retour et fermeture sur une même ligne, au-dessus du titre. */}
        {onBack ? (
          <nav className="trips-panel-nav" aria-label="Panneau">
            <button type="button" className="trips-panel-close trips-panel-back" onClick={onBack}>
              <span aria-hidden="true">←</span>
              {backLabel}
            </button>
            {closeButton}
          </nav>
        ) : null}
        <header className={`trips-panel-header${onBack ? ' is-trip' : ''}`}>
          <div>
            <span className="hour-tooltip-kicker">{kicker}</span>
            <h2>{title}</h2>
            {summary && !onBack ? <span className="trips-panel-summary">{summary}</span> : null}
          </div>
          {onBack ? null : closeButton}
        </header>
        {children}
      </aside>
    </div>,
    document.body,
  );
}
