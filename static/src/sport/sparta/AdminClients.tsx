import { PhoneInput } from "./PhoneInput";
import { useEffect, useId, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from "react";
import AdminPagination from "./AdminPagination";
import AdminDialog from "./AdminDialog";
import ReportLinks from "./ReportLinks";
import BookingFilterSelect from "./BookingFilterSelect";
import RumiDatePicker from "./RumiDatePicker";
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
type ClientListSelection = SportClientSelection & Pick<Client, "contact" | "booking_status" | "visits" | "last_visit" | "gym" | "active" | "payment_status">;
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

function ClientCard({ slug, participantId, onProfileSaved, useSharedDatePicker = false }: { slug: string; participantId: number; onProfileSaved: (name: string) => void; useSharedDatePicker?: boolean }) {
  const path = `/manage/clients/${participantId}`;
  const overview = useSportPage<ClientOverview>(slug, `${path}/overview`);
  const initialNextOn = overview.data?.followup?.next_on ?? "";
  const [nextOn, setNextOn] = useState(initialNextOn);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState("");
  const [saveError, setSaveError] = useState("");
  const [editingProfile, setEditingProfile] = useState(false);
  const [profileError, setProfileError] = useState("");
  useEffect(() => { setNextOn(initialNextOn); }, [participantId, initialNextOn]);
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
        {useSharedDatePicker ? <div className="admin-client-followup-date">
          <span>Когда связаться</span>
          <RumiDatePicker label="Когда связаться" value={nextOn} onChange={setNextOn} />
          <input type="hidden" name="next_on" value={nextOn} />
          <button className="admin-secondary" type="button" disabled={!nextOn} onClick={() => setNextOn("")}>Очистить дату</button>
        </div> : <label>Когда связаться<input type="date" name="next_on" defaultValue={followup?.next_on ?? ""} /></label>}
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

function clientFromLocation(): SportClientSelection | null {
  const params = new URLSearchParams(location.search);
  if (params.get("section") !== "clients") return null;
  const participant = params.get("client");
  if (participant && /^[1-9]\d{0,14}$/.test(participant)) {
    return { id: Number(participant), participantId: Number(participant), name: "Карточка участника" };
  }
  const legacy = params.get("legacy");
  if (legacy && /^[1-9]\d{0,14}$/.test(legacy)) return { id: Number(legacy), name: "Карточка клиента" };
  return null;
}

type ClientCohort = "active" | "trial" | "all";
function clientCohortFromLocation(): ClientCohort | undefined {
  const cohort = new URLSearchParams(location.search).get("cohort");
  return cohort === "active" || cohort === "trial" || cohort === "all" ? cohort : undefined;
}

function ClientsReportLinks({ slug, filters }: { slug: string; filters: URLSearchParams }) {
  const [open, setOpen] = useState(false);
  const [format, setFormat] = useState("xlsx");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const download = async () => {
    setBusy(true);
    setError("");
    try {
      const params = new URLSearchParams(filters);
      params.set("format", format);
      const response = await fetch(`/api/v1/sport/organizations/${encodeURIComponent(slug)}/manage/clients?${params}`, { credentials: "same-origin" });
      if (!response.ok) throw new Error("Не удалось сформировать отчёт.");
      const blob = await response.blob();
      const objectUrl = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = objectUrl;
      anchor.download = format === "pdf" ? "Клиенты.pdf" : "Клиенты.xlsx";
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
      setOpen(false);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Не удалось сформировать отчёт.");
    } finally { setBusy(false); }
  };
  return <>
    <button className="admin-secondary" type="button" onClick={() => { setError(""); setOpen(true); }}>Сформировать отчёт</button>
    {open && <AdminDialog title="Сформировать отчёт" busy={busy} onClose={() => setOpen(false)}>
      <label>Формат файла <select value={format} disabled={busy} onChange={(event) => setFormat(event.target.value)}>
        <option value="xlsx">Excel</option><option value="pdf">PDF</option>
      </select></label>
      {error && <p role="alert">{error}</p>}
      <div className="admin-form-actions"><button className="admin-secondary" type="button" disabled={busy} onClick={() => void download()}>{busy ? "Формируем…" : "Скачать"}</button></div>
    </AdminDialog>}
  </>;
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
  type Filters = { start: string; end: string; name: string; gym: string; coach: string };
  type Period = "month" | "today" | "7days" | "custom";
  type GymOption = { value: string; label: string };
  const storageKey = `sport:visits:${slug}`;
  const monthStart = `${current.slice(0, 7)}-01`;
  const [saved] = useState(() => {
    try { return JSON.parse(sessionStorage.getItem(storageKey) || "null") as { start?: string; end?: string; gym?: string; offset?: number } | null; }
    catch { return null; }
  });
  const [filters, setFilters] = useState<Filters>(() => ({
    start: saved?.start && /^\d{4}-\d{2}-\d{2}$/.test(saved.start) ? saved.start : monthStart,
    end: saved?.end && /^\d{4}-\d{2}-\d{2}$/.test(saved.end) ? saved.end : current,
    name: "", gym: saved?.gym || "", coach: "",
  }));
  const [offset, setOffset] = useState(() => {
    const storedOffset = saved?.offset;
    return typeof storedOffset === "number" && Number.isInteger(storedOffset) && storedOffset >= 0 && storedOffset % ADMIN_PAGE_SIZE === 0 ? storedOffset : 0;
  });
  const [selectedVisit, setSelectedVisit] = useState<Visit | null>(null);
  const [smallScreen, setSmallScreen] = useState(() => typeof window !== "undefined" && window.matchMedia("(max-width: 600px)").matches);
  const [gymMenuOpen, setGymMenuOpen] = useState(false);
  const [activeGymOption, setActiveGymOption] = useState(0);
  const gymPickerId = useId();
  const gymPickerRef = useRef<HTMLDivElement>(null);
  const gymButtonRef = useRef<HTMLButtonElement>(null);
  const inspectorRef = useRef<HTMLElement>(null);
  const inspectorTitleRef = useRef<HTMLHeadingElement>(null);
  const returnFocusRef = useRef<HTMLButtonElement | null>(null);
  const returnScrollRef = useRef(0);
  const gymOptions: GymOption[] = [{ value: "", label: "Все залы" }, ...gyms.map(gym => ({ value: gym.address, label: gym.address }))];
  const selectedGymOption = Math.max(0, gymOptions.findIndex(option => option.value === filters.gym));
  const gymListboxId = `${gymPickerId}-listbox`;
  const invalidRange = !filters.start || !filters.end || filters.start > filters.end;
  const sevenDaysAgo = dateKey(new Date(calendarDate(current).getFullYear(), calendarDate(current).getMonth(), calendarDate(current).getDate() - 6));
  const activePeriod: Period = filters.start === monthStart && filters.end === current ? "month"
    : filters.start === current && filters.end === current ? "today"
      : filters.start === sevenDaysAgo && filters.end === current ? "7days" : "custom";
  const query = new URLSearchParams({ ...filters, offset: String(offset), limit: String(ADMIN_PAGE_SIZE) });
  const page = useSportPage<VisitPage>(slug, invalidRange ? null : `/manage/visits?${query}`);
  useEffect(() => {
    const media = window.matchMedia("(max-width: 600px)");
    const updateScreen = () => setSmallScreen(media.matches);
    updateScreen();
    media.addEventListener("change", updateScreen);
    return () => media.removeEventListener("change", updateScreen);
  }, []);
  useEffect(() => {
    if (!gymMenuOpen) return;
    const closeOutside = (event: PointerEvent) => {
      if (!gymPickerRef.current?.contains(event.target as Node)) setGymMenuOpen(false);
    };
    document.addEventListener("pointerdown", closeOutside);
    return () => document.removeEventListener("pointerdown", closeOutside);
  }, [gymMenuOpen]);
  useEffect(() => {
    if (!gymMenuOpen) return;
    document.getElementById(`${gymPickerId}-option-${activeGymOption}`)?.scrollIntoView({ block: "nearest" });
  }, [gymMenuOpen, gymPickerId, activeGymOption]);
  useEffect(() => {
    if (!selectedVisit) return;
    const frame = requestAnimationFrame(() => inspectorTitleRef.current?.focus({ preventScroll: true }));
    return () => cancelAnimationFrame(frame);
  }, [selectedVisit]);
  useEffect(() => {
    try {
      const savedState: { start: string; end: string; gym: string; offset?: number } = {
        start: filters.start, end: filters.end, gym: filters.gym,
        ...(!filters.name.trim() && !filters.coach.trim() ? { offset } : {}),
      };
      sessionStorage.setItem(storageKey, JSON.stringify(savedState));
    } catch { /* Хранилище браузера может быть отключено; журнал продолжает работать без восстановления фильтров. */ }
  }, [storageKey, filters.start, filters.end, filters.gym, filters.name, filters.coach, offset]);
  const update = (key: keyof Filters, value: string) => {
    setFilters((previous) => ({ ...previous, [key]: value }));
    setOffset(0);
  };
  const selectPeriod = (next: Exclude<Period, "custom">) => {
    const today = calendarDate(current);
    const start = next === "month" ? monthStart
      : next === "today" ? current
        : dateKey(new Date(today.getFullYear(), today.getMonth(), today.getDate() - 6));
    setFilters((previous) => ({ ...previous, start, end: current }));
    setOffset(0);
  };
  const clear = () => {
    setFilters({ start: monthStart, end: current, name: "", gym: "", coach: "" });
    setOffset(0);
  };
  const chooseGym = (index: number) => {
    const option = gymOptions[index];
    if (!option) return;
    update("gym", option.value);
    setActiveGymOption(index);
    setGymMenuOpen(false);
    requestAnimationFrame(() => gymButtonRef.current?.focus({ preventScroll: true }));
  };
  const openGymMenu = () => {
    setActiveGymOption(selectedGymOption);
    setGymMenuOpen(true);
  };
  const onGymKeyDown = (event: ReactKeyboardEvent<HTMLButtonElement>) => {
    if (event.key === "Escape" && gymMenuOpen) {
      event.preventDefault();
      event.stopPropagation();
      setGymMenuOpen(false);
      gymButtonRef.current?.focus({ preventScroll: true });
      return;
    }
    if (!gymMenuOpen && (event.key === "ArrowDown" || event.key === "ArrowUp")) {
      event.preventDefault();
      openGymMenu();
      return;
    }
    if (!gymMenuOpen) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : -1;
      setActiveGymOption(index => (index + step + gymOptions.length) % gymOptions.length);
    } else if (event.key === "Home" || event.key === "End") {
      event.preventDefault();
      setActiveGymOption(event.key === "Home" ? 0 : gymOptions.length - 1);
    } else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      chooseGym(activeGymOption);
    }
  };
  const openVisit = (visit: Visit, trigger: HTMLButtonElement) => {
    returnScrollRef.current = window.scrollY;
    returnFocusRef.current = trigger;
    setSelectedVisit(visit);
  };
  const closeVisit = () => {
    const trigger = returnFocusRef.current;
    const scrollY = returnScrollRef.current;
    setSelectedVisit(null);
    requestAnimationFrame(() => {
      if (smallScreen) window.scrollTo({ top: scrollY, behavior: "auto" });
      trigger?.focus({ preventScroll: true });
    });
  };
  const onInspectorKeyDown = (event: ReactKeyboardEvent<HTMLElement>) => {
    if (event.key === "Escape") {
      event.preventDefault();
      closeVisit();
      return;
    }
    if (!smallScreen || event.key !== "Tab" || !inspectorRef.current) return;
    const controls = [...inspectorRef.current.querySelectorAll<HTMLElement>("button:not(:disabled), a[href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex='-1'])")];
    if (!controls.length) return;
    const first = controls[0];
    const last = controls[controls.length - 1];
    const active = document.activeElement;
    if (event.shiftKey && (active === first || active === inspectorTitleRef.current)) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && (active === last || active === inspectorTitleRef.current)) {
      event.preventDefault();
      first.focus();
    }
  };
  const visits = page.data?.visits ?? [];
  const groups = new Map<string, Visit[]>();
  for (const visit of visits) {
    const day = visit.date || "";
    const group = groups.get(day);
    if (group) group.push(visit);
    else groups.set(day, [visit]);
  }
  const pageNumber = offset / ADMIN_PAGE_SIZE + 1;
  return <section className="sport-visits-workspace" aria-labelledby="sport-visits-title">
    <header className="sport-visits-heading"><div><h1 id="sport-visits-title" className="adm-h">Посещения</h1>
      <p className="admin-hint">Журнал визитов, отмеченных в расписании</p></div></header>
    <div className="sport-visits-periods" role="group" aria-label="Период журнала">
      {([["month", "С начала месяца"], ["today", "Сегодня"], ["7days", "Последние 7 дней"]] as const).map(([value, label]) =>
        <button key={value} type="button" className={activePeriod === value ? "on" : ""} aria-pressed={activePeriod === value} onClick={() => selectPeriod(value)}>{label}</button>)}
    </div>
    <div className="sport-visits-filters" aria-label="Фильтры посещений">
      <div className="sport-visits-date-field"><span>С</span><RumiDatePicker label="С" value={filters.start} displayValue={filters.start.split("-").reverse().join(".")} onChange={date => update("start", date)} /></div>
      <div className="sport-visits-date-field"><span>По</span><RumiDatePicker label="По" value={filters.end} displayValue={filters.end.split("-").reverse().join(".")} onChange={date => update("end", date)} /></div>
      <label>ФИО<input type="search" value={filters.name} maxLength={100} autoComplete="off" onChange={event => update("name", event.target.value)} /></label>
      <div className="sport-visits-gym-field">
        <span id={`${gymPickerId}-label`}>Зал</span>
        <div className="sport-visits-gym-picker" ref={gymPickerRef}>
          <button ref={gymButtonRef} type="button" className="sport-visits-gym-trigger" role="combobox"
            aria-labelledby={`${gymPickerId}-label ${gymPickerId}-value`} aria-expanded={gymMenuOpen} aria-haspopup="listbox"
            aria-controls={gymListboxId} aria-activedescendant={gymMenuOpen ? `${gymPickerId}-option-${activeGymOption}` : undefined}
            onClick={() => gymMenuOpen ? setGymMenuOpen(false) : openGymMenu()} onKeyDown={onGymKeyDown}>
            <span id={`${gymPickerId}-value`}>{gymOptions[selectedGymOption]?.label ?? "Все залы"}</span><span className="sport-visits-gym-chevron" aria-hidden="true">⌄</span>
          </button>
          <div id={gymListboxId} className="sport-visits-gym-list" role="listbox" aria-labelledby={`${gymPickerId}-label`} hidden={!gymMenuOpen}>
            {gymOptions.map((option, index) => <div key={option.value || "all"} id={`${gymPickerId}-option-${index}`} className="sport-visits-gym-option"
              role="option" aria-selected={filters.gym === option.value} data-active={activeGymOption === index ? "true" : undefined}
              onMouseDown={event => event.preventDefault()} onClick={() => chooseGym(index)}>
              <span>{option.label}</span>{filters.gym === option.value && <span aria-hidden="true">✓</span>}
            </div>)}
          </div>
        </div>
      </div>
      <label>Тренер<input type="search" value={filters.coach} maxLength={160} autoComplete="off" onChange={event => update("coach", event.target.value)} /></label>
      <button type="button" className="admin-secondary" onClick={clear}>Очистить</button>
    </div>
    <div className={`sport-visits-body${selectedVisit ? " has-inspector" : ""}`}>
      <div className="sport-visits-results" hidden={Boolean(selectedVisit && smallScreen)}>
        {invalidRange ? <p className="admin-data-message" role="alert">Начало периода не может быть позже его окончания. Проверьте даты.</p>
          : page.error ? <div className="admin-data-message" role="alert">{page.error} <button type="button" className="admin-text-button" onClick={page.retry}>Повторить</button></div>
            : !page.data ? <p className="admin-data-message" role="status">Загружаем посещения…</p>
              : visits.length === 0 ? <p className="admin-data-message">За выбранный период отмеченных посещений нет.</p>
                : <div className="sport-visits-groups">{[...groups.entries()].map(([day, rows]) => <section className="sport-visits-day" key={day || "unknown"} aria-label={day ? `Посещения за ${shortDate(day)}` : "Посещения без даты"}>
                  <h2>{day ? calendarDate(day).toLocaleDateString("ru-RU", { weekday: "long", day: "numeric", month: "long", year: "numeric" }) : "Дата не указана"}</h2>
                  <div className="sport-visits-list">{rows.map(visit => <button key={visit.id} type="button" className="sport-visit-row"
                    aria-label={`Открыть посещение: ${visit.name || "Имя не указано"}, ${visit.date ? shortDate(visit.date) : "дата не указана"}, ${visit.time || "время не указано"}`}
                    onClick={event => openVisit(visit, event.currentTarget)}>
                    <strong>{visit.name || "Имя не указано"}</strong><time>{visit.time || "Время не указано"}</time>
                    <span>{visit.gym || "Зал не указан"}</span><span>{visit.coach || "Тренер не указан"}</span>
                  </button>)}</div>
                </section>)}</div>}
        {!invalidRange && page.data && (offset > 0 || page.data.has_more) && <nav className="admin-pagination sport-visits-pagination" aria-label="Страницы журнала посещений">
          <button type="button" className="admin-secondary" disabled={!offset} onClick={() => setOffset(Math.max(0, offset - ADMIN_PAGE_SIZE))}>Назад</button>
          <span>Страница {pageNumber}</span>
          <button type="button" className="admin-secondary" disabled={!page.data.has_more} onClick={() => setOffset(offset + ADMIN_PAGE_SIZE)}>Далее</button>
        </nav>}
      </div>
      {selectedVisit && <aside ref={inspectorRef} className={`sport-visits-inspector${smallScreen ? " is-mobile" : ""}`}
        aria-labelledby={`${gymPickerId}-visit-title`} role={smallScreen ? "dialog" : undefined} aria-modal={smallScreen ? true : undefined}
        onKeyDown={onInspectorKeyDown}>
        <header><button type="button" className="admin-text-button" onClick={closeVisit}>← К журналу</button>
          {!smallScreen && <button type="button" className="admin-secondary" aria-label="Закрыть карточку посещения" onClick={closeVisit}>Закрыть</button>}</header>
        <div className="sport-visits-inspector-body">
          <h2 ref={inspectorTitleRef} id={`${gymPickerId}-visit-title`} tabIndex={-1}>Посещение</h2>
          <dl>
            <div><dt>Спортсмен</dt><dd>{selectedVisit.name || "Имя не указано"}</dd></div>
            <div><dt>Дата</dt><dd>{selectedVisit.date ? calendarDate(selectedVisit.date).toLocaleDateString("ru-RU", { weekday: "long", day: "numeric", month: "long", year: "numeric" }) : "Дата не указана"}</dd></div>
            <div><dt>Время</dt><dd>{selectedVisit.time || "Время не указано"}</dd></div>
            <div><dt>Зал</dt><dd>{selectedVisit.gym || "Зал не указан"}</dd></div>
            <div><dt>Тренер</dt><dd>{selectedVisit.coach || "Тренер не указан"}</dd></div>
          </dl>
          <p className="admin-hint">Отметки посещаемости доступны в «Расписании».</p>
        </div>
      </aside>}
    </div>
  </section>;
}

export default function AdminClients({ slug, current, gyms, initialClient, initialCohort, trackAttendance, workspace, isActive, onPayment, onBookingPayment }: {
  initialCohort?: string; trackAttendance: boolean; workspace: boolean; isActive: boolean; slug: string; current: string; gyms: { id: string; address: string }[]; initialClient?: SportClientSelection;
  onPayment?: (client: SportClientSelection) => void; onBookingPayment?: (booking: ClientBooking) => void;
}) {
  const redesigned = workspace && slug === "sparta";
  const [month, setMonth] = useState(`${current.slice(0, 7)}-01`);
  const [day, setDay] = useState("");
  const [search, setSearch] = useState("");
  const [client, setClient] = useState<SportClientSelection | null>(initialClient ?? null);
  const selectedClient = client && typeof (client as Partial<ClientListSelection>).visits === "number"
    ? client as ClientListSelection : null;
  const [clientMobile, setClientMobile] = useState(() => window.matchMedia("(max-width: 700px)").matches);
  const [offset, setOffset] = useState(0);
  const [historyPage, setHistoryPage] = useState(1);
  const pagination = `offset=${offset}&limit=${ADMIN_PAGE_SIZE}`;
  const [cohort, setCohort] = useState<string>(() => redesigned
    ? clientCohortFromLocation() ?? (initialCohort === "active" || initialCohort === "trial" || initialCohort === "all" ? initialCohort : "all")
    : initialCohort || (slug === "sparta" ? "active" : "all"));
  const changeCohort = (next: string) => {
    setCohort(next);
    setOffset(0);
    if (!redesigned) return;
    const params = new URLSearchParams(location.search);
    params.set("section", "clients");
    params.set("cohort", next);
    window.history.replaceState(window.history.state, "", `${location.pathname}?${params}`);
  };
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
  const clientRoutePushed = useRef(false);
  const returnToList = useRef<{ scrollY: number; focus: HTMLElement | null; rowKey?: string }>();
  const detailCloseButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const media = window.matchMedia("(max-width: 700px)");
    const update = () => setClientMobile(media.matches);
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  const writeClientRoute = (selection: SportClientSelection, push: boolean) => {
    if (!redesigned) return;
    const params = new URLSearchParams(location.search);
    params.set("section", "clients");
    params.delete("client");
    params.delete("legacy");
    params.set(selection.participantId ? "client" : "legacy", String(selection.participantId ?? selection.id));
    const url = `${location.pathname}?${params}`;
    if (push) window.history.pushState(null, "", url);
    else window.history.replaceState(null, "", url);
  };
  const restoreList = () => {
    const saved = returnToList.current;
    requestAnimationFrame(() => requestAnimationFrame(() => {
      if (saved?.scrollY != null) window.scrollTo({ top: saved.scrollY });
      const row = saved?.rowKey
        ? Array.from(document.querySelectorAll<HTMLElement>("[data-client-row-key]")).find((item) => item.dataset.clientRowKey === saved.rowKey)
        : undefined;
      const focus = row ?? (saved?.focus?.isConnected && !saved.focus.closest("[inert]") ? saved.focus : null);
      if (focus?.isConnected) focus.focus({ preventScroll: true });
      else document.querySelector<HTMLElement>('[aria-label="Поиск клиентов"]')?.focus({ preventScroll: true });
    }));
  };
  const openClient = (selection: SportClientSelection, row?: Client) => {
    const focused = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    returnToList.current = {
      scrollY: window.scrollY,
      focus: focused,
      rowKey: focused?.dataset.clientRowKey ?? (row ? `${row.participant_id === null ? "legacy" : "participant"}-${row.id}` : undefined),
    };
    clientRoutePushed.current = redesigned;
    writeClientRoute(selection, true);
    setClient(row ? { ...selection, ...row } : selection);
    setHistoryPage(1);
  };
  const closeClient = () => {
    if (redesigned && clientRoutePushed.current) {
      window.history.back();
      return;
    }
    setClient(null);
    clientRoutePushed.current = false;
    if (redesigned) {
      const params = new URLSearchParams(location.search);
      params.delete("client"); params.delete("legacy");
      params.set("section", "clients");
      window.history.replaceState(null, "", `${location.pathname}?${params}`);
      restoreList();
    }
  };
  useEffect(() => {
    if (!redesigned) return;
    const initial = initialClient ?? clientFromLocation();
    if (!initial) return;
    setClient((previous) => previous ?? initial);
    clientRoutePushed.current = Boolean(initialClient);
    writeClientRoute(initial, false);
  }, [redesigned, slug, initialClient?.id, initialClient?.participantId]);
  useEffect(() => {
    if (!redesigned) return;
    const syncClientRoute = () => {
      const fromRoute = clientFromLocation();
      clientRoutePushed.current = false;
      setClient(fromRoute);
      if (!fromRoute && new URLSearchParams(location.search).get("section") === "clients") {
        restoreList();
      }
    };
    window.addEventListener("popstate", syncClientRoute);
    return () => window.removeEventListener("popstate", syncClientRoute);
  }, [redesigned, slug]);
  useEffect(() => {
    if (!client || !redesigned || !isActive) return;
    detailCloseButton.current?.focus();
    if (clientMobile) {
      const previousOverflow = document.body.style.overflow;
      document.body.style.overflow = "hidden";
      return () => { document.body.style.overflow = previousOverflow; };
    }
  }, [client, redesigned, isActive, clientMobile]);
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
      {redesigned ? <BookingFilterSelect label="Список клиентов" value={cohort} options={[
        { value: "active", label: "Активные абонементы" }, { value: "trial", label: "Посетили пробное" }, { value: "all", label: "Все клиенты" },
      ]} onChange={changeCohort} /> : <label>Список клиентов<select value={cohort} onChange={event => changeCohort(event.target.value)}>
        <option value="active">Активные абонементы</option><option value="trial">Посетили пробное</option><option value="all">Все клиенты</option>
      </select></label>}
      {cohort === "active" && <label>Месяц<input type="month" value={clientMonth} onChange={event => { setClientMonth(event.target.value || current.slice(0, 7)); setOffset(0); }} /></label>}
      {cohort === "active" && <>
        <label>Возраст<input type="number" min="5" max="120" value={cohortAge} onChange={e => { setCohortAge(e.target.value); setOffset(0); }}/></label>
        {redesigned ? <BookingFilterSelect label="Зал" value={cohortGym} options={[
          { value: "", label: "Все залы" }, ...gyms.map(gym => ({ value: gym.address, label: gym.address })),
        ]} onChange={value => { setCohortGym(value); setOffset(0); }} />
          : <label>Зал<select value={cohortGym} onChange={e => { setCohortGym(e.target.value); setOffset(0); }}><option value="">Все залы</option>{gyms.map(g => <option key={g.id}>{g.address}</option>)}</select></label>}
        <label>Тренер<input value={cohortCoach} onChange={e => { setCohortCoach(e.target.value); setOffset(0); }}/></label></>}
      {redesigned ? <ClientsReportLinks slug={slug} filters={clientFilters} /> : <ReportLinks slug={slug} path="/manage/clients" filters={clientFilters} />}
    </div>}
    {!selection && slug !== "sparta" && <ReportLinks slug={slug} path="/manage/clients" filters={clientFilters} />}
    <ManualClient slug={slug} onOpen={(id, name, phone) => { clients.retry(); openClient({ id, name, participantId: id, phone }); }} />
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
      {active.data?.members.map((member) => <p key={member.id}><button className="admin-text-button" onClick={() => openClient({ id: member.id, name: member.name, participantId: member.id, phone: member.phone })}>{member.name}</button> · {member.phone}{member.representative && member.representative !== member.name ? ` · ${member.representative}` : ""}</p>)}
      {active.data?.total === 0 && <p>На эту дату нет активных участников.</p>}
      {active.data && <AdminPagination page={activePage} total={active.data.total} onChange={setActivePage} />}
    </details>}
    <div className={`admin-clients-layout${redesigned ? " admin-client-workspace" : ""}`} style={slug !== "sparta" && !trackAttendance ? { gridTemplateColumns: "1fr" } : undefined}>
      {trackAttendance && slug !== "sparta" && <div className="admin-calendar-pane">
        <Calendar current={current} month={month} day={day} counts={calendar.data?.counts ?? {}}
          changeMonth={setMonth} selectDay={selectDay} />
        {calendar.error && <DataMessage error={calendar.error} retry={calendar.retry} />}
      </div>}
      <section className="admin-data-panel admin-client-list" aria-label={day ? "Посещения за день" : "Список клиентов"} inert={redesigned && Boolean(client) && clientMobile}>
        <div className="admin-data-head">
          {day && <button className="admin-text-button" onClick={() => { setDay(""); setOffset(0); }}><span aria-hidden="true">← </span>К полному списку клиентов</button>}
          <h2 className="adm-sub">{day ? `Посещения ${shortDate(day)}` : redesigned ? "Спортсмены" : "Все клиенты"}</h2>
          {!day && <input className="record-search" type="search" aria-label="Поиск клиентов" placeholder="Имя или телефон"
            maxLength={160} value={search} onChange={(event) => { setSearch(event.target.value); setOffset(0); }} />}
        </div>
        {client && !redesigned && <AdminDialog title={client.name} onClose={closeClient}>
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
            ? <VisitTable visits={visits.data.visits} selectClient={(id, name) => openClient({ id, name, participantId: id })} />
            : <p className="admin-data-message">Отмеченных посещений пока нет.</p>}
          <Pagination offset={offset} more={visits.data?.has_more} onChange={setOffset} />
        </> : <>
          {!clients.data ? <DataMessage error={clients.error} retry={clients.retry} /> : clients.data.clients.length > 0
            ? <div className="admin-table-scroll"><table className="admin-data-table admin-directory-table">
              <thead>{redesigned ? <tr><th scope="col">Спортсмен</th><th scope="col">Зал</th><th scope="col">Абонемент</th><th scope="col">Оплата периода</th></tr>
                : <tr><th scope="col">Клиент</th><th scope="col">Телефон</th><th scope="col">Заявка</th><th scope="col">Зал</th><th scope="col">Абонемент</th><th scope="col">Оплата периода</th>{trackAttendance && <th scope="col">Визиты</th>}</tr>}</thead>
              <tbody>{clients.data.clients.map((row) => <tr key={`${row.participant_id === null ? "legacy" : "participant"}:${row.id}`}>
                {redesigned ? <>
                  <td><button type="button" className="admin-text-button" data-client-row-key={`${row.participant_id === null ? "legacy" : "participant"}-${row.id}`} onClick={() => openClient({ id: row.id, name: row.name, participantId: row.participant_id ?? undefined, phone: row.phone }, row)}>{row.name}</button>
                    {row.participant === "child" && <small>Ребёнок</small>}</td>
                  <td>{row.gym || "—"}</td><td>{row.active ? "Действует" : "Нет активного"}</td>
                  <td>{row.payment_status ? paymentLabels[row.payment_status] : row.payment_status === null ? "Нет доступа" : "—"}</td>
                </> : <>
                  <td><button className="admin-text-button" onClick={() => openClient({ id: row.id, name: row.name, participantId: row.participant_id ?? undefined, phone: row.phone }, row)}>{row.name}</button>
                    {row.participant === "child" && <small>Контакт: {row.contact}</small>}</td>
                  <td><a href={`tel:${row.phone}`}>{row.phone}</a></td><td>{row.booking_status ? bookingLabels[row.booking_status] || row.booking_status : "—"}</td>
                  <td>{row.gym || "—"}</td><td>{row.active ? "Активен" : "—"}</td><td>{row.payment_status ? paymentLabels[row.payment_status] : "—"}</td>
                  {trackAttendance && <td>{row.visits}{row.last_visit && <small>{shortDate(row.last_visit)}</small>}</td>}
                </>}
              </tr>)}</tbody>
            </table></div>
            : <p className="admin-data-message">{search ? "По этому запросу клиентов нет." : "Клиентов пока нет."}</p>}
          <Pagination offset={offset} more={clients.data?.has_more} onChange={setOffset} />
        </>}
      </section>
      {client && redesigned && <aside className="admin-client-detail" aria-labelledby="admin-client-detail-title" role={clientMobile ? "dialog" : "complementary"} aria-modal={clientMobile || undefined}
        onKeyDown={(event) => {
          if (event.key === "Escape") { event.preventDefault(); closeClient(); return; }
          if (event.key !== "Tab" || !clientMobile) return;
          const focusable = event.currentTarget.querySelectorAll<HTMLElement>('a[href],button:not(:disabled),input:not(:disabled),select:not(:disabled),textarea:not(:disabled),[tabindex]:not([tabindex="-1"])');
          const first = focusable[0]; const last = focusable[focusable.length - 1];
          if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
          else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
        }}>
        <header className="admin-client-detail-head">
          <div><p className="admin-client-detail-kicker">Карточка участника</p><h2 id="admin-client-detail-title" className="adm-sub">{client.name}</h2></div>
          <button ref={detailCloseButton} className="admin-secondary" type="button" onClick={closeClient}><span aria-hidden="true">← </span>Назад</button>
        </header>
        <dl className="admin-client-summary">
          {client.phone && <div><dt>Телефон</dt><dd><a href={`tel:${client.phone}`}>{client.phone}</a></dd></div>}
          {selectedClient?.contact && selectedClient.contact !== client.name && <div><dt>Родитель / представитель</dt><dd>{selectedClient.contact}</dd></div>}
          {selectedClient?.booking_status && <div><dt>Статус заявки</dt><dd>{bookingLabels[selectedClient.booking_status] || selectedClient.booking_status}</dd></div>}
          {selectedClient && <div><dt>Визиты</dt><dd>{selectedClient.visits}{selectedClient.last_visit && ` · последний ${shortDate(selectedClient.last_visit)}`}</dd></div>}
          {selectedClient?.gym && <div><dt>Зал</dt><dd>{selectedClient.gym}</dd></div>}
          {selectedClient && <div><dt>Абонемент</dt><dd>{selectedClient.active ? "Действует" : "Нет активного"}</dd></div>}
          {selectedClient && <div><dt>Оплата периода</dt><dd>{selectedClient.payment_status ? paymentLabels[selectedClient.payment_status] : selectedClient.payment_status === null ? "Нет доступа" : "—"}</dd></div>}
        </dl>
        {client.participantId && onPayment && <button className="admin-secondary admin-client-invoice" type="button" onClick={() => onPayment(client)}>Выставить счёт или внести оплату</button>}
        {client.participantId && <ClientCard key={client.participantId} slug={slug} participantId={client.participantId} useSharedDatePicker={redesigned} onProfileSaved={(name) => {
          setClient((previous) => previous ? { ...previous, name } : previous);
          clients.retry();
          visits.retry();
        }} />}
        {!client.participantId && <section className="admin-editor" aria-label="Карточка legacy-клиента">
          {client.phone && <p><a href={`tel:${client.phone}`}>{client.phone}</a></p>}
          {selectedClient?.contact && <p>Контакт: {selectedClient.contact}</p>}
          <p>Старый клиент без профиля участника</p>
        </section>}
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
      </aside>}
    </div>
  </section>;
}
