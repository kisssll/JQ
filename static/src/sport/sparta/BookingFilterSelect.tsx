import { useEffect, useId, useRef, useState } from "react";

type Option = { value: string; label: string };

export default function BookingFilterSelect({ label, value, options, onChange }: {
  label: string;
  value: string;
  options: Option[];
  onChange: (value: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(() => Math.max(0, options.findIndex(option => option.value === value)));
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const optionRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const id = useId();
  const selectedIndex = Math.max(0, options.findIndex(option => option.value === value));

  useEffect(() => {
    if (!open) return;
    const closeOutside = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", closeOutside);
    optionRefs.current[active]?.focus();
    return () => document.removeEventListener("pointerdown", closeOutside);
  }, [open, active]);

  const openAt = (index: number) => {
    setActive(index);
    setOpen(true);
  };
  const select = (index: number) => {
    const option = options[index];
    if (!option) return;
    onChange(option.value);
    setActive(index);
    setOpen(false);
    requestAnimationFrame(() => trigger.current?.focus());
  };

  return <div className="admin-booking-select" ref={root}>
    <span className="admin-booking-select-label" id={`${id}-label`}>{label}</span>
    <button ref={trigger} type="button" className="admin-booking-select-trigger" aria-labelledby={`${id}-label ${id}-value`}
      aria-haspopup="listbox" aria-expanded={open} aria-controls={`${id}-listbox`}
      onClick={() => open ? setOpen(false) : openAt(selectedIndex)}
      onKeyDown={event => {
        if (event.key === "ArrowDown") { event.preventDefault(); openAt(selectedIndex); }
        if (event.key === "ArrowUp") { event.preventDefault(); openAt(Math.max(0, options.length - 1)); }
        if ((event.key === "Enter" || event.key === " ") && !open) { event.preventDefault(); openAt(selectedIndex); }
        if (event.key === "Escape" && open) { event.preventDefault(); setOpen(false); }
      }}>
      <span id={`${id}-value`}>{options[selectedIndex]?.label ?? "Выберите"}</span><span className="admin-booking-select-chevron" aria-hidden="true">⌄</span>
    </button>
    {open && <div id={`${id}-listbox`} className="admin-booking-select-menu" role="listbox" aria-labelledby={`${id}-label`}
      onKeyDown={event => {
        if (event.key === "ArrowDown" || event.key === "ArrowUp") {
          event.preventDefault();
          const next = (active + (event.key === "ArrowDown" ? 1 : -1) + options.length) % options.length;
          setActive(next);
        } else if (event.key === "Enter" || event.key === " ") {
          event.preventDefault(); select(active);
        } else if (event.key === "Escape") {
          event.preventDefault(); setOpen(false); trigger.current?.focus();
        } else if (event.key === "Tab") setOpen(false);
      }}>
      {options.map((option, index) => <button key={option.value} ref={element => { optionRefs.current[index] = element; }}
        id={`${id}-option-${index}`} type="button" role="option" aria-selected={value === option.value}
        tabIndex={active === index ? 0 : -1} className="admin-booking-select-option"
        onFocus={() => setActive(index)} onClick={() => select(index)}>
        <span>{option.label}</span>{value === option.value && <span aria-hidden="true">✓</span>}
      </button>)}
    </div>}
  </div>;
}
