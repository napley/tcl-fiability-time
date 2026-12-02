'use client';

import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
} from 'react';
import { createPortal } from 'react-dom';

interface HoverPopoverProps {
  /** Classe du bouton déclencheur (badge, pastille…). */
  triggerClassName: string;
  /** Libellé accessible du déclencheur. */
  triggerLabel: string;
  triggerContent?: ReactNode;
  triggerStyle?: CSSProperties;
  /** Classe ajoutée à `hour-tooltip` pour le popover. */
  popoverClassName?: string;
  tooltipsEnabled: boolean;
  /**
   * Empêche l'action par défaut du clic : dans un `<summary>` (grille mobile), le
   * toucher ouvre le popover sans replier la journée.
   */
  preventDefaultClick?: boolean;
  children: ReactNode;
}

interface PopoverPosition {
  left: number;
  top: number;
}

/**
 * Popover commun des badges de la grille : ouverture au survol, au focus, au clic ou
 * au toucher, fermeture différée (le pointeur peut passer sur le popover), au clic
 * extérieur ou avec Échap ; rendu dans document.body, au-dessus ou en dessous du
 * déclencheur selon la place disponible.
 */
export default function HoverPopover({
  triggerClassName,
  triggerLabel,
  triggerContent,
  triggerStyle,
  popoverClassName,
  tooltipsEnabled,
  preventDefaultClick = false,
  children,
}: HoverPopoverProps) {
  const popoverId = useId();
  const triggerRef = useRef<HTMLButtonElement>(null);
  const popoverRef = useRef<HTMLDivElement>(null);
  const closeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [open, setOpen] = useState(false);
  const [position, setPosition] = useState<PopoverPosition | null>(null);
  const visible = open && tooltipsEnabled;

  function cancelClose() {
    if (closeTimer.current !== null) {
      clearTimeout(closeTimer.current);
      closeTimer.current = null;
    }
  }

  function scheduleClose() {
    cancelClose();
    closeTimer.current = setTimeout(() => {
      setOpen(false);
      closeTimer.current = null;
    }, 140);
  }

  function openPopover() {
    if (!tooltipsEnabled) return;
    cancelClose();
    setOpen(true);
  }

  useEffect(() => () => {
    if (closeTimer.current !== null) clearTimeout(closeTimer.current);
  }, []);

  useEffect(() => {
    if (!visible) return;

    const closeOnOutsideClick = (event: PointerEvent) => {
      const target = event.target;
      if (!(target instanceof Node)
        || (!triggerRef.current?.contains(target) && !popoverRef.current?.contains(target))) {
        setOpen(false);
      }
    };
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false);
    };

    document.addEventListener('pointerdown', closeOnOutsideClick);
    document.addEventListener('keydown', closeOnEscape);
    return () => {
      document.removeEventListener('pointerdown', closeOnOutsideClick);
      document.removeEventListener('keydown', closeOnEscape);
    };
  }, [visible]);

  useLayoutEffect(() => {
    if (!visible) return;

    const updatePosition = () => {
      const trigger = triggerRef.current;
      const popover = popoverRef.current;
      if (!trigger || !popover) return;

      const anchor = trigger.getBoundingClientRect();
      const bounds = popover.getBoundingClientRect();
      const margin = 12;
      const gap = 8;
      const maxLeft = Math.max(margin, window.innerWidth - bounds.width - margin);
      const left = Math.min(maxLeft, Math.max(margin, anchor.right - bounds.width));
      const spaceAbove = anchor.top - margin;
      const spaceBelow = window.innerHeight - anchor.bottom - margin;
      let top: number;

      if (spaceAbove >= bounds.height + gap) {
        top = anchor.top - bounds.height - gap;
      } else if (spaceBelow >= bounds.height + gap) {
        top = anchor.bottom + gap;
      } else if (spaceAbove >= spaceBelow) {
        top = anchor.top - bounds.height - gap;
      } else {
        top = anchor.bottom + gap;
      }

      top = Math.max(margin, Math.min(top, window.innerHeight - bounds.height - margin));
      setPosition({ left, top });
    };

    updatePosition();
    window.addEventListener('resize', updatePosition);
    window.addEventListener('scroll', updatePosition, true);
    return () => {
      window.removeEventListener('resize', updatePosition);
      window.removeEventListener('scroll', updatePosition, true);
    };
  }, [visible, children]);

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        className={triggerClassName}
        style={triggerStyle}
        aria-label={triggerLabel}
        aria-describedby={visible ? popoverId : undefined}
        aria-expanded={visible}
        onMouseEnter={openPopover}
        onMouseLeave={scheduleClose}
        onFocus={openPopover}
        onBlur={scheduleClose}
        onClick={(event) => {
          if (preventDefaultClick) event.preventDefault();
          openPopover();
        }}
      >
        {triggerContent}
      </button>
      {visible && typeof document !== 'undefined' ? createPortal(
        <div
          ref={popoverRef}
          id={popoverId}
          className={`hour-tooltip${popoverClassName ? ` ${popoverClassName}` : ''}`}
          role="tooltip"
          style={position
            ? { left: `${position.left}px`, top: `${position.top}px` }
            : { left: '-10000px', top: '-10000px', visibility: 'hidden' }}
          onMouseEnter={cancelClose}
          onMouseLeave={scheduleClose}
        >
          {children}
        </div>,
        document.body,
      ) : null}
    </>
  );
}
