import { useEffect, useRef, useState } from "react";
import type { Booking, Coach, Discipline, Gym, Training } from "./App";
import { calendarDate, dateKey, WEEKDAYS } from "./admin-api";
import { sportRequest } from "./admin-api";
import AdminDialog from "./AdminDialog";
import { CoachRoster } from "./AdminClients";
import BookingFilterSelect from "./BookingFilterSelect";
import RumiDatePicker from "./RumiDatePicker";

type CoachNotification = { id: number; text: string; path: string };

export type Closure = { id: number; coach_id: number | null; venue_id: number | null; date: string; reason: string };

export function isTrainingClosed(training: Training, day: string, coaches: Coach[], closures: Closure[]) {
  const coachIds = training.coachId == null ? coaches.filter((person) => person.name === training.coach).map((person) => person.id) : [training.coachId];
  return closures.some((closed) => closed.date === day
    && (closed.coach_id === null || (coachIds.length === 1 && closed.coach_id === coachIds[0]))
    && (closed.venue_id === null || closed.venue_id === training.venueId));
}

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
  trackAttendance: boolean;
  workspace?: boolean;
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
const AUTO_TRAINING_COLOR = "red";

function automaticTrainingColors(trainings: Training[]) {
  const automatic = trainings.filter((item) => !item.color || item.color.toLowerCase() === AUTO_TRAINING_COLOR)
    .slice().sort((left, right) => left.id.localeCompare(right.id));
  return new Map(automatic.map((item, index) => [item.id, TRAINING_COLORS[index % TRAINING_COLORS.length].value]));
}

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

const validScheduleDate = (value: string | null | undefined): value is string => !!value
  && /^\d{4}-\d{2}-\d{2}$/.test(value) && Number.isFinite(calendarDate(value).getTime()) && dateKey(calendarDate(value)) === value;

function ScheduleSelectField({ label, value, options, onChange, name, required = false }: {
  label: string; value: string; options: { value: string; label: string }[]; onChange: (value: string) => void; name?: string; required?: boolean;
}) {
  return <div className="sport-schedule-field-select" onInvalid={(event) => {
    event.preventDefault();
    (event.currentTarget.querySelector(".admin-booking-select-trigger") as HTMLButtonElement | null)?.focus();
  }}>
    {name && <select className="sport-schedule-form-value" aria-label={label} tabIndex={-1} aria-hidden="true" name={name} value={value}
      required={required} onChange={(event) => onChange(event.target.value)}>
      {options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
    </select>}
    <BookingFilterSelect label={label} value={value} options={options} onChange={onChange} />
  </div>;
}

function ScheduleReport({ slug, filters }: { slug: string; filters: URLSearchParams }) {
  const [open, setOpen] = useState(false);
  const [format, setFormat] = useState("xlsx");
  const options = [{ value: "xlsx", label: "Excel" }, { value: "pdf", label: "PDF" }];
  const params = new URLSearchParams(filters);
  params.set("format", format);
  return <>
    <button className="admin-secondary" type="button" onClick={() => setOpen(true)}>Сформировать отчёт</button>
    {open && <AdminDialog title="Сформировать отчёт" onClose={() => setOpen(false)}>
      <ScheduleSelectField label="Формат файла" value={format} onChange={setFormat} options={options} />
      <div className="admin-form-actions"><a className="admin-secondary" download
        href={`/api/v1/sport/organizations/${encodeURIComponent(slug)}/manage/schedule/export?${params}`}>Скачать</a></div>
    </AdminDialog>}
  </>;
}

export default function AdminSchedule({ slug, current, role, gyms, coaches, disciplines, bookings, trainings, exceptions, onTraining, onException, onAttendance, trackAttendance, workspace = false }: ScheduleProps) {
  const target = new URLSearchParams(window.location.search);
  const selectedTraining = target.get("training");
  const selectedBooking = target.get("booking");
  const savedSchedule = (() => {
    if (!workspace) return undefined;
    try { return JSON.parse(sessionStorage.getItem(`sport:schedule:${slug}:${role}:state`) ?? "null") as { date?: string; gym?: string; coach?: string; kind?: "all" | "regular" | "individual"; scroll?: number } | null; }
    catch { return undefined; }
  })();
  const [date, setDate] = useState(() => {
    const requested = target.get("date");
    if (validScheduleDate(requested)) return requested;
    return validScheduleDate(savedSchedule?.date) ? savedSchedule.date : current;
  });
  const [details, setDetails] = useState<{ date: string; trainingId?: string; bookingId?: string } | null>(() =>
    selectedTraining ? { date, trainingId: selectedTraining } : selectedBooking ? { date, bookingId: selectedBooking } : null);
  const [view, setView] = useState<"day" | "week" | "regular">(() => {
    let saved: string | null = null;
    try { if (workspace) saved = sessionStorage.getItem(`sport:schedule:${slug}:${role}:view`); } catch { /* Хранилище браузера необязательно. */ }
    const requested = workspace ? target.get("view") : null;
    if (requested === "day" || requested === "week" || requested === "regular") return requested;
    if (workspace && (saved === "day" || saved === "week" || saved === "regular")) return saved;
    return workspace && matchMedia("(max-width: 1050px)").matches ? "day" : "week";
  });
  const [mobile, setMobile] = useState(() => matchMedia("(max-width: 1050px)").matches);
  const trigger = useRef<HTMLElement | null>(null);
  const triggerId = useRef("");
  const titleRef = useRef<HTMLHeadingElement>(null);
  const returnScroll = useRef(savedSchedule?.scroll ?? 0);
  const hadDetails = useRef(Boolean(selectedTraining || selectedBooking));
  const fromCalendar = useRef(false);
  useEffect(() => {
    const media = matchMedia("(max-width: 1050px)");
    const update = () => setMobile(media.matches);
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  useEffect(() => {
    if (!workspace || details || !Number.isFinite(savedSchedule?.scroll)) return;
    requestAnimationFrame(() => window.scrollTo(0, savedSchedule.scroll ?? 0));
  }, []);
  useEffect(() => {
    if (!workspace) return;
    try { sessionStorage.setItem(`sport:schedule:${slug}:${role}:view`, view); } catch { /* Хранилище браузера необязательно. */ }
  }, [workspace, slug, role, view]);
  useEffect(() => {
    if (!workspace) return;
    const sync = () => {
      const params = new URLSearchParams(location.search);
      const requestedDate = params.get("date");
      const nextDate = validScheduleDate(requestedDate) ? requestedDate : current;
      setDate(nextDate);
      const requestedView = params.get("view");
      if (requestedView === "day" || requestedView === "week" || requestedView === "regular") setView(requestedView);
      const training = params.get("training");
      const booking = params.get("booking");
      setDetails(training ? { date: nextDate, trainingId: training } : booking ? { date: nextDate, bookingId: booking } : null);
      fromCalendar.current = history.state?.sportScheduleFromCalendar === true;
    };
    addEventListener("popstate", sync);
    return () => removeEventListener("popstate", sync);
  }, [workspace, current]);
  useEffect(() => {
    if (!workspace) return;
    if (details) {
      requestAnimationFrame(() => titleRef.current?.focus({ preventScroll: true }));
    } else if (hadDetails.current) {
      requestAnimationFrame(() => {
        const opener = trigger.current?.isConnected ? trigger.current
          : document.getElementById(triggerId.current) ?? document.querySelector<HTMLElement>(".rumi-date-picker-trigger, .sport-schedule-mode button[aria-pressed='true']");
        if (opener instanceof HTMLElement) opener.focus({ preventScroll: true });
        window.scrollTo(0, returnScroll.current);
      });
    }
    hadDetails.current = Boolean(details);
  }, [workspace, details, mobile]);
  useEffect(() => {
    if (!workspace || !details || !mobile) return;
    const root = document.querySelector(".adm-workspace");
    const schedule = root?.querySelector<HTMLElement>(".sport-schedule-workspace");
    const background = [
      document.querySelector<HTMLElement>(".sport-workspace-header"),
      root?.querySelector<HTMLElement>(".adm-side"),
      root?.querySelector<HTMLElement>(".adm-main > .admin-context"),
      ...(schedule ? Array.from(schedule.children).filter((node) => !node.matches(".sport-schedule-inspector")) as HTMLElement[] : []),
    ].filter((node): node is HTMLElement => node instanceof HTMLElement);
    const prior = background.map((node) => [node, node.inert] as const);
    background.forEach((node) => { node.inert = true; });
    return () => prior.forEach(([node, wasInert]) => { node.inert = wasInert; });
  }, [workspace, details, mobile]);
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
  const [gym, setGym] = useState(() => savedSchedule?.gym ?? ALL);
  const [coach, setCoach] = useState(() => savedSchedule?.coach ?? ALL);
  const [regularGym, setRegularGym] = useState(ALL);
  const [regularCoach, setRegularCoach] = useState(ALL);
  const [scheduleKind, setScheduleKind] = useState<"all" | "regular" | "individual">(() => savedSchedule?.kind ?? "all");
  const [showRoster, setShowRoster] = useState(false);
  const [editing, setEditing] = useState<{ item: Training; isNew: boolean } | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [closures, setClosures] = useState<Closure[]>([]);
  useEffect(() => {
    const controller = new AbortController();
    sportRequest<Closure[]>(slug, "/closures", { signal: controller.signal }).then(setClosures).catch(() => {});
    return () => controller.abort();
  }, [slug]);
  useEffect(() => {
    if (!workspace) return;
    try { sessionStorage.setItem(`sport:schedule:${slug}:${role}:state`, JSON.stringify({ date, gym, coach, kind: scheduleKind, scroll: window.scrollY })); } catch { /* Хранилище браузера необязательно. */ }
  }, [workspace, slug, role, date, gym, coach, scheduleKind]);
  useEffect(() => {
    if (!workspace) return;
    const savePosition = () => {
      try { sessionStorage.setItem(`sport:schedule:${slug}:${role}:state`, JSON.stringify({ date, gym, coach, kind: scheduleKind, scroll: window.scrollY })); } catch { /* Хранилище браузера необязательно. */ }
    };
    addEventListener("scroll", savePosition, { passive: true });
    return () => removeEventListener("scroll", savePosition);
  }, [workspace, slug, role, date, gym, coach, scheduleKind]);
  const selectedDay = (calendarDate(date).getDay() + 6) % 7;
  const monday = moveDate(date, -selectedDay);
  const dates = DAYS.map((_, i) => moveDate(monday, i));
  const shown = trainings.filter((item) => (gym === ALL || item.gym === gym) && (coach === ALL || item.coach === coach));
  const shownRegular = trainings.filter((item) => (regularGym === ALL || item.gym === regularGym) && (regularCoach === ALL || item.coach === regularCoach));
  const autoColors = automaticTrainingColors(trainings);
  const fillFor = (item: Training) => trainingFill(item.color === AUTO_TRAINING_COLOR || !item.color ? autoColors.get(item.id) : item.color);
  const dateLabel = (value: string) => calendarDate(value).toLocaleDateString("ru-RU", { day: "numeric", month: "short" });
  const scheduleLabel = `${dateLabel(dates[0])} — ${dateLabel(dates[6])}`;
  const activeCoaches = Array.from(new Set([...coaches.map((item) => item.name), ...trainings.map((item) => item.coach)])).filter(Boolean);

  const addTraining = () => {
    setError("");
    const id = crypto.randomUUID?.() ?? `training-${Date.now()}-${Math.random().toString(36).slice(2)}`;
    setEditing({ isNew: true, item: { id, days: [], time: "", end: "", active: true,
      gym: "", coach: "", discipline: "", color: AUTO_TRAINING_COLOR } });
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

  const closedByClub = (training: Training, day: string) => isTrainingClosed(training, day, coaches, closures);
  const detailTraining = details?.trainingId ? trainings.find((item) => item.id === details.trainingId) : undefined;
  const detailBooking = details?.bookingId ? bookings.find((item) => item.id === details.bookingId) : undefined;
  const detailBookings = detailTraining ? bookings.filter((item) => item.sessionId === detailTraining.id && item.date === details?.date)
    : detailBooking ? [detailBooking] : [];
  const detailCancelled = detailTraining && details && (exceptions[`${details.date}:${detailTraining.id}`] === false || closedByClub(detailTraining, details.date));
  const statusLabel = (booking: Booking) => booking.status === "cancelled" ? (booking.cancelledBy === "club" ? "Отменено клубом" : booking.cancelledBy === "client" ? "Отменено клиентом" : "Отменено")
    : booking.status === "came" ? "Пришёл" : booking.status === "no_show" ? "Не пришёл"
    : booking.status === "new" ? "Ожидает подтверждения" : trackAttendance ? "Ещё не отмечено" : "Подтверждена";
  const paramsFor = (nextDate = date, nextView = view) => new URLSearchParams({ section: "schedule", date: nextDate, view: nextView });
  const updateWorkspaceRoute = (nextDate = date, nextView = view, detail?: { trainingId?: string; bookingId?: string }, push = false) => {
    if (!workspace) return;
    const params = paramsFor(nextDate, nextView);
    if (detail?.trainingId) params.set("training", detail.trainingId);
    if (detail?.bookingId) params.set("booking", detail.bookingId);
    (push ? history.pushState.bind(history) : history.replaceState.bind(history))(
      push ? { sportScheduleFromCalendar: true } : history.state, "", `${location.pathname}?${params}`);
  };
  const changeContext = (nextDate: string, nextView: "day" | "week" | "regular") => {
    if (details) {
      hadDetails.current = false;
      trigger.current = null;
      triggerId.current = "";
      setDetails(null);
      fromCalendar.current = false;
    }
    setDate(nextDate);
    setView(nextView);
    updateWorkspaceRoute(nextDate, nextView);
  };
  const changeDate = (next: string) => { if (!validScheduleDate(next)) return; changeContext(next, view); };
  const changeView = (next: "day" | "week" | "regular") => changeContext(date, next);
  const openDetails = (next: { date: string; trainingId?: string; bookingId?: string }, element: HTMLElement) => {
    trigger.current = element;
    triggerId.current = element.id;
    returnScroll.current = window.scrollY;
    setDetails(next);
    if (workspace) {
      fromCalendar.current = true;
      updateWorkspaceRoute(next.date, view, next, true);
      requestAnimationFrame(() => titleRef.current?.focus({ preventScroll: true }));
    }
  };
  const closeDetails = () => {
    if (workspace && fromCalendar.current) { history.back(); return; }
    setDetails(null);
    if (workspace) updateWorkspaceRoute(details?.date ?? date);
    requestAnimationFrame(() => {
      const opener = trigger.current?.isConnected ? trigger.current : document.querySelector<HTMLElement>(".rumi-date-picker-trigger, .sport-schedule-mode button[aria-pressed='true']");
      opener?.focus({ preventScroll: true });
      window.scrollTo(0, returnScroll.current);
    });
  };
  const detailTitle = detailBooking?.kind === "individual" ? "Индивидуальная тренировка" : "Занятие";
  const showCalendar = !details || (workspace && !mobile);
  const detailContent = details && <>
    <div className="sport-schedule-detail-heading"><h3>{detailTraining?.discipline || detailBooking?.discipline || "Тренировка"}</h3>
      <span>{detailCancelled ? "Отменено" : detailBooking ? statusLabel(detailBooking) : "По расписанию"}</span></div>
    <p className="sport-schedule-detail-time">{detailTraining ? `${detailTraining.time}–${detailTraining.end}` : detailBooking?.time} <span>{dateLabel(details.date)}</span></p>
    {detailTraining ? <dl className="sport-schedule-detail-meta">
      <div><dt>Зал</dt><dd>{detailTraining.gym || "Не указан"}</dd></div><div><dt>Тренер</dt><dd>{detailTraining.coach || "Не указан"}</dd></div>
    </dl> : <dl className="sport-schedule-detail-meta">
      <div><dt>Зал</dt><dd>{detailBooking?.gym || "Не указан"}</dd></div><div><dt>Тренер</dt><dd>{detailBooking?.coach || "Не указан"}</dd></div>
    </dl>}
    {detailCancelled && <p>Занятие отменено</p>}
    {error && <p role="alert">{error}</p>}
    {detailBookings.length > 0 ? <ul className="admin-schedule-detail-list">{detailBookings.map((booking) => <li key={booking.id}>
      <strong>{booking.childName || booking.name}{booking.kind === "Пробное" && " · Пробное"}</strong><span>{statusLabel(booking)}</span>
      {trackAttendance && detailTraining && !detailCancelled && details.date <= current && booking.status !== "cancelled" && <div className="admin-form-actions">
        <button type="button" className="admin-secondary" disabled={saving || booking.status === "came"} onClick={() => void persist(() => onAttendance(booking.id, "came"))}>Пришёл</button>
        <button type="button" className="admin-secondary" disabled={saving || booking.status === "no_show"} onClick={() => void persist(() => onAttendance(booking.id, "no_show"))}>Не пришёл</button>
      </div>}
    </li>)}</ul> : <p>{detailTraining ? "Записей пока нет." : "Занятие недоступно."}</p>}
  </>;
  return <section className={workspace ? "sport-schedule-workspace" : undefined} aria-labelledby="admin-schedule-title">
    <div className="adm-top">
      <div><h1 id="admin-schedule-title" className="adm-h">{role === "trainer" ? "Моё расписание" : "Расписание"}</h1>
        <p className="admin-hint">Занятия по залам и тренерам.</p></div>
      {role === "trainer" ? <button type="button" className="admin-secondary" onClick={() => setShowRoster(true)}>Мои спортсмены</button>
        : !workspace && <button className="btn btn-black" disabled={saving} onClick={addTraining}>+ Добавить занятие</button>}
    </div>
    {showRoster && <AdminDialog title="Мои спортсмены" onClose={() => setShowRoster(false)}><CoachRoster slug={slug} /></AdminDialog>}
    {!editing && !details && error && <p className="sport-admin-alert" role="alert">{error}</p>}
    <div className="sport-schedule-controls-row">
      {workspace && showCalendar && <div className="sport-schedule-mode" role="group" aria-label="Раздел расписания">
        {([["day", "День"], ["week", "Неделя"], ["regular", "Регулярные"]] as const).map(([key, label]) =>
          <button type="button" key={key} className={view === key ? "on" : ""} aria-pressed={view === key} onClick={() => changeView(key)}>{label}</button>)}
      </div>}
      <div className="sport-schedule-report"><ScheduleReport slug={slug} filters={new URLSearchParams({
        start: dates[0], end: dates[6], kind: scheduleKind, gym: gym === ALL ? "" : gym, coach_name: coach === ALL ? "" : coach,
      })} /></div>
    </div>
    {role === "trainer" && <IndividualWindows slug={slug} current={current} gyms={gyms} />}
    {notifications.length > 0 && <details className="admin-editor">
      <summary>Уведомления о записях</summary>
      <ul>{notifications.map((event) => <li key={event.id}><a href={event.path}>{event.text}</a></li>)}</ul>
    </details>}
    {details && workspace && <aside className={`sport-schedule-inspector${mobile ? " is-mobile" : ""}`} aria-labelledby="sport-schedule-detail-title"
      onKeyDown={(event) => {
        if (!mobile || event.key !== "Tab") return;
        const focusable = Array.from(event.currentTarget.querySelectorAll<HTMLElement>('a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])'))
          .filter((node) => node.offsetParent !== null);
        if (!focusable.length) { event.preventDefault(); titleRef.current?.focus(); return; }
        const first = focusable[0]; const last = focusable[focusable.length - 1];
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
      }}>
      <header><h2 id="sport-schedule-detail-title" ref={titleRef} tabIndex={-1}>{detailTitle}</h2>
        <button type="button" className="admin-secondary" onClick={closeDetails}>Назад к расписанию</button></header>
      <div className="sport-schedule-inspector-body">{detailContent}</div>
    </aside>}
    {details && !workspace && <AdminDialog title={detailTitle === "Занятие" ? "Детали занятия" : detailTitle} onClose={closeDetails}>{detailContent}</AdminDialog>}
    {editing && <TrainingEditor item={editing.item} isNew={editing.isNew} gyms={gyms} coaches={coaches} disciplines={disciplines} readOnlyCoach={role === "trainer"}
      saving={saving} saveError={error} cancel={() => { setEditing(null); setError(""); }} onSave={(item) => void persist(() => onTraining(item), () => {
        setEditing(null);
        if (gym !== ALL && item.gym !== gym) setGym(item.gym);
        if (coach !== ALL && item.coach !== coach) setCoach(item.coach);
      })} />}
    {showCalendar && view !== "regular" && <div className="admin-schedule-toolbar">
      <div className="calendar-controls">
        <button aria-label={view === "day" ? "Предыдущий день" : "Предыдущая неделя"} onClick={() => changeDate(moveDate(date, view === "day" ? -1 : -7))}>‹</button>
        {workspace ? <RumiDatePicker label="Период расписания" value={date} displayValue={view === "day" ? `${WEEKDAYS[selectedDay]}, ${dateLabel(date)}` : scheduleLabel} onChange={changeDate} />
          : <span aria-live="polite">{view === "day" ? `${WEEKDAYS[selectedDay]}, ${dateLabel(date)}` : scheduleLabel}</span>}
        <button aria-label={view === "day" ? "Следующий день" : "Следующая неделя"} onClick={() => changeDate(moveDate(date, view === "day" ? 1 : 7))}>›</button>
        <button className="admin-secondary sport-schedule-today" onClick={() => changeDate(current)}>Сегодня</button>
      </div>
      <div className="sport-schedule-filters">
        <ScheduleSelectField label="Зал" value={gym} onChange={setGym} options={[{ value: ALL, label: "Все залы" }, ...gyms.map((item) => ({ value: item.address, label: item.address }))]} />
        {role !== "trainer" && <ScheduleSelectField label="Тренер" value={coach} onChange={setCoach} options={[{ value: ALL, label: "Все тренеры" }, ...activeCoaches.map((name) => ({ value: name, label: name }))]} />}
      </div>
    </div>}
    {showCalendar && view !== "regular" && <div className="seg admin-schedule-filters" role="group" aria-label="Вид тренировок">{([ ["all", "Все"], ["regular", "Регулярные"], ["individual", "Индивидуальные"] ] as const).map(([value, label]) => <button key={value} type="button" className={scheduleKind === value ? "on" : ""} aria-pressed={scheduleKind === value} onClick={() => setScheduleKind(value)}>{label}</button>)}</div>}
    {showCalendar && view === "week" && <div className="admin-schedule-days" aria-label="Дни недели">
      {dates.map((day, index) => <button className="admin-secondary" key={day} aria-pressed={day === date} onClick={() => changeDate(day)}>
        {WEEKDAYS[index]} <span>{calendarDate(day).getDate()}</span>
      </button>)}
    </div>}
    {showCalendar && view !== "regular" && <div className={`admin-schedule-week${workspace ? ` sport-schedule-${view}` : ""}`}>
      {(view === "day" ? [date] : dates).map((day) => {
        const index = DAYS.indexOf(calendarDate(day).getDay());
        const slots = scheduleKind === "individual" ? [] : shown.filter((item) => item.active && item.days.includes(DAYS[index])).sort((a, b) => a.time.localeCompare(b.time));
        return <section className={`week-day${day === date ? " admin-schedule-selected" : ""}`} key={day} aria-label={`${WEEKDAYS[index]}, ${dateLabel(day)}`}>
          <div className="week-day-head"><b>{WEEKDAYS[index]}</b><strong>{dateLabel(day)}</strong>{day === current && <span>Сегодня</span>}</div>
          {scheduleKind !== "regular" && bookings.filter((booking) => booking.kind === "individual" && booking.date === day && (gym === ALL || booking.gym === gym) && (coach === ALL || booking.coach === coach)).map((booking) =>
            <article className="week-class" key={booking.id}>
              <strong className="sport-schedule-class-name">{booking.discipline}</strong><small className="sport-schedule-class-status">Индивидуальная · {statusLabel(booking)}</small>
              <b className="sport-schedule-class-time">{booking.time}</b><span className="sport-schedule-class-date">{dateLabel(day)}</span>
              <span className="sport-schedule-class-coach">Тренер · {booking.coach || "Не указан"}</span><span className="sport-schedule-class-gym">Зал · {booking.gym || "Не указан"}</span>
              <small>Участник · {booking.name}</small>
              <button id={`sport-schedule-booking-${booking.id}`} type="button" onClick={(event) => openDetails({ date: day, bookingId: booking.id }, event.currentTarget)}>Детали занятия</button>
              {role === "trainer" && day >= current && (booking.status === "new" || booking.status === "confirmed") &&
                <IndividualBookingActions slug={slug} booking={booking} current={current} />}
            </article>)}
          {slots.length === 0 && (scheduleKind === "regular" || !bookings.some((booking) => booking.kind === "individual" && booking.date === day && (gym === ALL || booking.gym === gym) && (coach === ALL || booking.coach === coach))) && <p className="week-empty">Нет занятий</p>}
          {slots.map((item) => {
            const key = `${day}:${item.id}`;
            const closed = closedByClub(item, day);
            const cancelled = exceptions[key] === false || closed;
            const participants = bookings.filter((booking) => booking.sessionId === item.id && booking.date === day);
            const count = participants.filter((booking) => booking.status !== "cancelled").length;
            return <article className={`week-class${cancelled ? " week-class-off" : ""}`} style={{ backgroundColor: fillFor(item) }} key={item.id}>
              <strong className="sport-schedule-class-name">{item.discipline}</strong><small className="sport-schedule-class-status">{cancelled ? "Отменено" : "По расписанию"}</small>
              <b className="sport-schedule-class-time">{item.time}–{item.end}</b><span className="sport-schedule-class-date">{dateLabel(day)}</span>
              <span className="sport-schedule-class-coach">Тренер · {item.coach}</span><span className="sport-schedule-class-gym">Зал · {item.gym}</span>
              <small>{count ? `Записей: ${count}` : "Без записей"}</small>
              {cancelled && <small>Занятие отменено</small>}
              <button id={`sport-schedule-training-${day}-${item.id}`} type="button" onClick={(event) => openDetails({ date: day, trainingId: item.id }, event.currentTarget)}>Детали занятия</button>
              {!workspace && <button disabled={saving} onClick={() => editTraining(item)}>Изменить расписание</button>}
              {role !== "trainer" && !closed && day >= current && <button disabled={saving} onClick={() => {
                const affected = count ? ` Записей: ${count}. Сообщите об отмене записанным клиентам.` : "";
                if (!cancelled && !window.confirm(`Вы точно хотите отменить занятие?${affected}`)) return;
                void persist(() => onException(key, cancelled));
              }}>{cancelled ? "Вернуть занятие" : "Отменить занятие"}</button>}
            </article>;
          })}
        </section>;
      })}
    </div>}
    {showCalendar && (workspace ? view === "regular" : scheduleKind !== "individual") && <section className="sport-schedule-regular" aria-labelledby="sport-regular-title">
    {workspace ? <header><div><h2 className="adm-sub" id="sport-regular-title">Регулярные тренировки</h2><p className="admin-hint">Шаблон повторяется по выбранным дням недели. Отмена занятия в календаре меняет одну дату.</p></div>
      {role !== "trainer" && <button className="btn btn-black" disabled={saving} onClick={addTraining}>+ Добавить занятие</button>}</header>
      : <h2 className="adm-sub" id="sport-regular-title">Регулярные тренировки</h2>}
    {workspace && <div className="sport-schedule-regular-filters">
      <ScheduleSelectField label="Зал регулярных тренировок" value={regularGym} onChange={setRegularGym} options={[{ value: ALL, label: "Все залы" }, ...gyms.map((item) => ({ value: item.address, label: item.address }))]} />
      {role !== "trainer" && <ScheduleSelectField label="Тренер регулярных тренировок" value={regularCoach} onChange={setRegularCoach} options={[{ value: ALL, label: "Все тренеры" }, ...activeCoaches.map((name) => ({ value: name, label: name }))]} />}
    </div>}
    {(workspace ? shownRegular : shown).length === 0 && <p className="admin-hint">Тренировок по выбранным фильтрам пока нет.</p>}
    <div className="admin-training-list">{(workspace ? shownRegular : shown).map((item) => <article className="admin-training" style={{ backgroundColor: fillFor(item) }} key={item.id}>
      <div><b>{item.time}–{item.end}</b><strong>{item.discipline}</strong><span>{item.coach}</span><span>{item.gym}</span>
        <small>{WEEKDAYS.filter((_, index) => item.days.includes(DAYS[index])).join(", ")}</small></div>
      <div className="admin-training-actions"><button className="ghost" disabled={saving} onClick={() => editTraining(item)}>Изменить</button>
        <button disabled={saving || editing !== null} onClick={() => void persist(() => onTraining({ ...item, active: !item.active }))}>{item.active ? "Приостановить" : "Включить"}</button></div>
    </article>)}</div></section>}
  </section>;
}

function TrainingEditor({ item, isNew, gyms, coaches, disciplines, readOnlyCoach, saving, saveError, cancel, onSave }: {
  item: Training; gyms: Gym[]; coaches: Coach[]; disciplines: Discipline[]; readOnlyCoach: boolean;
  isNew: boolean; saving: boolean; saveError: string; cancel: () => void; onSave: (item: Training) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [draft, setDraft] = useState(item);
  const selectedColor = draft.color?.toLowerCase() || AUTO_TRAINING_COLOR;
  const colorOptions = [{ value: AUTO_TRAINING_COLOR, label: "Автоматически" }, ...TRAINING_COLORS.filter(({ value }) => value !== AUTO_TRAINING_COLOR),
    ...(selectedColor === AUTO_TRAINING_COLOR || TRAINING_COLORS.some(({ value }) => value === selectedColor)
      ? [] : [{ value: selectedColor, label: "Сохранённый цвет" }])];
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
        {!readOnlyCoach && <ScheduleSelectField label="Тренер" name="coach" required value={String(draft.coachId ?? (draft.coach ? "legacy" : ""))}
          onChange={(value) => {
            const coach = coaches.find((candidate) => String(candidate.id) === value);
            if (value === "legacy") setDraft((previous) => ({ ...previous, coach: item.coach, coachId: null }));
            else setDraft((previous) => ({ ...previous, coach: coach?.name ?? "", coachId: coach?.id ?? null }));
          }} options={[{ value: "", label: "Выберите тренера" },
            ...(draft.coach && draft.coachId == null ? [{ value: "legacy", label: `${draft.coach} · текущая запись` }] : []),
            ...(draft.coachId != null && !coaches.some((person) => person.id === draft.coachId) ? [{ value: String(draft.coachId), label: `${draft.coach} · текущая запись` }] : []),
            ...coaches.map((person) => ({ value: String(person.id), label: `${person.name}${coaches.filter((candidate) => candidate.name === person.name).length > 1 ? ` · № ${person.id}` : ""}` }))]} />}
        <ScheduleSelectField label="Зал" name="gym" required value={draft.gym} onChange={(value) => set("gym", value)}
          options={[{ value: "", label: "Выберите зал" }, ...options(item.gym, gyms.map((row) => row.address)).map((address) => ({ value: address, label: address }))]} />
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
                onChange={() => set("color", value)} style={{ background: value === AUTO_TRAINING_COLOR
                  ? "conic-gradient(#dcfa9d, #bdeed8, #bde5fb, #d2ddff, #e6d9fb, #f9d1e3, #ffddc2, #fff0ad, #dcfa9d)"
                  : trainingFill(value) }} />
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
