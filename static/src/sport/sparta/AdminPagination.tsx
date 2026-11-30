export default function AdminPagination({ page, total, onChange }: {
  page: number; total: number; onChange: (page: number) => void;
}) {
  const pages = Math.ceil(total / 30);
  if (pages <= 1) return null;
  return <nav className="admin-pagination" aria-label="Страницы результатов">
    <button type="button" className="admin-secondary" disabled={page <= 1} onClick={() => onChange(page - 1)}>Назад</button>
    <span>Страница {page} из {pages}</span>
    <button type="button" className="admin-secondary" disabled={page >= pages} onClick={() => onChange(page + 1)}>Далее</button>
  </nav>;
}
