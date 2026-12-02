import { useEffect, useState } from "react";
import type { Coach } from "./App";
import { sportRequest } from "./admin-api";

type Closure = { id: number; coach_id: number | null; date: string; reason: string };
type VacationResult = { cancelled_bookings: number; to_notify: { id: number; name: string; date: string; gym: string }[] };

export default function AdminVacation({ slug, current, coaches, onChanged }: {
  slug: string; current: string; coaches: Coach[]; onChanged: (cancelledIds?: number[]) => void;
}) {
  const [open, setOpen] = useState(false);
  const [closures, setClosures] = useState<Closure[]>([]);
  const [revision, setRevision] = useState(0);
  const [saving, setSaving] = useState(false);
  const [result, setResult] = useState<VacationResult>();
  const [error, setError] = useState("");
  const [listError, setListError] = useState("");
  const [from, setFrom] = useState(current);
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setListError("");
    sportRequest<Closure[]>(slug, "/closures", { signal: controller.signal }).then((items) => {
      if (!controller.signal.aborted) setClosures(items.filter((item) => item.reason === "Отпуск"));
    }).catch((reason) => {
      if (!controller.signal.aborted) setListError(reason.message);
    });
    return () => controller.abort();
  }, [open, slug, revision]);

  async function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    if (!window.confirm("Оформить отпуск и отменить записи тренера на эти даты?")) return;
    setSaving(true); setError(""); setResult(undefined);
    try {
      const saved = await sportRequest<VacationResult>(slug, "/closures", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ coach_id: Number(fields.get("coach")), date: from, date_to: fields.get("to"), reason: "Отпуск" }),
      });
      setResult(saved);
      setRevision((value) => value + 1);
      onChanged(saved.to_notify.map((booking) => booking.id));
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Не удалось оформить отпуск."); }
    finally { setSaving(false); }
  }

  async function remove(id: number) {
    if (!window.confirm("Снять ограничение записи на этот день? Ранее отменённые записи останутся в истории.")) return;
    setSaving(true); setError("");
    try {
      await sportRequest(slug, `/closures/${id}`, { method: "DELETE" });
      setRevision((value) => value + 1);
      onChanged();
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Не удалось убрать день отпуска."); }
    finally { setSaving(false); }
  }

  const coachLabel = (coach: Coach) => coaches.filter((item) => item.name === coach.name).length > 1 ? `${coach.name} · № ${coach.id}` : coach.name;
  return <details className="admin-editor admin-vacation-list" onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary>Отпуск тренера</summary>
    <form className="admin-vacation admin-editor-grid" onSubmit={save}>
      <label>Тренер<select name="coach" required><option value="">Выберите тренера</option>
        {coaches.map((item) => <option key={item.id} value={item.id}>{coachLabel(item)}</option>)}
      </select></label>
      <label>С<input required type="date" min={current} value={from} onChange={(event) => setFrom(event.target.value)} /></label>
      <label>По<input name="to" required type="date" min={from || current} defaultValue={current} /></label>
      <button className="btn btn-black" disabled={saving}>Оформить отпуск</button>
    </form>
    {error && <p role="alert">{error}</p>}
    {result && <p role="status">Отпуск сохранён. Отменено записей: {result.cancelled_bookings}.</p>}
    {!!result?.to_notify.length && <details open><summary>Кого уведомить об отмене</summary>
      <ul>{result.to_notify.map((booking) => <li key={booking.id}>{booking.name} · {booking.date} · {booking.gym}</li>)}</ul>
    </details>}
    {listError && <p role="alert">{listError}</p>}
    {!!closures.length && <details><summary>Дни отпуска ({closures.length})</summary><ul>
      {closures.map((item) => {
        const coach = coaches.find((candidate) => candidate.id === item.coach_id);
        return <li key={item.id}>{item.date} · {coach ? coachLabel(coach) : "Тренер"}{" "}<button className="admin-secondary" type="button" disabled={saving} onClick={() => void remove(item.id)}>Убрать день</button></li>;
      })}
    </ul></details>}
  </details>;
}
