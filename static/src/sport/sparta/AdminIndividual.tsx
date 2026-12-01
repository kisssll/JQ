import { useEffect, useState } from "react";
import type { Coach } from "./App";
import { sportRequest, WEEKDAYS } from "./admin-api";

type Window = { day_of_week: number; start_time: string; end_time: string; slot_duration_minutes: number; break_minutes: number };
type Service = { id: number; name: string; price: number; duration_minutes: number };
type Setup = { schedules: Window[]; services: Service[] };

export default function AdminIndividual({ slug, coaches, canCreate, trainer }: { slug: string; coaches: Coach[]; canCreate: boolean; trainer: boolean }) {
  const [coach, setCoach] = useState(coaches[0]?.id ?? 0);
  return <section className="admin-individual">
    <h1 className="adm-h">Индивидуальные тренировки</h1>
    {!coach ? <p className="admin-hint">Добавьте тренера клуба.</p> : <>
      {!trainer && <label className="admin-field">Тренер<select value={coach} onChange={(event) => setCoach(Number(event.target.value))}>
        {coaches.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select></label>}
      <CoachSetup key={coach} slug={slug} coach={coach} canCreate={canCreate} />
    </>}
  </section>;
}

function CoachSetup({ slug, coach, canCreate }: { slug: string; coach: number; canCreate: boolean }) {
  const path = `/coaches/${coach}/schedule`;
  const [data, setData] = useState<Setup>();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    sportRequest<Setup>(slug, path, { signal: controller.signal })
      .then((result) => { if (!controller.signal.aborted) setData(result); })
      .catch((error) => { if (!controller.signal.aborted) setMessage(error.message); });
    return () => controller.abort();
  }, [slug, path]);
  const send = async (endpoint: string, value: object) => {
    await sportRequest(slug, endpoint, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(value),
    });
  };
  const change = <K extends keyof Window>(index: number, field: K, value: Window[K]) =>
    setData((previous) => previous && { ...previous, schedules: previous.schedules.map((item, position) =>
      position === index ? { ...item, [field]: value } : item) });

  return <>
    {message && <p role="status">{message}</p>}
    {!data && !message && <p className="admin-hint" role="status">Загружаем расписание тренера…</p>}
    {data && <>
      <form className="admin-editor" onSubmit={async (event) => {
        event.preventDefault();
        setBusy(true);
        setMessage("");
        try {
          await send(path, { schedules: data.schedules });
          setMessage("Окна тренера сохранены.");
        } catch (error) {
          setMessage(error instanceof Error ? error.message : "Не удалось сохранить окна.");
        } finally {
          setBusy(false);
        }
      }}>
        <h2 className="adm-sub">Окна для записи</h2>
        <fieldset disabled={busy}>
          {data.schedules.map((item, index) => <div key={index} className="admin-editor-grid admin-individual-window">
            <label>День<select value={item.day_of_week} onChange={(event) => change(index, "day_of_week", Number(event.target.value))}>
              {WEEKDAYS.map((day, value) => <option key={day} value={value}>{day}</option>)}
            </select></label>
            <label>С <input type="time" required value={item.start_time} onChange={(event) => change(index, "start_time", event.target.value)} /></label>
            <label>По <input type="time" required value={item.end_time} onChange={(event) => change(index, "end_time", event.target.value)} /></label>
            <label>Шаг записи, мин<input type="number" min={15} max={240} required value={item.slot_duration_minutes} onChange={(event) => change(index, "slot_duration_minutes", Number(event.target.value))} /></label>
            <label>Перерыв, мин<input type="number" min={0} max={120} required value={item.break_minutes} onChange={(event) => change(index, "break_minutes", Number(event.target.value))} /></label>
            <button type="button" className="admin-secondary" onClick={() => setData({ ...data, schedules: data.schedules.filter((_, position) => position !== index) })}>Убрать окно</button>
          </div>)}
          {!data.schedules.length && <p>Время для индивидуальной записи пока закрыто.</p>}
          <div className="admin-form-actions">
            <button type="button" className="admin-secondary" disabled={data.schedules.length >= 84} onClick={() => setData({ ...data, schedules: [...data.schedules, {
              day_of_week: 0, start_time: "09:00", end_time: "12:00", slot_duration_minutes: 60, break_minutes: 0,
            }] })}>Добавить окно</button>
            <button className="btn btn-black">Сохранить окна</button>
          </div>
        </fieldset>
      </form>
      <section className="admin-editor">
        <h2 className="adm-sub">Индивидуальные услуги</h2>
        {!data.services.length && <p>Услуг для тренера пока нет.</p>}
        {data.services.map((item) => <p key={item.id}>{item.name} · {item.duration_minutes} мин · {item.price.toLocaleString("ru-RU")} ₽</p>)}
        {canCreate && <form onSubmit={async (event) => {
          event.preventDefault();
          const form = event.currentTarget;
          const fields = new FormData(form);
          setBusy(true);
          setMessage("");
          try {
            await send("/manage/services", {
              coach_id: coach, name: fields.get("name"), price: Number(fields.get("price")),
              duration_minutes: Number(fields.get("duration")),
            });
            setData(await sportRequest<Setup>(slug, path));
            form.reset();
            setMessage("Услуга добавлена.");
          } catch (error) {
            setMessage(error instanceof Error ? error.message : "Не удалось добавить услугу.");
          } finally {
            setBusy(false);
          }
        }}>
          <fieldset disabled={busy}><div className="admin-editor-grid">
            <label>Название<input name="name" required maxLength={160} /></label>
            <label>Цена, ₽<input name="price" type="number" min={0} max={2147483647} required /></label>
            <label>Длительность, мин<input name="duration" type="number" min={15} max={240} defaultValue={60} required /></label>
          </div><div className="admin-form-actions"><button className="btn btn-black">Добавить услугу</button></div></fieldset>
        </form>}
      </section>
    </>}
  </>;
}
