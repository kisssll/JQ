export default function ReportLinks({ slug, path, filters }: { slug: string; path: string; filters: URLSearchParams }) {
  const url = `/api/v1/sport/organizations/${encodeURIComponent(slug)}${path}?`;
  return <details className="admin-disclosure">
    <summary>Сформировать отчёт</summary>
    <div className="admin-form-actions">
      <a className="admin-secondary" href={url + new URLSearchParams({ ...Object.fromEntries(filters), format: "xlsx" })}>Скачать XLSX</a>
      <a className="admin-secondary" href={url + new URLSearchParams({ ...Object.fromEntries(filters), format: "print" })} target="_blank" rel="noopener noreferrer">Печать / Сохранить PDF</a>
    </div>
  </details>;
}
