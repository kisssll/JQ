import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import "./RumiDatePicker.css";

type RumiDatePickerProps = {
  label: string;
  value: string;
  onChange: (date: string) => void;
  displayValue?: string;
  min?: string;
  max?: string;
  disabled?: boolean;
};

type PopoverPosition = { left: number; top: number };

const WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];
const DATE_PATTERN = /^(\d{4})-(\d{2})-(\d{2})$/;

function parseISODate(value: string) {
  const match = DATE_PATTERN.exec(value);
  if (!match) return null;
  const [, yearText, monthText, dayText] = match;
  const year = Number(yearText);
  const month = Number(monthText);
  const day = Number(dayText);
  const date = new Date(Date.UTC(year, month - 1, day));
  if (date.getUTCFullYear() !== year || date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day) return null;
  return { year, month, day };
}

function isoDate(year: number, month: number, day: number) {
  const date = new Date(Date.UTC(year, month - 1, day));
  return `${date.getUTCFullYear()}-${String(date.getUTCMonth() + 1).padStart(2, "0")}-${String(date.getUTCDate()).padStart(2, "0")}`;
}

function todayISO() {
  const today = new Date();
  return `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
}

function addDays(value: string, count: number) {
  const parts = parseISODate(value);
  if (!parts) return value;
  const date = new Date(Date.UTC(parts.year, parts.month - 1, parts.day + count));
  return isoDate(date.getUTCFullYear(), date.getUTCMonth() + 1, date.getUTCDate());
}

function shiftMonth(value: string, count: number) {
  const parts = parseISODate(value);
  if (!parts) return value;
  const monthStart = new Date(Date.UTC(parts.year, parts.month - 1 + count, 1));
  const year = monthStart.getUTCFullYear();
  const month = monthStart.getUTCMonth() + 1;
  const lastDay = new Date(Date.UTC(year, month, 0)).getUTCDate();
  return isoDate(year, month, Math.min(parts.day, lastDay));
}

function monthDays(value: string) {
  const parts = parseISODate(value);
  if (!parts) return [];
  const first = new Date(Date.UTC(parts.year, parts.month - 1, 1));
  const mondayOffset = (first.getUTCDay() + 6) % 7;
  const start = addDays(isoDate(parts.year, parts.month, 1), -mondayOffset);
  return Array.from({ length: 42 }, (_, index) => addDays(start, index));
}

function formatMonth(value: string) {
  const parts = parseISODate(value);
  if (!parts) return "";
  return new Intl.DateTimeFormat("ru-RU", { month: "long", year: "numeric", timeZone: "UTC" })
    .format(new Date(Date.UTC(parts.year, parts.month - 1, 1)));
}

function formatDate(value: string) {
  const parts = parseISODate(value);
  if (!parts) return "";
  return new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" })
    .format(new Date(Date.UTC(parts.year, parts.month - 1, parts.day)));
}

function weekdayStart(value: string) {
  const parts = parseISODate(value);
  if (!parts) return value;
  const weekday = new Date(Date.UTC(parts.year, parts.month - 1, parts.day)).getUTCDay();
  return addDays(value, -((weekday + 6) % 7));
}

function revealDayInPopover(day: HTMLButtonElement, popover: HTMLDivElement) {
  const popoverRect = popover.getBoundingClientRect();
  const dayRect = day.getBoundingClientRect();
  const visibleTop = popoverRect.top + popover.clientTop;
  const visibleBottom = visibleTop + popover.clientHeight;
  if (dayRect.top < visibleTop) popover.scrollTop -= visibleTop - dayRect.top;
  else if (dayRect.bottom > visibleBottom) popover.scrollTop += dayRect.bottom - visibleBottom;
}

export default function RumiDatePicker({ label, value, onChange, displayValue, min, max, disabled = false }: RumiDatePickerProps) {
  const id = useId();
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const popoverRef = useRef<HTMLDivElement>(null);
  const dayRefs = useRef<Record<string, HTMLButtonElement | null>>({});
  const focusReturnFrame = useRef<number | null>(null);
  const [open, setOpen] = useState(false);
  const [activeDate, setActiveDate] = useState(() => parseISODate(value) ? value : todayISO());
  const [position, setPosition] = useState<PopoverPosition | null>(null);
  const today = todayISO();
  const isAllowed = useCallback((date: string) => Boolean(parseISODate(date)) && (!min || date >= min) && (!max || date <= max), [max, min]);
  const initialDate = isAllowed(value) ? value : isAllowed(min || "") ? min! : isAllowed(max || "") ? max! : today;
  const activeMonth = parseISODate(activeDate) ? activeDate : today;
  const activeParts = parseISODate(activeMonth)!;
  const days = monthDays(activeMonth);
  const isPositioned = position !== null;
  const visibleValue = displayValue?.trim() || (parseISODate(value) ? formatDate(value) : "Выберите дату");
  const monthHeadingId = `${id}-month`;

  useEffect(() => {
    if (disabled) setOpen(false);
    if (!open) setActiveDate(initialDate);
  }, [disabled, initialDate, open]);

  const placePopover = useCallback(() => {
    const trigger = triggerRef.current;
    const popover = popoverRef.current;
    if (!trigger || !popover) return;
    const triggerRect = trigger.getBoundingClientRect();
    const margin = 8;
    const viewport = window.visualViewport;
    const viewportLeft = viewport?.offsetLeft ?? 0;
    const viewportTop = viewport?.offsetTop ?? 0;
    const viewportWidth = viewport?.width ?? window.innerWidth;
    const viewportHeight = viewport?.height ?? window.innerHeight;
    popover.style.maxWidth = `${Math.max(0, viewportWidth - margin * 2)}px`;
    popover.style.maxHeight = `${Math.min(460, Math.max(0, viewportHeight - margin * 2))}px`;
    const popoverRect = popover.getBoundingClientRect();
    const width = popoverRect.width;
    const height = popoverRect.height;
    const minLeft = viewportLeft + margin;
    const maxLeft = viewportLeft + viewportWidth - width - margin;
    const left = Math.max(minLeft, Math.min(triggerRect.left, maxLeft));
    let top = triggerRect.bottom + margin;
    const minTop = viewportTop + margin;
    const maxTop = viewportTop + viewportHeight - height - margin;
    if (top + height > viewportTop + viewportHeight - margin && triggerRect.top - height - margin >= minTop) {
      top = triggerRect.top - height - margin;
    }
    top = Math.max(minTop, Math.min(top, maxTop));
    setPosition({ left, top });
  }, []);

  useLayoutEffect(() => {
    if (!open) return;
    setPosition(null);
    const frame = requestAnimationFrame(placePopover);
    window.addEventListener("resize", placePopover);
    window.addEventListener("scroll", placePopover, true);
    window.visualViewport?.addEventListener("resize", placePopover);
    window.visualViewport?.addEventListener("scroll", placePopover);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("resize", placePopover);
      window.removeEventListener("scroll", placePopover, true);
      window.visualViewport?.removeEventListener("resize", placePopover);
      window.visualViewport?.removeEventListener("scroll", placePopover);
    };
  }, [open, placePopover]);

  useEffect(() => {
    if (!open || !isPositioned) return;
    const frame = requestAnimationFrame(() => {
      const day = dayRefs.current[activeDate];
      const popover = popoverRef.current;
      if (!day || !popover) return;
      revealDayInPopover(day, popover);
      day.focus({ preventScroll: true });
    });
    return () => cancelAnimationFrame(frame);
  }, [open, activeDate, isPositioned]);

  useEffect(() => {
    if (!open || !position) return;
    const frame = requestAnimationFrame(() => {
      const day = dayRefs.current[activeDate];
      const popover = popoverRef.current;
      if (day && popover && document.activeElement === day) revealDayInPopover(day, popover);
    });
    return () => cancelAnimationFrame(frame);
  }, [open, activeDate, position]);

  const closeAndReturnFocus = useCallback(() => {
    setOpen(false);
    if (focusReturnFrame.current !== null) cancelAnimationFrame(focusReturnFrame.current);
    focusReturnFrame.current = requestAnimationFrame(() => {
      focusReturnFrame.current = null;
      triggerRef.current?.focus({ preventScroll: true });
    });
  }, []);

  useEffect(() => {
    if (!open) return;
    const closeOnEscape = (event: globalThis.KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      event.stopPropagation();
      event.stopImmediatePropagation();
      closeAndReturnFocus();
    };
    const closeOutside = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const closeOnFocusLeave = (event: FocusEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("keydown", closeOnEscape, true);
    document.addEventListener("pointerdown", closeOutside);
    document.addEventListener("focusin", closeOnFocusLeave);
    return () => {
      document.removeEventListener("keydown", closeOnEscape, true);
      document.removeEventListener("pointerdown", closeOutside);
      document.removeEventListener("focusin", closeOnFocusLeave);
    };
  }, [closeAndReturnFocus, open]);

  const cancelFocusReturn = () => {
    if (focusReturnFrame.current === null) return;
    cancelAnimationFrame(focusReturnFrame.current);
    focusReturnFrame.current = null;
  };

  const chooseDate = (nextDate: string) => {
    if (disabled || !isAllowed(nextDate)) return;
    setActiveDate(nextDate);
    onChange(nextDate);
    closeAndReturnFocus();
  };

  const monthHasAllowedDate = useCallback((date: string) => {
    const parts = parseISODate(date);
    return parts !== null && monthDays(date).some((day) => {
      const current = parseISODate(day);
      return current?.year === parts.year && current.month === parts.month && isAllowed(day);
    });
  }, [isAllowed]);
  const moveMonth = (amount: number) => setActiveDate((current) => {
    const next = shiftMonth(current, amount);
    return monthHasAllowedDate(next) ? next : current;
  });

  const handleDayKeyDown = (event: KeyboardEvent<HTMLButtonElement>, day: string) => {
    let nextDate: string | null = null;
    if (event.key === "ArrowLeft") nextDate = addDays(day, -1);
    else if (event.key === "ArrowRight") nextDate = addDays(day, 1);
    else if (event.key === "ArrowUp") nextDate = addDays(day, -7);
    else if (event.key === "ArrowDown") nextDate = addDays(day, 7);
    else if (event.key === "Home") nextDate = weekdayStart(day);
    else if (event.key === "End") nextDate = addDays(weekdayStart(day), 6);
    else if (event.key === "PageUp") nextDate = shiftMonth(day, event.shiftKey ? -12 : -1);
    else if (event.key === "PageDown") nextDate = shiftMonth(day, event.shiftKey ? 12 : 1);
    if (nextDate && isAllowed(nextDate)) {
      event.preventDefault();
      setActiveDate(nextDate);
    }
  };

  return <div className="rumi-date-picker" ref={rootRef} onKeyDownCapture={(event) => {
    if (!open || event.key !== "Escape") return;
    event.preventDefault();
    event.stopPropagation();
    closeAndReturnFocus();
  }}>
    <button ref={triggerRef} type="button" className="rumi-date-picker-trigger" aria-label={`${label}: ${visibleValue}. Открыть календарь`}
      aria-haspopup="dialog" aria-expanded={open} aria-controls={`${id}-dialog`} disabled={disabled}
      onClick={() => {
        if (disabled) return;
        if (open) { setOpen(false); return; }
        cancelFocusReturn();
        setActiveDate(initialDate);
        setPosition(null);
        setOpen(true);
      }}
      onKeyDown={(event) => {
        if (event.key === "ArrowDown" || event.key === "ArrowUp") {
          if (disabled) return;
          event.preventDefault();
          cancelFocusReturn();
          setActiveDate(initialDate);
          setPosition(null);
          setOpen(true);
        }
      }}>
      <span className="rumi-date-picker-value" aria-live="polite">{visibleValue}</span>
      <svg className="rumi-date-picker-icon" viewBox="0 0 20 20" aria-hidden="true" focusable="false">
        <rect x="3" y="4.5" width="14" height="13" rx="2" />
        <path d="M6.5 2.5v4M13.5 2.5v4M3 8h14" />
      </svg>
    </button>
    {open && <div ref={popoverRef} id={`${id}-dialog`} className={`rumi-date-picker-popover${position ? " is-positioned" : ""}`}
      role="dialog" aria-modal="false" aria-labelledby={monthHeadingId}
      style={position ? { left: position.left, top: position.top } : undefined}>
      <div className="rumi-date-picker-header">
        <button type="button" className="rumi-date-picker-month-button" aria-label="Предыдущий месяц" disabled={disabled || !monthHasAllowedDate(shiftMonth(activeMonth, -1))} onClick={() => moveMonth(-1)}>‹</button>
        <h2 id={monthHeadingId}>{formatMonth(activeMonth)}</h2>
        <button type="button" className="rumi-date-picker-month-button" aria-label="Следующий месяц" disabled={disabled || !monthHasAllowedDate(shiftMonth(activeMonth, 1))} onClick={() => moveMonth(1)}>›</button>
      </div>
      <table className="rumi-date-picker-grid" role="grid" aria-labelledby={monthHeadingId}>
        <thead><tr role="row">{WEEKDAYS.map((day) => <th key={day} scope="col" role="columnheader">{day}</th>)}</tr></thead>
        <tbody>
          {Array.from({ length: 6 }, (_, week) => <tr role="row" key={week}>
            {days.slice(week * 7, week * 7 + 7).map((day) => {
              const parts = parseISODate(day)!;
              const sameMonth = parts.month === activeParts.month && parts.year === activeParts.year;
              const classes = [
                "rumi-date-picker-day",
                sameMonth ? "" : "is-outside-month",
                day === value ? "is-selected" : "",
                day === today ? "is-today" : "",
              ].filter(Boolean).join(" ");
              return <td key={day} role="gridcell" aria-selected={day === value}>
                <button ref={(element) => { dayRefs.current[day] = element; }} type="button" className={classes}
                  aria-label={formatDate(day)} aria-current={day === today ? "date" : undefined}
                  disabled={disabled || !isAllowed(day)} tabIndex={day === activeDate ? 0 : -1} onClick={() => chooseDate(day)}
                  onKeyDown={(event) => handleDayKeyDown(event, day)}>
                  {parts.day}
                </button>
              </td>;
            })}
          </tr>)}
        </tbody>
      </table>
    </div>}
  </div>;
}
