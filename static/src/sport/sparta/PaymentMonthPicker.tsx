import { useEffect, useRef, useState } from "react";

const MONTHS = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"];

function parseMonth(value: string) {
  const match = /^(\d{4})-(0[1-9]|1[0-2])$/.exec(value);
  if (!match) return { year: new Date().getFullYear(), month: new Date().getMonth() };
  return { year: Number(match[1]), month: Number(match[2]) - 1 };
}

export default function PaymentMonthPicker({ label, value, onChange, disabled = false }: {
  label: string;
  value: string;
  onChange: (month: string) => void;
  disabled?: boolean;
}) {
  const selected = parseMonth(value);
  const [open, setOpen] = useState(false);
  const [year, setYear] = useState(selected.year);
  const [activeMonth, setActiveMonth] = useState(selected.month);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const monthRefs = useRef<Array<HTMLButtonElement | null>>([]);

  useEffect(() => {
    if (disabled) { setOpen(false); return; }
    if (!open) return;
    monthRefs.current[activeMonth]?.focus();
    const outside = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [open, activeMonth, year, disabled]);

  const show = () => {
    if (disabled) return;
    setYear(selected.year);
    setActiveMonth(selected.month);
    setOpen(true);
  };
  const shiftYear = (delta: number) => setYear(current => Math.min(9999, Math.max(1, current + delta)));
  const choose = (month: number) => {
    onChange(`${year}-${String(month + 1).padStart(2, "0")}`);
    setOpen(false);
    requestAnimationFrame(() => trigger.current?.focus());
  };

  return <div className="payment-month-picker" ref={root}>
    <span className="payment-month-picker-label">{label}</span>
    <div className="payment-month-picker-controls">
      <button type="button" className="admin-secondary" aria-label="Предыдущий месяц" disabled={disabled} onClick={() => {
        const date = new Date(selected.year, selected.month - 1, 1);
        onChange(`${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}`);
      }}>‹</button>
      <button ref={trigger} type="button" className="payment-month-picker-trigger" aria-haspopup="dialog" aria-expanded={open} disabled={disabled}
        onClick={() => open ? setOpen(false) : show()} onKeyDown={event => {
          if (event.key === "ArrowDown" || event.key === "Enter" || event.key === " ") { event.preventDefault(); if (!open) show(); }
          if (event.key === "Escape" && open) { event.preventDefault(); setOpen(false); }
        }}>
        <span>{MONTHS[selected.month]} {selected.year}</span><span aria-hidden="true">⌄</span>
      </button>
      <button type="button" className="admin-secondary" aria-label="Следующий месяц" disabled={disabled} onClick={() => {
        const date = new Date(selected.year, selected.month + 1, 1);
        onChange(`${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}`);
      }}>›</button>
    </div>
    {open && <div className="payment-month-picker-popover" role="dialog" aria-label={`${label}: выбор месяца`} onKeyDown={event => {
      if (event.key === "Escape") {
        event.preventDefault();
        setOpen(false);
        trigger.current?.focus();
      }
    }}>
      <div className="payment-month-picker-year">
        <button type="button" className="admin-secondary" aria-label="Предыдущий год" disabled={disabled} onClick={() => shiftYear(-1)}>‹</button>
        <strong aria-live="polite">{year}</strong>
        <button type="button" className="admin-secondary" aria-label="Следующий год" disabled={disabled} onClick={() => shiftYear(1)}>›</button>
      </div>
      <div className="payment-month-picker-grid" role="group" aria-label={`Месяцы ${year}`} onKeyDown={event => {
        const moves: Record<string, number> = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: 3, ArrowUp: -3 };
        if (event.key in moves) {
          event.preventDefault();
          const next = (activeMonth + moves[event.key] + 12) % 12;
          setActiveMonth(next);
          monthRefs.current[next]?.focus();
        } else if (event.key === "Home" || event.key === "End") {
          event.preventDefault();
          const next = event.key === "Home" ? 0 : 11;
          setActiveMonth(next);
          monthRefs.current[next]?.focus();
        } else if (event.key === "Escape") {
          event.preventDefault(); setOpen(false); trigger.current?.focus();
        }
      }}>
        {MONTHS.map((month, index) => <button key={month} ref={element => { monthRefs.current[index] = element; }}
          type="button" disabled={disabled} aria-pressed={selected.year === year && selected.month === index} tabIndex={activeMonth === index ? 0 : -1}
          className={selected.year === year && selected.month === index ? "is-selected" : ""}
          onFocus={() => setActiveMonth(index)} onClick={() => choose(index)}>{month}</button>)}
      </div>
    </div>}
  </div>;
}
