'use client';

import { useEffect, useRef, type ReactNode, type RefObject } from 'react';
import { createPortal } from 'react-dom';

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
  /** Élément qui défile (position de la liste gardée pendant la vue d'une course). */
  panelRef?: RefObject<HTMLElement | null>;
  children: ReactNode;
}

/**
 * Coque des panneaux latéraux (courses d'un créneau, détail d'une journée) : fond
 * cliquable, bouton « Fermer », Échap, focus donné au bouton puis rendu à l'élément
 * d'origine à la fermeture.
 */
export default function SidePanel({ kicker, title, summary, onClose, onBack, panelRef, children }: SidePanelProps) {
  const closeButtonRef = useRef<HTMLButtonElement>(null);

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
      else onClose();
    };
    document.addEventListener('keydown', closeOnEscape);
    return () => document.removeEventListener('keydown', closeOnEscape);
  }, [onClose, onBack]);

  if (typeof document === 'undefined') return null;
  return createPortal(
    <div className="trips-panel-backdrop" onClick={onClose}>
      <aside
        ref={panelRef}
        className="trips-panel"
        role="dialog"
        aria-modal="true"
        aria-label={`${title}, ${kicker}`}
        onClick={(event) => event.stopPropagation()}
      >
        <header className="trips-panel-header">
          <div>
            <span className="hour-tooltip-kicker">{kicker}</span>
            <h2>{title}</h2>
            {summary ? <span className="trips-panel-summary">{summary}</span> : null}
          </div>
          <button ref={closeButtonRef} type="button" className="trips-panel-close" onClick={onClose}>
            Fermer
          </button>
        </header>
        {children}
      </aside>
    </div>,
    document.body,
  );
}
