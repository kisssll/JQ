import { useState } from "react";
import AdminDialog from "./AdminDialog";

export default function ReportLinks({ slug, path, filters }: { slug: string; path: string; filters: URLSearchParams }) {
  const [open, setOpen] = useState(false);
  const [format, setFormat] = useState("xlsx");
  const params = new URLSearchParams(filters);
  params.set("format", format);
  return <>
    <button className="admin-secondary" type="button" onClick={() => setOpen(true)}>Сформировать отчёт</button>
    {open && <AdminDialog title="Сформировать отчёт" onClose={() => setOpen(false)}>
      <label>Формат файла <select value={format} onChange={(event) => setFormat(event.target.value)}>
        <option value="xlsx">Excel</option><option value="pdf">PDF</option>
      </select></label>
      <div className="admin-form-actions"><a className="admin-secondary" download
        href={`/api/v1/sport/organizations/${encodeURIComponent(slug)}${path}?${params}`}>Скачать</a></div>
    </AdminDialog>}
  </>;
}
