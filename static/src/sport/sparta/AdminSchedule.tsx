import { useEffect, useRef, useState } from "react";
import type { Booking, Coach, Discipline, Gym, Training } from "./App";
import { calendarDate, dateKey, WEEKDAYS } from "./admin-api";
import { sportRequest } from "./admin-api";

type CoachNotification = { id: number; text: string; path: string };

type Closure = { id: number; coach_id: number | null; venue_id: number | null; date: string; reason: string };

type ScheduleProps = {
  slug: string;
  current: string;
  role: string;
  gyms: Gym[];
  coaches: Coach[];
  disciplines: Discipline[];
  bookings: Booking[];
  trainings: Training[];
  exceptions: Record<string, boolean>;
  onTraining: (item: Training) => Promise<void>;
  onException: (key: string, enabled: boolean) => Promise<void>;
  onAttendance: (id: string, status: "came" | "no_show") => Promise<void>;
};

type DatedWindow = { id: number; day: string; start: string; end: string; service: string; gym: string | null };
type DatedSetup = { windows: DatedWindow[]; services: { id: number; name: string }[] };

function IndividualWindows({ slug, current, gyms }: { slug: string; current: string; gyms: Gym[] }) {
  const [setup, setSetup] = useState<DatedSetup>();
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const path = "/manage/individual-windows";
  useEffect(() => {
    const controller = new AbortController();
    sportRequest<DatedSetup>(slug, path, { signal: controller.signal }).then(setSetup).catch((error) => {
      if (!controller.signal.aborted) setMessage(error.message);
    });
    return () => controller.abort();
  }, [slug]);
  async function change(request: () => Promise<unknown>) {
    setBusy(true); setMessage("");
    try {
      await request();
      setSetup(await sportRequest<DatedSetup>(slug, path));
      setEditing(false);
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : "Не удалось обновить окна");
    } finally {
      setBusy(false);
    }
  }
  return <section className="admin-editor">
    <h2>Индивидуальные окна</h2>
    <button type="button" className="admin-secondary" disabled={!setup} onClick={() => setEditing(!editing)}>Добавить окно для индивидуальной тренировки</button>
    {message && <p role="status">{message}</p>}
    {editing && <form onSubmit={(event) => {
      event.preventDefault();
      const fields = new FormData(event.currentTarget);
      void change(() => sportRequest(slug, path, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ day: fields.get("day"), start_time: fields.get("start"), end_time: fields.get("end"),
          name: String(fields.get("name") ?? "").trim(), venue_id: Number(fields.get("gym")) || null }),
      }));
    }}>
      <fieldset disabled={busy} className="admin-editor-grid">
        <label>Дата<input name="day" type="date" min={current} required /></label>
        <label>Начало<input name="start" type="time" required /></label>
        <label>Окончание<input name="end" type="time" required /></label>
        <label>Название или направление тренировки<input name="name" required maxLength={120} placeholder="Индивидуальная тренировка по грэпплингу" /></label>
        <label>Зал<select name="gym"><option value="">Без зала</option>{gyms.map((gym) =>
          <option key={gym.id} value={gym.id}>{gym.name}</option>)}</select></label>
        <button className="btn btn-black">Сохранить окно</button>
      </fieldset>
    </form>}
    {setup?.windows.map((window) => <div className="admin-site-item" key={window.id}>
      <span>{calendarDate(window.day).toLocaleDateString("ru-RU")} · {window.start}–{window.end} · {window.service}{window.gym ? ` · ${window.gym}` : ""}</span>
      <button className="admin-secondary" disabled={busy} onClick={() => {
        const name = windowPrompt(window.service);
        if (name) void change(() => sportRequest(slug, `${path}/${window.id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name }) }));
      }}>Изменить название</button>
      <button className="admin-secondary" disabled={busy} onClick={() => void change(() => sportRequest(slug, `${path}/${window.id}`, { method: "DELETE" }))}>Убрать окно</button>
    </div>)}
  </section>;
}

function windowPrompt(name: string) { return globalThis.prompt("Название или направление тренировки", name)?.trim(); }

function IndividualBookingActions({ slug, booking, current }: { slug: string; booking: Booking; current: string }) {
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [changed, setChanged] = useState(false);
  const [moving, setMoving] = useState(false);
  async function update(path: string, options: RequestInit, success: string) {
    setBusy(true); setMessage("");
    try {
      await sportRequest(slug, `/bookings/${booking.id}/${path}`, options);
      setMessage(success);
      setChanged(true);
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : "Не удалось изменить запись");
    } finally {
      setBusy(false);
    }
  }
  return <>
    {!changed && <>
      <button type="button" disabled={busy} onClick={() => setMoving(!moving)}>Перенести запись</button>
      <button type="button" disabled={busy} onClick={() => {
        if (window.confirm("Отменить запись? Клиент получит уведомление.")) {
          void update("cancel", { method: "POST" }, "Запись отменена");
        }
      }}>Отменить запись</button>
      {moving && <form onSubmit={(event) => {
        event.preventDefault();
        const fields = new FormData(event.currentTarget);
        void update("reschedule", { method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ new_start_time: fields.get("starts") }) }, "Запись перенесена");
      }}>
        <label>Новое время<input name="starts" type="datetime-local" min={`${current}T00:00`} required /></label>
        <button disabled={busy}>Сохранить перенос</button>
      </form>}
    </>}
    {message && <small role="status">{message}</small>}
  </>;
}

const ALL = "all";
const DAYS = [1, 2, 3, 4, 5, 6, 0];
const TRAINING_COLORS = [
  { value: "#dcfa9d", label: "Лаймовый" },
  { value: "#bdeed8", label: "Мятный" },
  { value: "#bde5fb", label: "Голубой" },
  { value: "#d2ddff", label: "Синий" },
  { value: "#e6d9fb", label: "Сиреневый" },
  { value: "#f9d1e3", label: "Розовый" },
  { value: "#ffddc2", label: "Персиковый" },
  { value: "#fff0ad", label: "Жёлтый" },
];
const DEFAULT_TRAINING_COLOR = TRAINING_COLORS[0].value;

function trainingFill(color: Training["color"]) {
  if (TRAINING_COLORS.some(({ value }) => value === color?.toLowerCase())) return color;
  if (/^#[0-9a-f]{6}$/i.test(color ?? "")) return `color-mix(in srgb, ${color} 24%, white)`;
  return color === "red" ? "#f9d1e3" : DEFAULT_TRAINING_COLOR;
}

function moveDate(date: string, days: number) {
  const result = calendarDate(date);
  result.setDate(result.getDate() + days);
  return dateKey(result);
}

export default function AdminSchedule({ slug, current, role, gyms, coaches, disciplines, bookings, trainings, exceptions, onTraining, onException, onAttendance }: ScheduleProps) {
  const target = new URLSearchParams(window.location.search);
  const selectedTraining = target.get("training");
  const selectedBooking = target.get("booking");
  const [date, setDate] = useState(() => {
    const requested = target.get("date");
    return requested && /^\d{4}-\d{2}-\d{2}$/.test(requested) && Number.isFinite(calendarDate(requested).getTime()) ? requested : current;
  });
  const [notifications, setNotifications] = useState<CoachNotification[]>([]);
  useEffect(() => {
    if (role !== "trainer") return;
    const controller = new AbortController();
    const refresh = () => {
      if (document.visibilityState !== "visible") return;
      sportRequest<CoachNotification[]>(slug, "/manage/coach-notifications", { signal: controller.signal })
        .then((rows) => { if (!controller.signal.aborted) setNotifications(rows); })
        .catch(() => {});
    };
    refresh();
    const timer = window.setInterval(refresh, 20000);
    return () => { clearInterval(timer); controller.abort(); };
  }, [role, slug]);
  const [gym, setGym] = useState(ALL);
  const [coach, setCoach] = useState(ALL);
  const [scheduleKind, setScheduleKind] = useState<"all" | "regular" | "individual">("all");
  const [editing, setEditing] = useState<{ item: Training; isNew: boolean } | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [closures, setClosures] = useState<Closure[]>([]);
  const [vacationCoach, setVacationCoach] = useState("");
  const [vacationFrom, setVacationFrom] = useState(current);
  const [vacationTo, setVacationTo] = useState(current);
  const [vacationMessage, setVacationMessage] = useState("");
  const [toNotify, setToNotify] = useState<{ id: number; name: string; date: string; gym: string }[]>([]);
  useEffect(() => {
    sportRequest<Closure[]>(slug, "/closures").then(setClosures).catch(() => {});
  }, [slug]);
  const addVacation = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!vacationCoach || vacationTo < vacationFrom) return;
    if (!window.confirm("Оформить отпуск? Занятия на выбранные даты отменятся, существующие записи будут отменены. Клиентов нужно уведомить.")) return;
    await persist(async () => {
      const result = await sportRequest<{ cancelled_bookings: number; to_notify: { id: number; name: string; date: string; gym: string }[] }>(slug, "/closures", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ coach_id: Number(vacationCoach), date: vacationFrom, date_to: vacationTo, reason: "Отпуск" }),
      });
      setClosures(await sportRequest<Closure[]>(slug, "/closures"));
      setToNotify(result.to_notify ?? []);
      setVacationMessage(`Отпуск сохранён. Отменено записей: ${result.cancelled_bookings}. Сообщите клиентам об отмене.`);
    });
  };
  const selectedDay = (calendarDate(date).getDay() + 6) % 7;
  const monday = moveDate(date, -selectedDay);
  const dates = DAYS.map((_, i) => moveDate(monday, i));
  const shown = trainings.filter((item) => (gym === ALL || item.gym === gym) && (coach === ALL || item.coach === coach));
  const dateLabel = (value: string) => calendarDate(value).toLocaleDateString("ru-RU", { day: "numeric", month: "short" });
  const scheduleLabel = `${dateLabel(dates[0])} — ${dateLabel(dates[6])}`;
  const activeCoaches = Array.from(new Set([...coaches.map((item) => item.name), ...trainings.map((item) => item.coach)])).filter(Boolean);

  const addTraining = () => {
    setError("");
    const id = crypto.randomUUID?.() ?? `training-${Date.now()}-${Math.random().toString(36).slice(2)}`;
    setEditing({ isNew: true, item: { id, days: [], time: "", end: "", active: true,
      gym: "", coach: "", discipline: "", color: DEFAULT_TRAINING_COLOR } });
  };

  const editTraining = (item: Training) => {
    setError("");
    setEditing({ item, isNew: false });
  };

  async function persist(save: () => Promise<void>, afterSave?: () => void) {
    setSaving(true);
    setError("");
    try {
      await save();
      afterSave?.();
    } catch (error) {
      setError(error instanceof Error ? error.message : "Не удалось сохранить расписание");
    } finally {
      setSaving(false);
    }
  }

  const selectedIndividual = !selectedTraining
    ? bookings.find((booking) => booking.id === selectedBooking && !booking.sessionId) : undefined;
  return <section aria-labelledby="admin-schedule-title">
    <div className="adm-top"><h1 id="admin-schedule-title" className="adm-h">{role === "trainer" ? "Моё расписание" : "Расписание"}</h1>
      {role !== "trainer" && <button className="btn btn-black" disabled={saving} onClick={addTraining}>Новая тренировка</button>}
    </div>
    {!editing && error && <p className="sport-admin-alert" role="alert">{error}</p>}
    {role === "trainer" && <IndividualWindows slug={slug} current={current} gyms={gyms} />}
    {selectedIndividual && <section className="admin-editor">
      <h2 className="adm-sub">Индивидуальная тренировка</h2>
      <p>{selectedIndividual.date} · {selectedIndividual.time} · {selectedIndividual.discipline}</p>
      <p>{selectedIndividual.name} · {selectedIndividual.status === "cancelled" ? "Отменено" : selectedIndividual.status === "new" ? "Ожидает подтверждения" : "Записан"}</p>
    </section>}
    {notifications.length > 0 && <details className="admin-editor">
      <summary>Уведомления о записях</summary>
      <ul>{notifications.map((event) => <li key={event.id}><a href={event.path}>{event.text}</a></li>)}</ul>
    </details>}
    {toNotify.length > 0 && <details open><summary>Кого уведомить об отмене</summary><ul>{toNotify.map((item) => <li key={item.id}>{item.name} · {item.date} · {item.gym}</li>)}</ul></details>}
    {role !== "trainer" && <form className="admin-vacation admin-editor-grid" onSubmit={(event) => void addVacation(event)}>
      <h2>Отпуск тренера</h2>
      <label>Тренер<select required value={vacationCoach} onChange={(event) => setVacationCoach(event.target.value)}><option value="">Выберите тренера</option>{coaches.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
      <label>С<input required type="date" min={current} value={vacationFrom} onChange={(event) => setVacationFrom(event.target.value)} /></label>
      <label>По<input required type="date" min={vacationFrom} value={vacationTo} onChange={(event) => setVacationTo(event.target.value)} /></label>
      <button className="btn btn-black" disabled={saving}>Отменить занятия на период</button>
      <p>Занятия тренера в эти даты станут недоступны для записи. Записанных клиентов нужно уведомить.</p>
      {vacationMessage && <p role="status">{vacationMessage}</p>}
    </form>}
    {closures.filter((item) => item.reason === "Отпуск").length > 0 && <details className="admin-vacation-list"><summary>Дни отпуска ({closures.filter((item) => item.reason === "Отпуск").length})</summary><div>{closures.filter((item) => item.reason === "Отпуск").map((item) => <div key={item.id}><span>{item.date} · {coaches.find((coach) => coach.id === item.coach_id)?.name || "Тренер"}</span>{role !== "trainer" && <button type="button" disabled={saving} onClick={() => { if (!window.confirm("Убрать день отпуска и вернуть занятия в расписание?")) return; void persist(async () => { await sportRequest(slug, `/closures/${item.id}`, { method: "DELETE" }); setClosures(await sportRequest<Closure[]>(slug, "/closures")); }); }}>Убрать</button>}</div>)}</div></details>}
    {editing && <TrainingEditor item={editing.item} isNew={editing.isNew} gyms={gyms} coaches={coaches} disciplines={disciplines} readOnlyCoach={role === "trainer"}
      saving={saving} saveError={error} cancel={() => { setEditing(null); setError(""); }} onSave={(item) => void persist(() => onTraining(item), () => {
        setEditing(null);
        if (gym !== ALL && item.gym !== gym) setGym(item.gym);
        if (coach !== ALL && item.coach !== coach) setCoach(item.coach);
      })} />}
    <div className="admin-schedule-toolbar">
      <div className="calendar-controls">
        <button aria-label="Предыдущая неделя" onClick={() => setDate(moveDate(date, -7))}>‹</button>
        <span aria-live="polite">{scheduleLabel}</span>
        <button aria-label="Следующая неделя" onClick={() => setDate(moveDate(date, 7))}>›</button>
        <button className="admin-secondary" onClick={() => setDate(current)}>Сегодня</button>
      </div>
      <div className="filters">
        <div className="seg" aria-label="Вид тренировок">{([ ["all", "Все"], ["regular", "Регулярные"], ["individual", "Индивидуальные"] ] as const).map(([value, label]) => <button key={value} type="button" className={scheduleKind === value ? "on" : ""} aria-pressed={scheduleKind === value} onClick={() => setScheduleKind(value)}>{label}</button>)}</div>
        <select aria-label="Зал" value={gym} onChange={(event) => setGym(event.target.value)}>
          <option value={ALL}>Все залы</option>{gyms.map((item) => <option key={item.id}>{item.address}</option>)}
        </select>
        {role !== "trainer" && <select aria-label="Тренер" value={coach} onChange={(event) => setCoach(event.target.value)}>
          <option value={ALL}>Все тренеры</option>{activeCoaches.map((name) => <option key={name}>{name}</option>)}
        </select>}
      </div>
    </div>
    <div className="admin-schedule-days" aria-label="Дни недели">
      {dates.map((day, index) => <button className="admin-secondary" key={day} aria-pressed={day === date} onClick={() => setDate(day)}>
        {WEEKDAYS[index]} <span>{calendarDate(day).getDate()}</span>
      </button>)}
    </div>
    <div className="admin-schedule-week">
      {dates.map((day, index) => {
        const slots = scheduleKind === "individual" ? [] : shown.filter((item) => item.active && item.days.includes(DAYS[index])).sort((a, b) => a.time.localeCompare(b.time));
        return <section className={`week-day${day === date ? " admin-schedule-selected" : ""}`} key={day} aria-label={`${WEEKDAYS[index]}, ${dateLabel(day)}`}>
          <div className="week-day-head"><b>{WEEKDAYS[index]}</b><strong>{dateLabel(day)}</strong>{day === current && <span>Сегодня</span>}</div>
          {scheduleKind !== "regular" && bookings.filter((booking) => booking.kind === "individual" && booking.date === day && (gym === ALL || booking.gym === gym) && (coach === ALL || booking.coach === coach)).map((booking) =>
            <article className="week-class" key={booking.id}>
              <b>{booking.time} · Индивидуальная</b><strong>{booking.discipline}</strong><span>{booking.name} · {booking.gym}</span>
              <small>{booking.status === "new" ? "Ожидает подтверждения" : booking.status === "cancelled" ? "Отменена" : booking.status === "came" ? "Пришёл" : booking.status === "no_show" ? "Не пришёл" : "Подтверждена"}</small>
              {role === "trainer" && day >= current && (booking.status === "new" || booking.status === "confirmed") &&
                <IndividualBookingActions slug={slug} booking={booking} current={current} />}
            </article>)}
          {slots.length === 0 && (scheduleKind === "regular" || !bookings.some((booking) => booking.kind === "individual" && booking.date === day && (gym === ALL || booking.gym === gym) && (coach === ALL || booking.coach === coach))) && <p className="week-empty">Нет занятий</p>}
          {slots.map((item) => {
            const key = `${day}:${item.id}`;
            const cancelled = exceptions[key] === false || closures.some((closed) => closed.date === day && (closed.coach_id === null || closed.coach_id === item.coachId || coaches.find((coach) => coach.id === closed.coach_id)?.name === item.coach) && closed.venue_id === null);
            const participants = bookings.filter((booking) => booking.sessionId === item.id && booking.date === day);
            const count = participants.filter((booking) => booking.status !== "cancelled").length;
            return <article className={`week-class${cancelled ? " week-class-off" : ""}`} style={{ backgroundColor: trainingFill(item.color) }} key={item.id}>
              <b>{item.time}–{item.end}</b><strong>{item.discipline}</strong><span>{item.coach}</span><span>{item.gym}</span>
              <small>{count ? `Записей: ${count}` : "Без записей"}</small>
              {cancelled && <small>Занятие отменено</small>}
              {participants.length > 0 && <details open={day === date && item.id === selectedTraining ? true : undefined}>
                <summary>Участники</summary>
                {participants.map((booking) => <div key={booking.id}>
                  <strong>{booking.childName || booking.name}{booking.kind === "Пробное" && " · Пробное"}</strong>
                  <small>{booking.status === "cancelled" ? (booking.cancelledBy === "club" ? "Отменено клубом" : booking.cancelledBy === "client" ? "Отменено клиентом" : "Отменено")
                    : booking.status === "came" ? "Пришёл" : booking.status === "no_show" ? "Не пришёл"
                    : booking.status === "new" ? "Ожидает подтверждения · ещё не отмечено" : "Ещё не отмечено"}</small>
                  {!cancelled && day <= current && booking.status !== "cancelled" && <>
                    <button disabled={saving || booking.status === "came"} onClick={() => void persist(() => onAttendance(booking.id, "came"))}>Пришёл</button>
                    <button disabled={saving || booking.status === "no_show"} onClick={() => void persist(() => onAttendance(booking.id, "no_show"))}>Не пришёл</button>
                  </>}
                </div>)}
              </details>}
              <button disabled={saving} onClick={() => editTraining(item)}>Изменить расписание</button>
              {role !== "trainer" && !closures.some((closed) => closed.date === day && (closed.coach_id === null || closed.coach_id === item.coachId || coaches.find((coach) => coach.id === closed.coach_id)?.name === item.coach) && closed.venue_id === null) && day >= current && <button disabled={saving} onClick={() => {
                const affected = count ? ` Записей: ${count}. Сообщите об отмене записанным клиентам.` : "";
                if (!cancelled && !window.confirm(`Вы точно хотите отменить занятие?${affected}`)) return;
                void persist(() => onException(key, cancelled));
              }}>{cancelled ? "Вернуть занятие" : "Отменить занятие"}</button>}
            </article>;
          })}
        </section>;
      })}
    </div>
    {scheduleKind !== "individual" && <><h2 className="adm-sub">Регулярные тренировки</h2>
    {shown.length === 0 && <p className="admin-hint">Тренировок по выбранным фильтрам пока нет.</p>}
    <div className="admin-training-list">{shown.map((item) => <article className="admin-training" style={{ backgroundColor: trainingFill(item.color) }} key={item.id}>
      <div><b>{item.time}–{item.end}</b><strong>{item.discipline}</strong><span>{item.coach}</span><span>{item.gym}</span>
        <small>{WEEKDAYS.filter((_, index) => item.days.includes(DAYS[index])).join(", ")}</small></div>
      <div className="admin-training-actions"><button className="ghost" disabled={saving} onClick={() => editTraining(item)}>Изменить</button>
        <button disabled={saving || editing !== null} onClick={() => void persist(() => onTraining({ ...item, active: !item.active }))}>{item.active ? "Приостановить" : "Включить"}</button></div>
    </article>)}</div></>}
  </section>;
}

function TrainingEditor({ item, isNew, gyms, coaches, disciplines, readOnlyCoach, saving, saveError, cancel, onSave }: {
  item: Training; gyms: Gym[]; coaches: Coach[]; disciplines: Discipline[]; readOnlyCoach: boolean;
  isNew: boolean; saving: boolean; saveError: string; cancel: () => void; onSave: (item: Training) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [draft, setDraft] = useState(item);
  const selectedColor = draft.color?.toLowerCase() || DEFAULT_TRAINING_COLOR;
  const colorOptions = TRAINING_COLORS.some(({ value }) => value === selectedColor)
    ? TRAINING_COLORS
    : [...TRAINING_COLORS, { value: selectedColor, label: "Сохранённый цвет" }];
  const [error, setError] = useState("");
  useEffect(() => {
    const panel = dialog.current;
    panel?.showModal();
    return () => panel?.close();
  }, []);
  const set = <K extends keyof Training,>(field: K, value: Training[K]) => setDraft((previous) => ({ ...previous, [field]: value }));
  const options = (current: string, values: string[]) => Array.from(new Set([current, ...values])).filter(Boolean);
  return <dialog ref={dialog} className="admin-editor-dialog" aria-labelledby="training-editor-title" onCancel={(event) => {
    event.preventDefault();
    if (!saving && window.confirm("Вы точно хотите отменить редактирование? Несохранённые изменения пропадут.")) cancel();
  }}><form className="admin-editor" onSubmit={(event) => {
    event.preventDefault();
    if (saving) return;
    const discipline = draft.discipline.trim();
    if (!discipline) { setError("Укажите группу или направление."); return; }
    if (!draft.days.length) { setError("Выберите хотя бы один день недели."); return; }
    if (draft.time >= draft.end) { setError("Время окончания должно быть позже начала."); return; }
    setError("");
    onSave({ ...draft, discipline });
  }}>
    <h2 id="training-editor-title" className="adm-sub">{isNew ? "Новая тренировка" : "Изменить регулярную тренировку"}</h2>
    {!isNew && <p className="admin-hint">Изменения применятся к регулярному расписанию занятия.</p>}
    {(error || saveError) && <p className="sport-admin-alert" role="alert">{error || saveError}</p>}
    <fieldset disabled={saving}>
      <div className="admin-editor-grid">
        {!readOnlyCoach && <label>Тренер<select required value={draft.coach} onChange={(event) => set("coach", event.target.value)}>
          <option value="">Выберите тренера</option>{options(item.coach, coaches.map((row) => row.name)).map((name) => <option key={name}>{name}</option>)}
        </select></label>}
        <label>Зал<select required value={draft.gym} onChange={(event) => set("gym", event.target.value)}>
          <option value="">Выберите зал</option>{options(item.gym, gyms.map((row) => row.address)).map((address) => <option key={address}>{address}</option>)}
        </select></label>
        <label>Группа или направление<input required maxLength={120} list="training-disciplines" value={draft.discipline}
          onChange={(event) => set("discipline", event.target.value)} /></label>
        <datalist id="training-disciplines">{disciplines.map((row) => <option key={row.key} value={row.key} />)}</datalist>
        <label>Начало<input type="time" value={draft.time} required onChange={(event) => set("time", event.target.value)} /></label>
        <label>Окончание<input type="time" value={draft.end} required onChange={(event) => set("end", event.target.value)} /></label>
        <fieldset className="admin-editor-wide">
          <legend>Цвет тренировки</legend>
          <div className="admin-training-colors">
            {colorOptions.map(({ value, label }) => <label className="admin-training-color" key={value} title={label}>
              <input type="radio" name="training-color" aria-label={label} checked={selectedColor === value}
                onChange={() => set("color", value)} style={{ backgroundColor: trainingFill(value) }} />
            </label>)}
          </div>
        </fieldset>
        <fieldset className="admin-editor-wide"><legend>Дни недели</legend><div className="day-checks">{DAYS.map((day, index) => <label key={day}>
          <input type="checkbox" checked={draft.days.includes(day)} onChange={(event) => set("days", event.target.checked
            ? [...draft.days, day] : draft.days.filter((value) => value !== day))} />{WEEKDAYS[index]}</label>)}</div></fieldset>
        <label className="admin-check"><input type="checkbox" checked={draft.acceptsTrials !== false} onChange={(event) => set("acceptsTrials", event.target.checked)} />Принимать новичков на пробную</label>
        <label className="admin-check"><input type="checkbox" checked={draft.active} onChange={(event) => set("active", event.target.checked)} />Тренировка активна</label>
      </div>
      <div className="admin-form-actions"><button type="submit" className="btn btn-black">{saving ? "Сохраняем…" : "Сохранить"}</button>
        <button type="button" className="admin-secondary" onClick={() => {
          if (window.confirm("Вы точно хотите отменить редактирование? Несохранённые изменения пропадут.")) cancel();
        }}>Отмена</button></div>
    </fieldset>
  </form></dialog>;
}
