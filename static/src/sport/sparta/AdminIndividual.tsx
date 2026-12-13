import { useEffect, useState, type FormEvent } from "react";
import type { Coach } from "./App";
import { sportRequest, WEEKDAYS } from "./admin-api";
import AdminPagination from "./AdminPagination";
import "./admin-individual.css";

type Window = { day_of_week: number; start_time: string; end_time: string; slot_duration_minutes: number; break_minutes: number };
type Service = { id: number; name: string; price: number; duration_minutes: number };
type Setup = { schedules: Window[]; services: Service[] };
type IndividualBooking = {
  id: string; name: string; phone: string; childName?: string; participant?: "self" | "child";
  discipline: string; gym: string; date: string; time: string; status: string; coach: string;
  cancellationReason?: string; cancelledBy?: "club" | "client" | null; paymentStatus?: "paid" | "pending" | "none";
};
type BookingPage = { bookings: IndividualBooking[]; total: number; page: number };
type StatusFilter = "all" | "new" | "confirmed" | "came" | "no_show" | "cancelled";

type OnBookingStatus = (id: string, next: "confirmed" | "came" | "no_show" | "cancelled", reason?: string) => Promise<boolean>;

const STATUS_LABELS: Record<string, string> = {
  new: "Новая", confirmed: "Подтверждена", came: "Пришёл", no_show: "Не пришёл", cancelled: "Отменена",
};

export default function AdminIndividual({
  slug, coaches, canCreate, trainer, workspace = false, canManageSchedule = false,
  canManageBookings = false, trackAttendance = false, viewerName = "", current = "", onStatus,
}: {
  slug: string; coaches: Coach[]; canCreate: boolean; trainer: boolean; workspace?: boolean;
  canManageSchedule?: boolean; canManageBookings?: boolean; trackAttendance?: boolean;
  viewerName?: string; current?: string; onStatus?: OnBookingStatus;
}) {
  if (workspace && slug === "sparta" && onStatus) {
    return <IndividualWorkspace slug={slug} coaches={coaches} canCreate={canCreate} canManageSchedule={canManageSchedule}
      canManageBookings={canManageBookings} trackAttendance={trackAttendance} trainer={trainer} viewerName={viewerName} current={current} onStatus={onStatus} />;
  }
  return <LegacyIndividual slug={slug} coaches={coaches} canCreate={canCreate} trainer={trainer} />;
}

function LegacyIndividual({ slug, coaches, canCreate, trainer }: { slug: string; coaches: Coach[]; canCreate: boolean; trainer: boolean }) {
  const [coach, setCoach] = useState(coaches[0]?.id ?? 0);
  return <section className="admin-individual">
    <h1 className="adm-h">Индивидуальные тренировки</h1>
    {!coach ? <p className="admin-hint">Добавьте тренера клуба.</p> : <>
      {!trainer && <label className="admin-field">Тренер<select value={coach} onChange={(event) => setCoach(Number(event.target.value))}>
        {coaches.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select></label>}
      <CoachSetup slug={slug} coach={coach} canCreate={canCreate} />
    </>}
  </section>;
}

function IndividualWorkspace({ slug, coaches, canCreate, canManageSchedule, canManageBookings, trackAttendance, trainer, viewerName, current, onStatus }: {
  slug: string; coaches: Coach[]; canCreate: boolean; canManageSchedule: boolean; canManageBookings: boolean;
  trackAttendance: boolean; trainer: boolean; viewerName: string; current: string; onStatus: OnBookingStatus;
}) {
  const ownMatches = coaches.filter((item) => item.name === viewerName);
  const ownCoach = ownMatches.length === 1 ? ownMatches[0].id : coaches.length === 1 ? coaches[0].id : 0;
  const [section, setSection] = useState<"bookings" | "settings">(() => canManageBookings || trainer ? "bookings" : "settings");
  const [settingsCoach, setSettingsCoach] = useState(trainer ? ownCoach : (coaches[0]?.id ?? 0));
  const canViewBookings = canManageBookings || trainer;
  return <section className="admin-individual-workspace" aria-labelledby="admin-individual-title">
    <header className="admin-individual-heading">
      <div><h1 id="admin-individual-title" className="adm-h">Индивидуальные тренировки</h1>
        <p className="admin-hint">Записи спортсменов, расписание тренеров и услуги.</p></div>
    </header>
    <nav className="admin-individual-nav" aria-label="Раздел индивидуальных тренировок">
      {canViewBookings && <button type="button" aria-pressed={section === "bookings"} onClick={() => setSection("bookings")}>Записи</button>}
      {(canManageSchedule || canCreate || trainer) && <button type="button" aria-pressed={section === "settings"} onClick={() => setSection("settings")}>Окна и услуги</button>}
    </nav>
    {section === "bookings" && canViewBookings && <IndividualBookings slug={slug} canManageBookings={canManageBookings}
      trackAttendance={trackAttendance} trainer={trainer} current={current} onStatus={onStatus} />}
    {section === "settings" && (canManageSchedule || canCreate || trainer) && <div className="admin-individual-settings">
      {!trainer && <label className="admin-individual-coach">Тренер<select value={settingsCoach} onChange={(event) => setSettingsCoach(Number(event.target.value))}>
        {coaches.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select></label>}
      {trainer && !settingsCoach && <p className="admin-hint" role="alert">Не удалось определить ваш профиль тренера. Обратитесь к администратору клуба.</p>}
      {settingsCoach > 0 && <CoachSetup key={settingsCoach} slug={slug} coach={settingsCoach} canCreate={canCreate}
        canSaveSchedule={canManageSchedule || trainer} />}
    </div>}
  </section>;
}

function IndividualBookings({ slug, canManageBookings, trackAttendance, trainer, current, onStatus }: {
  slug: string; canManageBookings: boolean; trackAttendance: boolean; trainer: boolean; current: string; onStatus: OnBookingStatus;
}) {
  const [status, setStatus] = useState<StatusFilter>("all");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const [reload, setReload] = useState(0);
  const [result, setResult] = useState<{ path: string; data?: BookingPage; error?: string }>();
  const [busy, setBusy] = useState("");
  const [message, setMessage] = useState("");
  const [cancelling, setCancelling] = useState("");
  const [cancelReason, setCancelReason] = useState("");
  const params = new URLSearchParams({ kind: "individual", status, page: String(page), per_page: "30" });
  if (query.trim()) params.set("query", query.trim());
  const path = `/manage/bookings?${params}`;

  useEffect(() => {
    const controller = new AbortController();
    setResult(undefined);
    void sportRequest<BookingPage>(slug, path, { signal: controller.signal }).then((data) => {
      if (!controller.signal.aborted) setResult({ path, data });
    }).catch((error: Error) => {
      if (!controller.signal.aborted) setResult({ path, error: error.message });
    });
    return () => controller.abort();
  }, [slug, path, reload]);

  async function updateStatus(booking: IndividualBooking, next: "confirmed" | "came" | "no_show" | "cancelled", reason = "") {
    setBusy(booking.id); setMessage("");
    try {
      if (!await onStatus(booking.id, next, reason)) return;
      setMessage(`Статус записи обновлён: ${STATUS_LABELS[next]}.`);
      setCancelling(""); setCancelReason(""); setReload((value) => value + 1);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Не удалось обновить запись.");
    } finally { setBusy(""); }
  }

  const data = result?.path === path ? result.data : undefined;
  const error = result?.path === path ? result.error : undefined;
  return <section className="admin-individual-list" aria-labelledby="admin-individual-list-title">
    <header className="admin-individual-list-heading"><div><h2 id="admin-individual-list-title" className="adm-sub">Записи</h2>
      <p className="admin-hint">Список индивидуальных записей и их текущие статусы.</p></div></header>
    <div className="admin-individual-filters" role="group" aria-label="Фильтры записей">
      <label>Поиск спортсмена<input type="search" value={query} maxLength={120} onChange={(event) => { setPage(1); setQuery(event.target.value); }} /></label>
      <label>Статус<select value={status} onChange={(event) => { setPage(1); setStatus(event.target.value as StatusFilter); }}>
        <option value="all">Все статусы</option><option value="new">Новые</option><option value="confirmed">Подтверждённые</option>
        <option value="came">Пришли</option><option value="no_show">Не пришли</option><option value="cancelled">Отменённые</option>
      </select></label>
    </div>
    {message && <p className="admin-individual-feedback" role="status">{message}</p>}
    {error && <p className="admin-individual-feedback" role="alert">{error} <button type="button" className="admin-text-button" onClick={() => setReload((value) => value + 1)}>Повторить</button></p>}
    {!data && !error && <p className="admin-hint" role="status">Загружаем записи…</p>}
    {data && !data.bookings.length && <p className="admin-individual-empty">По выбранным фильтрам записей нет.</p>}
    {data && data.bookings.length > 0 && <div className="admin-individual-records">
      {data.bookings.map((booking) => {
        const canMark = trackAttendance && booking.status === "confirmed" && !!current && !!booking.date && booking.date <= current;
        const cancellable = canManageBookings && (booking.status === "new" || booking.status === "confirmed");
        const confirmable = canManageBookings && booking.status === "new" && !!booking.date && !!booking.time && booking.time !== "По согласованию";
        return <article className="admin-individual-record" key={booking.id}>
          <div className="admin-individual-record-main"><strong>{booking.participant === "child" ? booking.childName || booking.name : booking.name}</strong>
            {booking.participant === "child" && <small>Контакт родителя: {booking.name}</small>}
            <a href={`tel:${booking.phone.replace(/[^\d+]/g, "")}`}>{booking.phone}</a>
            <span>{booking.discipline || "Индивидуальная тренировка"}{booking.gym ? ` · ${booking.gym}` : ""}</span>
            {booking.cancellationReason && <small>Причина отмены: {booking.cancellationReason}</small>}
          </div>
          <div className="admin-individual-record-meta"><span>{booking.date || "Дата не назначена"}{booking.time ? ` · ${booking.time}` : ""}</span>
            <small>{booking.coach || "Тренер не назначен"}</small>
            {booking.paymentStatus && <small>{booking.paymentStatus === "paid" ? "Оплата подтверждена" : booking.paymentStatus === "pending" ? "Оплата ожидается" : "Счёт не выставлен"}</small>}
          </div>
          <div className="admin-individual-record-status"><span className={`admin-individual-status is-${booking.status}`}>{STATUS_LABELS[booking.status] || booking.status}</span>
            <div className="admin-individual-actions">
              {confirmable && <button type="button" className="admin-secondary" disabled={!!busy} onClick={() => void updateStatus(booking, "confirmed")}>Подтвердить</button>}
              {canMark && <><button type="button" className="admin-secondary" disabled={!!busy} onClick={() => void updateStatus(booking, "came")}>Пришёл</button>
                <button type="button" className="admin-secondary" disabled={!!busy} onClick={() => void updateStatus(booking, "no_show")}>Не пришёл</button></>}
              {cancellable && !cancelling && <button type="button" className="admin-secondary" disabled={!!busy} onClick={() => { setCancelling(booking.id); setCancelReason(""); }}>Отменить</button>}
            </div>
            {cancelling === booking.id && <form className="admin-individual-cancel" onSubmit={(event) => { event.preventDefault(); void updateStatus(booking, "cancelled", cancelReason.trim()); }}>
              <label>Причина отмены<input value={cancelReason} maxLength={255} onChange={(event) => setCancelReason(event.target.value)} /></label>
              <button type="submit" className="admin-secondary" disabled={!!busy}>Подтвердить отмену</button>
              <button type="button" className="admin-text-button" disabled={!!busy} onClick={() => setCancelling("")}>Назад</button>
            </form>}
          </div>
        </article>;
      })}
    </div>}
    {data && <AdminPagination page={page} total={data.total} onChange={setPage} />}
    {trainer && !canManageBookings && <p className="admin-hint">Тренер видит только свои записи; доступ к ним проверяет сервер.</p>}
  </section>;
}

function CoachSetup({ slug, coach, canCreate, canSaveSchedule = true }: { slug: string; coach: number; canCreate: boolean; canSaveSchedule?: boolean }) {
  const path = `/coaches/${coach}/schedule`;
  const [data, setData] = useState<Setup>();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    sportRequest<Setup>(slug, path, { signal: controller.signal })
      .then((result) => { if (!controller.signal.aborted) { setData(result); setError(""); } })
      .catch((reason) => { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "Не удалось загрузить настройки."); });
    return () => controller.abort();
  }, [slug, path]);
  const send = async (endpoint: string, value: object) => sportRequest(slug, endpoint, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(value),
  });
  const change = <K extends keyof Window>(index: number, field: K, value: Window[K]) =>
    setData((previous) => previous && { ...previous, schedules: previous.schedules.map((item, position) =>
      position === index ? { ...item, [field]: value } : item) });
  async function saveSchedules(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setMessage(""); setError("");
    try { await send(path, { schedules: data?.schedules ?? [] }); setMessage("Окна тренера сохранены."); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "Не удалось сохранить окна."); }
    finally { setBusy(false); }
  }
  async function addService(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); const form = event.currentTarget; const fields = new FormData(form);
    setBusy(true); setMessage(""); setError("");
    try {
      await send("/manage/services", { coach_id: coach, name: fields.get("name"), price: Number(fields.get("price")), duration_minutes: Number(fields.get("duration")) });
      setData(await sportRequest<Setup>(slug, path)); form.reset(); setMessage("Услуга добавлена.");
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Не удалось добавить услугу."); }
    finally { setBusy(false); }
  }

  return <div className="admin-individual-setup">
    {(message || error) && <p className="admin-individual-feedback" role={error ? "alert" : "status"}>{error || message}</p>}
    {!data && !error && <p className="admin-hint" role="status">Загружаем окна и услуги…</p>}
    {data && <>
      <form className="admin-individual-panel" onSubmit={saveSchedules}>
        <div className="admin-individual-panel-heading"><div><h2 className="adm-sub">Окна для записи</h2><p className="admin-hint">Повторяющееся недельное расписание выбранного тренера.</p></div></div>
        {!data.schedules.length && <p className="admin-individual-empty">Окон нет — запись по этому расписанию закрыта.</p>}
        <div className="admin-individual-windows">
          {data.schedules.map((item, index) => <fieldset disabled={busy || !canSaveSchedule} className="admin-individual-window" key={index}>
            <label>День<select value={item.day_of_week} onChange={(event) => change(index, "day_of_week", Number(event.target.value))}>
              {WEEKDAYS.map((day, value) => <option key={day} value={value}>{day}</option>)}
            </select></label>
            <label>С<input type="time" required value={item.start_time} onChange={(event) => change(index, "start_time", event.target.value)} /></label>
            <label>По<input type="time" required value={item.end_time} onChange={(event) => change(index, "end_time", event.target.value)} /></label>
            <label>Шаг, мин<input type="number" min={15} max={240} required value={item.slot_duration_minutes} onChange={(event) => change(index, "slot_duration_minutes", Number(event.target.value))} /></label>
            <label>Перерыв, мин<input type="number" min={0} max={120} required value={item.break_minutes} onChange={(event) => change(index, "break_minutes", Number(event.target.value))} /></label>
            <button type="button" className="admin-text-button" onClick={() => setData((previous) => previous && ({ ...previous, schedules: previous.schedules.filter((_, position) => position !== index) }))}>Убрать окно</button>
          </fieldset>)}
        </div>
        {canSaveSchedule ? <div className="admin-individual-panel-actions">
          <button type="button" className="admin-secondary" disabled={busy || data.schedules.length >= 84} onClick={() => setData({ ...data, schedules: [...data.schedules, {
            day_of_week: 0, start_time: "09:00", end_time: "12:00", slot_duration_minutes: 60, break_minutes: 0,
          }] })}>Добавить окно</button>
          <button type="submit" className="btn btn-black" disabled={busy}>{busy ? "Сохраняем…" : "Сохранить окна"}</button>
        </div> : <p className="admin-hint">Для изменения окон нужно право управления расписанием.</p>}
      </form>
      <section className="admin-individual-panel" aria-labelledby="admin-individual-services-title">
        <div className="admin-individual-panel-heading"><div><h2 id="admin-individual-services-title" className="adm-sub">Услуги</h2>
          <p className="admin-hint">Предложения, доступные для индивидуальной записи.</p></div></div>
        {data.services.length ? <ul className="admin-individual-services">{data.services.map((item) => <li key={item.id}>
          <strong>{item.name}</strong><span>{item.duration_minutes} мин · {item.price.toLocaleString("ru-RU")} ₽</span>
        </li>)}</ul> : <p className="admin-individual-empty">Услуг для этого тренера пока нет.</p>}
        {canCreate && <form className="admin-individual-service-form" onSubmit={addService}>
          <div className="admin-individual-panel-heading"><h3>Добавить услугу</h3></div>
          <fieldset disabled={busy}>
            <label>Название<input name="name" required maxLength={160} /></label>
            <label>Цена, ₽<input name="price" type="number" min={0} max={2147483647} required /></label>
            <label>Длительность, мин<input name="duration" type="number" min={15} max={240} defaultValue={60} required /></label>
          </fieldset>
          <div className="admin-individual-panel-actions"><button className="btn btn-black" disabled={busy}>Добавить услугу</button></div>
        </form>}
      </section>
    </>}
  </div>;
}
