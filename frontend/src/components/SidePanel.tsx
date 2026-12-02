'use client';

import { useEffect, useRef, type ReactNode } from 'react';
import { createPortal } from 'react-dom';

interface SidePanelProps {
  kicker: string;
  title: string;
  /** Ligne de chiffres sous le titre. */
  summary?: ReactNode;
  onClose: () => void;
  children: ReactNode;
}

/**
 * Coque des panneaux latéraux (courses d'un créneau, détail d'une journée) : fond
 * cliquable, bouton « Fermer », Échap, focus donné au bouton puis rendu à l'élément
 * d'origine à la fermeture.
 */
export default function SidePanel({ kicker, title, summary, onClose, children }: SidePanelProps) {
  const closeButtonRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    closeButtonRef.current?.focus();
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', closeOnEscape);
    return () => {
      document.removeEventListener('keydown', closeOnEscape);
      previousFocus?.focus();
    };
  }, [onClose]);

  if (typeof document === 'undefined') return null;
  return createPortal(
    <div className="trips-panel-backdrop" onClick={onClose}>
      <aside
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
