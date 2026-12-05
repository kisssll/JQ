import { PhoneInput } from "./PhoneInput";
import { useEffect, useState } from "react";
import AdminPagination from "./AdminPagination";
import AdminDialog from "./AdminDialog";
import ReportLinks from "./ReportLinks";
import { ADMIN_PAGE_SIZE, calendarDate, dateKey, sportRequest, WEEKDAYS } from "./admin-api";

type Client = {
  id: number;
  participant_id: number | null;
  name: string;
  contact: string;
  phone: string;
  participant: "self" | "child";
  visits: number;
  last_visit: string | null;
  booking_status: string | null;
  payment_status: "paid" | "pending" | "none" | null;
  active: boolean;
  gym: string | null;
};
type Visit = { id: number; name: string; date: string | null; time: string; gym: string; discipline: string; coach: string };
type VisitPage = { visits: Visit[]; has_more: boolean };
type ClientBooking = { id: string; date: string; time: string; kind: string; discipline: string; gym: string; coach: string; status: string };
type Followup = { next_on: string | null; responsible: string; outcome: string };
type ClientOverview = {
  phone: string | null; lastVisit: string | null; followup: Followup | null;
  profile: { name: string; kind: "self" | "child"; age: number | null; heightCm: number | null; weightKg: number | null; representative: string | null };
  memberships?: { id: number; plan: string; startsOn: string; endsOn: string | null; coversToday: boolean; paidOn: string | null; paymentStatus: "pending" | "paid" | null }[];
};
export type SportClientSelection = { id: number; name: string; participantId?: number; phone?: string };
const bookingLabels: Record<string, string> = { new: "Заявка отправлена", pending: "Заявка отправлена", confirmed: "Подтверждена", came: "Пришёл", no_show: "Не пришёл", cancelled: "Отменена" };
const paymentLabels = { paid: "Подтверждена", pending: "Ожидается", none: "Не зарегистрирована" };

function useSportPage<T>(slug: string, path: string | null) {
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<{ path: string; data?: T; error?: string }>();
  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    setResult(undefined);
    void sportRequest<T>(slug, path, { signal: controller.signal }).then((data) => {
      if (!controller.signal.aborted) setResult({ path, data });
    }).catch((error: Error) => {
      if (!controller.signal.aborted) setResult({ path, error: error.message });
    });
    return () => controller.abort();
  }, [slug, path, attempt]);
  return { ...((path === result?.path && result) || {}), retry: () => setAttempt((value) => value + 1) };
}

function shortDate(value: string | null) {
  return value ? calendarDate(value).toLocaleDateString("ru-RU") : "—";
}

type CoachRosterRow = {
  id?: number; participantId: number | null; groupId?: number; name: string;
  gym: string; discipline: string; date: string | null; time?: string | null; status?: string;
};

export function CoachRoster({ slug, coachId, onClient }: {
  slug: string; coachId?: number; onClient?: (client: SportClientSelection) => void;
}) {
  const [kind, setKind] = useState<"regular" | "trial">("regular");
  const [page, setPage] = useState(1);
  const params = new URLSearchParams({ kind, page: String(page) });
  if (coachId !== undefined) params.set("coach_id", String(coachId));
  const roster = useSportPage<{ rows: CoachRosterRow[]; total: number }>(slug, `/manage/coach-roster?${params}`);
  return <section className="admin-coach-roster">
    <div className="seg" role="group" aria-label="Список спортсменов">
      {([["regular", "Ходят на тренировки"], ["trial", "Записались на пробное"]] as const).map(([value, label]) =>
        <button key={value} type="button" aria-pressed={kind === value} onClick={() => { setKind(value); setPage(1); }}>{label}</button>)}
    </div>
    {!roster.data ? <DataMessage error={roster.error} retry={roster.retry} />
      : !roster.data.rows.length ? <p>{kind === "regular" ? "В списке пока нет спортсменов." : "Пробных записей пока нет."}</p>
        : <ul className="admin-report-list">{roster.data.rows.map((row) => {
          const id = row.participantId ?? row.id;
          return <li key={row.id ?? `${row.participantId}:${row.groupId}`}>
            <span>
              {onClient && id != null ? <button className="admin-text-button" type="button" onClick={() => onClient({ id, name: row.name, participantId: row.participantId ?? undefined })}>{row.name}</button> : <strong>{row.name}</strong>}
              <small>{[row.discipline, row.gym].filter(Boolean).join(" · ")}</small>
            </span>
            <span>
              {kind === "trial" ? <>{row.date ? `${shortDate(row.date)} ${row.time?.slice(0, 5) ?? ""}` : "Без назначенного времени"}<small>{row.status ? bookingLabels[row.status] || row.status : ""}</small></>
                : row.date ? `Последнее посещение ${shortDate(row.date)}` : "Посещения не отмечены"}
            </span>
          </li>;
        })}</ul>}
    {roster.data && <AdminPagination page={page} total={roster.data.total} onChange={setPage} />}
  </section>;
}

function ClientCard({ slug, participantId, onProfileSaved }: { slug: string; participantId: number; onProfileSaved: (name: string) => void }) {
  const path = `/manage/clients/${participantId}`;
  const overview = useSportPage<ClientOverview>(slug, `${path}/overview`);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState("");
  const [saveError, setSaveError] = useState("");
  const [editingProfile, setEditingProfile] = useState(false);
  const [profileError, setProfileError] = useState("");
  if (!overview.data) return <DataMessage error={overview.error} retry={overview.retry} />;
  const { phone, lastVisit, memberships, followup, profile } = overview.data;
  return <section className="admin-editor" aria-label="Карточка участника">
    <dl className="admin-client-profile">
      {profile?.name && <div><dt>Имя спортсмена</dt><dd>{profile.name}</dd></div>}
      {profile?.representative && <div><dt>Представитель</dt><dd>{profile.representative}</dd></div>}
      {profile?.age != null && <div><dt>Возраст</dt><dd>{profile.age}</dd></div>}
      {profile?.heightCm != null && <div><dt>Рост</dt><dd>{profile.heightCm} см</dd></div>}
      {profile?.weightKg != null && <div><dt>Вес</dt><dd>{profile.weightKg} кг</dd></div>}
      {phone && <div><dt>Телефон для связи</dt><dd><a href={`tel:${phone}`}>{phone}</a></dd></div>}
      <div><dt>Последнее посещение</dt><dd>{shortDate(lastVisit)}</dd></div>
    </dl>
    {profile && (!editingProfile ? <button className="admin-secondary" type="button" onClick={() => setEditingProfile(true)}>Изменить данные спортсмена</button>
      : <form className="admin-editor-grid" onSubmit={async (event) => {
        event.preventDefault();
        const fields = new FormData(event.currentTarget);
        setSaving(true);
        setProfileError("");
        try {
          await sportRequest(slug, `${path}/profile`, {
            method: "PUT", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ kind: profile.kind, name: fields.get("name"),
              ...(profile.kind === "child" ? { representative: fields.get("representative") } : {}),
              age: Number(fields.get("age")) || null, height_cm: Number(fields.get("height_cm")) || null, weight_kg: Number(fields.get("weight_kg")) || null }),
          });
          setEditingProfile(false);
          setMessage("Данные спортсмена обновлены.");
          onProfileSaved(String(fields.get("name") ?? "").trim());
          overview.retry();
        } catch (error) {
          setProfileError(error instanceof Error ? error.message : "Не удалось сохранить данные.");
        } finally { setSaving(false); }
      }}>
        <label>Имя<input name="name" required minLength={2} maxLength={100} defaultValue={profile.name} /></label>
        {profile.kind === "child" && <label>ФИО представителя<input name="representative" maxLength={100} defaultValue={profile.representative ?? ""} /></label>}
        <label>Возраст<input name="age" type="number" min={profile.kind === "child" ? 5 : 18} max={profile.kind === "child" ? 17 : 120} required={profile.kind === "child"} defaultValue={profile.age ?? undefined} /></label>
        <label>Рост, см<input name="height_cm" type="number" min=".1" max="300" step=".1" defaultValue={profile.heightCm ?? undefined} /></label>
        <label>Вес, кг<input name="weight_kg" type="number" min=".1" max="600" step=".1" defaultValue={profile.weightKg ?? undefined} /></label>
        <div className="admin-form-actions">
          <button type="submit" className="btn btn-black" disabled={saving}>Сохранить</button>
          <button type="button" className="admin-secondary" disabled={saving} onClick={() => { setEditingProfile(false); setProfileError(""); }}>Отмена</button>
        </div>
        {profileError && <p role="alert">{profileError}</p>}
      </form>)}
    {memberships && <div>
      <h3 className="adm-sub">Абонементы и покупки</h3>
      {memberships.length ? <ul className="admin-report-list">{[...memberships].sort((a, b) => Number(b.coversToday) - Number(a.coversToday)).map((item) => <li key={item.id}>
        <span><strong>{item.plan}</strong><small>{shortDate(item.startsOn)} — {item.endsOn ? shortDate(item.endsOn) : "без даты окончания"}</small></span>
        <span>{item.paidOn ? `Оплачен ${shortDate(item.paidOn)}` : paymentLabels[item.paymentStatus ?? "none"]}{item.coversToday && item.paymentStatus === "paid" && <small>Действует сейчас</small>}</span>
      </li>)}</ul> : <p>Абонементов пока нет.</p>}
    </div>}
    <form onSubmit={async (event) => {
      event.preventDefault();
      const fields = new FormData(event.currentTarget);
      setSaving(true);
      setMessage("");
      setSaveError("");
      try {
        await sportRequest(slug, `${path}/followup`, {
          method: "PUT", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            next_on: fields.get("next_on") || null,
            responsible: String(fields.get("responsible") || "").trim(),
            outcome: String(fields.get("outcome") || "").trim(),
          }),
        });
        setMessage("Контакт сохранён.");
      } catch (error) {
        setSaveError(error instanceof Error ? error.message : "Не удалось сохранить контакт.");
      } finally {
        setSaving(false);
      }
    }}>
      <fieldset disabled={saving} className="admin-editor admin-editor-grid">
        <legend>Следующий контакт</legend>
        <label>Когда связаться<input type="date" name="next_on" defaultValue={followup?.next_on ?? ""} /></label>
        <label>Ответственный<input name="responsible" maxLength={100} defaultValue={followup?.responsible ?? ""} /></label>
        <label>Результат разговора<textarea name="outcome" rows={3} maxLength={1000} defaultValue={followup?.outcome ?? ""} /></label>
        <button type="submit" className="admin-secondary">{saving ? "Сохраняем…" : "Сохранить контакт"}</button>
      </fieldset>
      {message && <p role="status">{message}</p>}
      {saveError && <p role="alert">{saveError}</p>}
    </form>
  </section>;
}

function Calendar({ current, month, day, counts, changeMonth, selectDay }: {
  current: string; month: string; day: string; counts: Record<string, number>;
  changeMonth: (month: string) => void; selectDay: (day: string) => void;
}) {
  const first = calendarDate(month);
  const year = first.getFullYear();
  const index = first.getMonth();
  const leading = (first.getDay() + 6) % 7;
  const length = new Date(year, index + 1, 0).getDate();
  return <aside className="admin-mini-calendar" aria-label="Календарь посещений">
    <div className="admin-calendar-nav">
      <button type="button" aria-label="Предыдущий месяц" onClick={() => changeMonth(dateKey(new Date(year, index - 1, 1)))}>‹</button>
      <h2>{first.toLocaleDateString("ru-RU", { month: "long", year: "numeric" })}</h2>
      <button type="button" aria-label="Следующий месяц" onClick={() => changeMonth(dateKey(new Date(year, index + 1, 1)))}>›</button>
    </div>
    <div className="admin-mini-grid">
      {WEEKDAYS.map((weekday) => <span className="admin-mini-weekday" key={weekday}>{weekday}</span>)}
      {Array.from({ length: leading }, (_, i) => <span aria-hidden="true" key={`empty-${i}`} />)}
      {Array.from({ length }, (_, i) => {
        const date = dateKey(new Date(year, index, i + 1));
        const count = counts[date] ?? 0;
        return <button key={date} type="button" aria-current={date === current ? "date" : undefined}
          aria-pressed={date === day} aria-label={`${shortDate(date)}${count ? `, посещений: ${count}` : ""}`}
          onClick={() => selectDay(date)}>
          {i + 1}{count > 0 && <span className="admin-visit-dot" aria-hidden="true" />}
        </button>;
      })}
    </div>
    <button className="admin-text-button" type="button" onClick={() => { changeMonth(`${current.slice(0, 7)}-01`); selectDay(current); }}>Сегодня</button>
  </aside>;
}

function VisitTable({ visits, selectClient }: { visits: Visit[]; selectClient?: (id: number, name: string) => void }) {
  return <div className="admin-table-scroll"><table className="admin-data-table admin-visit-table">
    <thead><tr>{selectClient && <th scope="col">Клиент</th>}<th scope="col">Зал</th><th scope="col">Дата</th><th scope="col">Время</th><th scope="col">Тренировка</th></tr></thead>
    <tbody>{visits.map((visit) => <tr key={visit.id}>
      {selectClient && <td><button className="admin-text-button" onClick={() => selectClient(visit.id, visit.name)}>{visit.name}</button></td>}
      <td>{visit.gym || "—"}</td><td>{shortDate(visit.date)}</td><td>{visit.time || "—"}</td>
      <td>{visit.discipline || "—"}{visit.coach && <small>{visit.coach}</small>}</td>
    </tr>)}</tbody>
  </table></div>;
}

function Pagination({ offset, more, onChange }: { offset: number; more?: boolean; onChange: (offset: number) => void }) {
  if (!offset && !more) return null;
  return <div className="admin-pagination" aria-label="Страницы списка">
    <button className="admin-secondary" disabled={!offset} onClick={() => onChange(offset - ADMIN_PAGE_SIZE)}>Назад</button>
    <span>Страница {offset / ADMIN_PAGE_SIZE + 1}</span>
    <button className="admin-secondary" disabled={!more} onClick={() => onChange(offset + ADMIN_PAGE_SIZE)}>Далее</button>
  </div>;
}

function DataMessage({ error, retry }: { error?: string; retry: () => void }) {
  return error ? <div className="admin-data-message" role="alert">{error} <button className="admin-text-button" onClick={retry}>Повторить</button></div>
    : <p className="admin-data-message" role="status">Загружаем данные…</p>;
}

function ManualClient({ slug, onOpen }: { slug: string; onOpen: (id: number, name: string, phone: string) => void }) {
  const [phone, setPhone] = useState("");
  const [lookup, setLookup] = useState("");
  const [kind, setKind] = useState<"self" | "child">("self");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const family = useSportPage<{ participants: { id: number; name: string; kind: string; age: number | null }[] }>(slug,
    lookup ? `/manage/clients/family?${new URLSearchParams({ phone: lookup })}` : null);
  return <details className="admin-editor admin-active-members">
    <summary>Добавить клиента</summary>
    <form className="admin-active-toolbar" onSubmit={(event) => { event.preventDefault(); setLookup(phone.trim()); }}>
      <label>Телефон семьи <PhoneInput required value={phone} disabled={saving} onValueChange={phone => {
        setPhone(phone); setLookup(""); setError("");
      }} /></label>
      <button className="admin-secondary" type="submit" disabled={saving}>Найти в клубе</button>
    </form>
    {lookup && !family.data && <DataMessage error={family.error} retry={family.retry} />}
    {family.data && <>
      {family.data.participants.length > 0 ? <ul className="admin-report-list">
        {family.data.participants.map((person) => <li key={person.id}><button className="admin-text-button" onClick={() => onOpen(person.id, person.name, lookup)}>
          {person.name}{person.age != null && ` · ${person.age} лет`}
        </button></li>)}
      </ul> : <p>В этом клубе спортсменов с таким номером нет.</p>}
      <form className="admin-editor-grid" onSubmit={async (event) => {
        event.preventDefault();
        const fields = new FormData(event.currentTarget);
        const name = String(fields.get("name") ?? "").trim();
        setSaving(true); setError("");
        try {
          const result = await sportRequest<{ id: number }>(slug, "/manage/clients", {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ phone: lookup, kind, name, representative: fields.get("representative") || "", age: kind === "child" ? Number(fields.get("age")) : null }),
          });
          family.retry();
          onOpen(result.id, name, lookup);
        } catch (reason) {
          setError(reason instanceof Error ? reason.message : "Не удалось сохранить клиента");
        } finally { setSaving(false); }
      }}>
        <label>Спортсмен <select value={kind} disabled={saving} onChange={(event) => setKind(event.target.value === "child" ? "child" : "self")}>
          <option value="self">Взрослый</option><option value="child">Ребёнок</option>
        </select></label>
        <label>ФИО спортсмена <input name="name" required minLength={2} maxLength={100} disabled={saving} /></label>
        {kind === "child" && <>
          <label>Возраст <input type="number" name="age" required min={5} max={17} disabled={saving} /></label>
          <label>ФИО представителя <input name="representative" required minLength={2} maxLength={100} disabled={saving} /></label>
        </>}
        <button className="admin-secondary" type="submit" disabled={saving}>Создать карточку</button>
      </form>
      {error && <p role="alert">{error}</p>}
    </>}
  </details>;
}

export function AdminVisits({ slug, current, gyms }: { slug: string; current: string; gyms: { id: string; address: string }[] }) {
  const [filters, setFilters] = useState({ start: current.slice(0, 7) + "-01", end: current, name: "", gym: "", coach: "" });
  const [offset, setOffset] = useState(0);
  const change = (key: keyof typeof filters, value: string) => { setFilters({ ...filters, [key]: value }); setOffset(0); };
  const page = useSportPage<VisitPage>(slug, "/manage/visits?" + new URLSearchParams({ ...filters, offset: String(offset) }));
  return <section><h1 className="adm-h">Посещения</h1><div className="admin-active-toolbar">
    <label>С<input type="date" value={filters.start} onChange={e => change("start", e.target.value)} /></label>
    <label>По<input type="date" value={filters.end} onChange={e => change("end", e.target.value)} /></label>
    <label>ФИО<input value={filters.name} onChange={e => change("name", e.target.value)}/></label>
    <label>Зал<select value={filters.gym} onChange={e => change("gym", e.target.value)}><option value="">Все</option>{gyms.map(g => <option key={g.id}>{g.address}</option>)}</select></label>
    <label>Тренер<input value={filters.coach} onChange={e => change("coach", e.target.value)}/></label>
    </div>{page.error && <p role="alert">{page.error}</p>}{page.data?.visits.map(v => <p key={v.id}><b>{v.name}</b> · {shortDate(v.date)} {v.time} · {v.gym} · {v.coach}</p>)}
    {page.data?.visits.length === 0 && <p>Посещений за период нет.</p>}
    <div className="admin-form-actions"><button disabled={!offset} onClick={() => setOffset(offset - 40)}>Назад</button>
    <button disabled={!page.data?.has_more} onClick={() => setOffset(offset + 40)}>Далее</button></div></section>;
}

export default function AdminClients({ slug, current, gyms, initialClient, initialCohort, trackAttendance, onPayment, onBookingPayment }: {
  initialCohort?: string; trackAttendance: boolean; slug: string; current: string; gyms: { id: string; address: string }[]; initialClient?: SportClientSelection;
  onPayment?: (client: SportClientSelection) => void; onBookingPayment?: (booking: ClientBooking) => void;
}) {
  const [month, setMonth] = useState(`${current.slice(0, 7)}-01`);
  const [day, setDay] = useState("");
  const [search, setSearch] = useState("");
  const [client, setClient] = useState<SportClientSelection | null>(initialClient ?? null);
  const [offset, setOffset] = useState(0);
  const [historyPage, setHistoryPage] = useState(1);
  const pagination = `offset=${offset}&limit=${ADMIN_PAGE_SIZE}`;
  const [cohort, setCohort] = useState(initialCohort || (slug === "sparta" ? "active" : "all"));
  const [clientMonth, setClientMonth] = useState(current.slice(0, 7));
  const [cohortAge, setCohortAge] = useState("");
  const [cohortGym, setCohortGym] = useState("");
  const [cohortCoach, setCohortCoach] = useState("");
  const clientFilters = new URLSearchParams({ cohort, search, month: clientMonth + "-01" });
  if (cohort === "active") {
    if (cohortAge) clientFilters.set("age", cohortAge);
    if (cohortGym) clientFilters.set("gym", cohortGym);
    if (cohortCoach) clientFilters.set("coach", cohortCoach);
  }
  const selection = day ? `day=${day}` : "";
  const clients = useSportPage<{ clients: Client[]; has_more: boolean }>(slug, selection ? null : `/manage/clients?${pagination}&${clientFilters}`);
  const visits = useSportPage<VisitPage>(slug, day ? `/manage/visits?day=${day}&${pagination}` : null);
  const historyFilter = client?.participantId ? `participant_id=${client.participantId}` : `client_booking=${client?.id}`;
  const history = useSportPage<{ bookings: ClientBooking[]; total: number }>(slug,
    client ? `/manage/bookings?${historyFilter}&page=${historyPage}` : null);
  const calendar = useSportPage<{ counts: Record<string, number> }>(slug, trackAttendance && slug !== "sparta" ? `/manage/visits/calendar?month=${month}` : null);
  const openClient = (id: number, name: string, participantId?: number, phone?: string) => { setClient({ id, name, participantId, phone }); setHistoryPage(1); };
  const selectDay = (date: string) => { setDay(date); setClient(null); setOffset(0); };

  const [activePage, setActivePage] = useState(1);
  const [activeDate, setActiveDate] = useState("");
  const [activeName, setActiveName] = useState("");
  const [minAge, setMinAge] = useState("");
  const [maxAge, setMaxAge] = useState("");
  const [activeGym, setActiveGym] = useState("");
  const activeParams = new URLSearchParams({ page: String(activePage) });
  if (activeDate) activeParams.set("as_of", activeDate);
  if (activeName) activeParams.set("name", activeName);
  if (/^(?:[5-9]|1[0-7])$/.test(minAge)) activeParams.set("min_age", minAge);
  if (/^(?:[5-9]|1[0-7])$/.test(maxAge)) activeParams.set("max_age", maxAge);
  if (activeGym) activeParams.set("gym", activeGym);
  const active = useSportPage<{ members: { id: number; name: string; representative: string | null; phone: string }[]; asOf: string; total: number; has_more: boolean }>(
    slug, `/manage/active-members?${activeParams}`,
  );
  return <section aria-labelledby="admin-clients-title">
    <h1 id="admin-clients-title" className="adm-h">Клиенты</h1>
    {!selection && slug === "sparta" && <div className="admin-client-filters" role="group" aria-label="Фильтры клиентов">
      <label>Список клиентов<select value={cohort} onChange={event => { setCohort(event.target.value); setOffset(0); }}>
        <option value="active">Активные абонементы</option><option value="trial">Посетили пробное</option><option value="all">Все клиенты</option>
      </select></label>
      {cohort === "active" && <label>Месяц<input type="month" value={clientMonth} onChange={event => { setClientMonth(event.target.value || current.slice(0, 7)); setOffset(0); }} /></label>}
      {cohort === "active" && <>
        <label>Возраст<input type="number" min="5" max="120" value={cohortAge} onChange={e => { setCohortAge(e.target.value); setOffset(0); }}/></label>
        <label>Зал<select value={cohortGym} onChange={e => { setCohortGym(e.target.value); setOffset(0); }}><option value="">Все залы</option>{gyms.map(g => <option key={g.id}>{g.address}</option>)}</select></label>
        <label>Тренер<input value={cohortCoach} onChange={e => { setCohortCoach(e.target.value); setOffset(0); }}/></label></>}
      <ReportLinks slug={slug} path="/manage/clients" filters={clientFilters} />
    </div>}
    {!selection && slug !== "sparta" && <ReportLinks slug={slug} path="/manage/clients" filters={clientFilters} />}
    <ManualClient slug={slug} onOpen={(id, name, phone) => openClient(id, name, id, phone)} />
    {slug !== "sparta" && <details className="admin-editor admin-active-members">
      <summary>Активные участники</summary>
      <div className="admin-active-toolbar">
      <label>Дата проверки <input type="date" value={activeDate || active.data?.asOf || current} onChange={(event) => {
        setActiveDate(event.target.value); setActivePage(1);
      }} /></label>
      <label>ФИО <input type="search" value={activeName} maxLength={100} onChange={(event) => { setActiveName(event.target.value); setActivePage(1); }} /></label>
      <label>Возраст от <input type="number" min={5} max={17} value={minAge} onChange={(event) => { setMinAge(event.target.value); setActivePage(1); }} /></label>
      <label>до <input type="number" min={5} max={17} value={maxAge} onChange={(event) => { setMaxAge(event.target.value); setActivePage(1); }} /></label>
      <label>Закреплённый зал <select value={activeGym} onChange={(event) => { setActiveGym(event.target.value); setActivePage(1); }}>
        <option value="">Все</option>{gyms.map((gym) => <option key={gym.id} value={gym.address}>{gym.address}</option>)}
      </select></label>
      {activeDate && <button className="admin-secondary" type="button" onClick={() => { setActiveDate(""); setActivePage(1); }}>Сегодня</button>}
      {active.data && <p>Уникальных участников: <strong>{active.data.total}</strong></p>}
      </div>
      {active.error && <p role="alert">{active.error}</p>}
      {active.data?.members.map((member) => <p key={member.id}><button className="admin-text-button" onClick={() => openClient(member.id, member.name, member.id, member.phone)}>{member.name}</button> · {member.phone}{member.representative && member.representative !== member.name ? ` · ${member.representative}` : ""}</p>)}
      {active.data?.total === 0 && <p>На эту дату нет активных участников.</p>}
      {active.data && <AdminPagination page={activePage} total={active.data.total} onChange={setActivePage} />}
    </details>}
    <div className="admin-clients-layout" style={slug === "sparta" || !trackAttendance ? { gridTemplateColumns: "1fr" } : undefined}>
      {trackAttendance && slug !== "sparta" && <div className="admin-calendar-pane">
        <Calendar current={current} month={month} day={day} counts={calendar.data?.counts ?? {}}
          changeMonth={setMonth} selectDay={selectDay} />
        {calendar.error && <DataMessage error={calendar.error} retry={calendar.retry} />}
      </div>}
      <section className="admin-data-panel" aria-label={day ? "Посещения за день" : "Список клиентов"}>
        <div className="admin-data-head">
          {day && <button className="admin-text-button" onClick={() => { setDay(""); setOffset(0); }}><span aria-hidden="true">← </span>К полному списку клиентов</button>}
          <h2 className="adm-sub">{day ? `Посещения ${shortDate(day)}` : "Все клиенты"}</h2>
          {!day && <input className="record-search" type="search" aria-label="Поиск клиентов" placeholder="Имя или телефон"
            maxLength={160} value={search} onChange={(event) => { setSearch(event.target.value); setOffset(0); }} />}
        </div>
        {client && <AdminDialog title={client.name} onClose={() => setClient(null)}>
          {client.participantId && onPayment && <button className="admin-secondary" type="button" onClick={() => onPayment(client)}>Выставить счёт или внести оплату</button>}
          {client.participantId && <ClientCard key={client.participantId} slug={slug} participantId={client.participantId} onProfileSaved={(name) => {
            setClient((previous) => previous ? { ...previous, name } : previous);
            clients.retry();
            visits.retry();
          }} />}
          {!client.participantId && client.phone && <p><a href={`tel:${client.phone}`}>{client.phone}</a></p>}
          <h3 className="adm-sub">История записей</h3>
          {!history.data ? <DataMessage error={history.error} retry={history.retry} /> : history.data.bookings.length ? <ul className="admin-report-list">
            {history.data.bookings.map((row) => <li key={row.id}><details>
              <summary>{row.discipline || row.kind} · {bookingLabels[row.status] || row.status}</summary>
              <p>{row.kind} · {row.gym || "Зал не назначен"}{row.coach && ` · ${row.coach}`}</p>
              <p>{row.date ? `${shortDate(row.date)} ${row.time}` : "Нужно согласовать время"}</p>
              {onBookingPayment && row.kind === "individual" && row.status !== "cancelled" && <button className="admin-secondary" type="button" onClick={() => onBookingPayment(row)}>Выставить счёт за занятие</button>}
            </details></li>)}
          </ul> : <p className="admin-data-message">Записей пока нет.</p>}
          {history.data && <AdminPagination page={historyPage} total={history.data.total} onChange={setHistoryPage} />}
        </AdminDialog>}
        {day ? <>
          {!visits.data ? <DataMessage error={visits.error} retry={visits.retry} /> : visits.data.visits.length > 0
            ? <VisitTable visits={visits.data.visits} selectClient={openClient} />
            : <p className="admin-data-message">Отмеченных посещений пока нет.</p>}
          <Pagination offset={offset} more={visits.data?.has_more} onChange={setOffset} />
        </> : <>
          {!clients.data ? <DataMessage error={clients.error} retry={clients.retry} /> : clients.data.clients.length > 0
            ? <div className="admin-table-scroll"><table className="admin-data-table admin-directory-table">
              <thead><tr><th scope="col">Клиент</th><th scope="col">Телефон</th><th scope="col">Заявка</th><th scope="col">Зал</th><th scope="col">Абонемент</th><th scope="col">Оплата периода</th>{trackAttendance && <th scope="col">Визиты</th>}</tr></thead>
              <tbody>{clients.data.clients.map((row) => <tr key={`${row.participant_id === null ? "legacy" : "participant"}:${row.id}`}>
                <td><button className="admin-text-button" onClick={() => openClient(row.id, row.name, row.participant_id ?? undefined, row.phone)}>{row.name}</button>
                  {row.participant === "child" && <small>Контакт: {row.contact}</small>}</td>
                <td><a href={`tel:${row.phone}`}>{row.phone}</a></td><td>{row.booking_status ? bookingLabels[row.booking_status] || row.booking_status : "—"}</td>
                <td>{row.gym || "—"}</td><td>{row.active ? "Активен" : "—"}</td><td>{row.payment_status ? paymentLabels[row.payment_status] : "—"}</td>
                {trackAttendance && <td>{row.visits}{row.last_visit && <small>{shortDate(row.last_visit)}</small>}</td>}
              </tr>)}</tbody>
            </table></div>
            : <p className="admin-data-message">{search ? "По этому запросу клиентов нет." : "Клиентов пока нет."}</p>}
          <Pagination offset={offset} more={clients.data?.has_more} onChange={setOffset} />
        </>}
      </section>
    </div>
  </section>;
}
