'use client';

import { useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from 'react';

interface EndDatePickerProps {
  value: string;
  minDate: string;
  /** Dernière date sélectionnable (période limitée), vide si aucune limite. */
  maxDate?: string;
  open: boolean;
  disabled: boolean;
  onChange: (value: string) => void;
  onOpenChange: (open: boolean) => void;
}

const weekDays = ['Lu', 'Ma', 'Me', 'Je', 'Ve', 'Sa', 'Di'];

function parseDate(value: string) {
  const [year, month, day] = value.split('-').map(Number);
  return new Date(year, month - 1, day);
}

function formatDate(date: Date) {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

function getMonthDate(value: string) {
  const date = value ? parseDate(value) : new Date();
  return new Date(date.getFullYear(), date.getMonth(), 1);
}

function getCalendarDates(month: Date) {
  const firstDay = new Date(month.getFullYear(), month.getMonth(), 1);
  const mondayOffset = (firstDay.getDay() + 6) % 7;
  const firstCalendarDay = new Date(month.getFullYear(), month.getMonth(), 1 - mondayOffset);

  return Array.from({ length: 42 }, (_, index) => {
    const date = new Date(firstCalendarDay);
    date.setDate(firstCalendarDay.getDate() + index);
    return date;
  });
}

function formatMonth(date: Date) {
  return new Intl.DateTimeFormat('fr-FR', { month: 'long', year: 'numeric' }).format(date);
}

function formatDay(date: Date) {
  return new Intl.DateTimeFormat('fr-FR', { dateStyle: 'full' }).format(date);
}

export default function EndDatePicker({
  value, minDate, maxDate = '', open, disabled, onChange, onOpenChange,
}: EndDatePickerProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const calendarRef = useRef<HTMLDivElement>(null);
  const [visibleMonth, setVisibleMonth] = useState(() => getMonthDate(value || minDate));
  const [focusedDate, setFocusedDate] = useState(value || minDate || formatDate(new Date()));
  const calendarDates = getCalendarDates(visibleMonth);

  useEffect(() => {
    if (!open) return;

    const focusedButton = calendarRef.current?.querySelector<HTMLButtonElement>(`[data-calendar-date="${focusedDate}"]`);
    focusedButton?.focus();
  }, [focusedDate, open, visibleMonth]);

  useEffect(() => {
    if (!open) return;

    function handlePointerDown(event: MouseEvent) {
      if (!containerRef.current?.contains(event.target as Node)) {
        onOpenChange(false);
      }
    }

    function handleKeyDown(event: globalThis.KeyboardEvent) {
      if (event.key === 'Escape') {
        onOpenChange(false);
        triggerRef.current?.focus();
      }
    }

    document.addEventListener('mousedown', handlePointerDown);
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handlePointerDown);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [onOpenChange, open]);

  function moveMonth(offset: number) {
    const nextMonth = new Date(visibleMonth.getFullYear(), visibleMonth.getMonth() + offset, 1);
    const nextMonthKey = formatDate(nextMonth).slice(0, 7);
    const minimumMonthKey = minDate.slice(0, 7);
    if (offset < 0 && minDate && nextMonthKey < minimumMonthKey) return;
    if (offset > 0 && maxDate && nextMonthKey > maxDate.slice(0, 7)) return;

    const firstSelectableDay = minDate && minDate.slice(0, 7) === nextMonthKey
      ? parseDate(minDate)
      : nextMonth;
    setVisibleMonth(nextMonth);
    setFocusedDate(formatDate(firstSelectableDay));
  }

  function moveFocus(date: Date) {
    if (minDate && formatDate(date) < minDate) return;
    if (maxDate && formatDate(date) > maxDate) return;
    setFocusedDate(formatDate(date));
    setVisibleMonth(new Date(date.getFullYear(), date.getMonth(), 1));
  }

  function handleDayKeyDown(event: ReactKeyboardEvent<HTMLButtonElement>, date: Date) {
    const offsets: Record<string, number> = {
      ArrowLeft: -1,
      ArrowRight: 1,
      ArrowUp: -7,
      ArrowDown: 7,
    };
    const offset = offsets[event.key];
    if (offset === undefined) return;

    event.preventDefault();
    const nextDate = new Date(date);
    nextDate.setDate(date.getDate() + offset);
    moveFocus(nextDate);
  }

  const selectedDateLabel = value
    ? new Intl.DateTimeFormat('fr-FR').format(parseDate(value))
    : 'Choisir une date';
  const previousMonth = new Date(visibleMonth.getFullYear(), visibleMonth.getMonth() - 1, 1);
  const previousMonthDisabled = Boolean(minDate && formatDate(previousMonth).slice(0, 7) < minDate.slice(0, 7));
  const nextMonth = new Date(visibleMonth.getFullYear(), visibleMonth.getMonth() + 1, 1);
  const nextMonthDisabled = Boolean(maxDate && formatDate(nextMonth).slice(0, 7) > maxDate.slice(0, 7));

  return (
    <div
      className="end-date-picker"
      ref={containerRef}
      onBlur={(event) => {
        if (!containerRef.current?.contains(event.relatedTarget as Node | null)) {
          onOpenChange(false);
        }
      }}
    >
      <button
        ref={triggerRef}
        className="end-date-trigger"
        type="button"
        disabled={disabled}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={`Date de fin : ${selectedDateLabel}`}
        onClick={() => onOpenChange(!open)}
      >
        <span>{selectedDateLabel}</span>
        <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <rect x="3" y="5" width="18" height="16" rx="2" />
          <path d="M16 3v4M8 3v4M3 10h18" />
        </svg>
      </button>

      {open ? (
        <div className="end-date-calendar" ref={calendarRef} role="dialog" aria-label="Choisir la date de fin">
          <div className="calendar-heading">
            <button
              className="calendar-month-button"
              type="button"
              aria-label="Mois précédent"
              disabled={previousMonthDisabled}
              onClick={() => moveMonth(-1)}
            >
              ‹
            </button>
            <strong aria-live="polite">{formatMonth(visibleMonth)}</strong>
            <button
              className="calendar-month-button"
              type="button"
              aria-label="Mois suivant"
              disabled={nextMonthDisabled}
              onClick={() => moveMonth(1)}
            >
              ›
            </button>
          </div>
          <div className="calendar-grid" aria-label={formatMonth(visibleMonth)}>
            {weekDays.map((day) => (
              <span className="calendar-weekday" key={day}>{day}</span>
            ))}
            {calendarDates.map((date) => {
              const dateValue = formatDate(date);
              const isCurrentMonth = date.getMonth() === visibleMonth.getMonth();
              const isBeforeMinimum = Boolean(minDate && dateValue < minDate);
              const isAfterMaximum = Boolean(maxDate && dateValue > maxDate);
              const classes = [
                'calendar-day',
                isCurrentMonth ? '' : 'calendar-day-outside',
                dateValue === value ? 'calendar-day-selected' : '',
              ].filter(Boolean).join(' ');

              return (
                <button
                  className={classes}
                  key={dateValue}
                  type="button"
                  aria-label={formatDay(date)}
                  aria-pressed={dateValue === value}
                  data-calendar-date={dateValue}
                  disabled={!isCurrentMonth || isBeforeMinimum || isAfterMaximum}
                  tabIndex={dateValue === focusedDate ? 0 : -1}
                  onFocus={() => setFocusedDate(dateValue)}
                  onKeyDown={(event) => handleDayKeyDown(event, date)}
                  onClick={() => {
                    onChange(dateValue);
                    onOpenChange(false);
                    triggerRef.current?.focus();
                  }}
                >
                  {date.getDate()}
                </button>
              );
            })}
          </div>
          {value ? (
            <button
              className="calendar-clear-button"
              type="button"
              onClick={() => {
                onChange('');
                onOpenChange(false);
                triggerRef.current?.focus();
              }}
            >
              Effacer la date
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}