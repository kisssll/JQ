import { useState } from "react";

export function useStoredList(key?: string) {
  const [values, setValues] = useState<string[]>(() => {
    try {
      const data = key && JSON.parse(localStorage.getItem(key) || "[]");
      return Array.isArray(data) ? data.filter(v => typeof v === "string") : [];
    } catch { return []; }
  });
  const save = (next: string[]) => {
    setValues(next);
    try { if (key) localStorage.setItem(key, JSON.stringify(next)); } catch { /* Optional storage. */ }
  };
  return [values, save] as const;
}

export function ColumnOptions({ options, hidden, save, workspace = false }: {
  options: Record<string, string>; hidden: string[]; save: (values: string[]) => void; workspace?: boolean;
}) {
  const controls = <>{Object.entries(options).map(([key, label]) => <label key={key}><input type="checkbox" checked={!hidden.includes(key)}
    onChange={event => save(event.target.checked ? hidden.filter(k => k !== key) : [...hidden, key])}/>{label}</label>)}
    <button className="admin-secondary" type="button" onClick={() => save([])}>Сбросить колонки</button></>;
  return <details className={`admin-disclosure admin-column-options${workspace ? " is-workspace" : ""}`}><summary>Колонки таблицы</summary>
    {workspace ? <div className="admin-column-options-panel">{controls}</div> : controls}
  </details>;
}
