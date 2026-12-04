import { useEffect, useState } from "react";
import AdminPagination from "./AdminPagination";
import type { Coach, Discipline, Gym } from "./App";
import type { SportClientSelection } from "./AdminClients";
import { sportRequest } from "./admin-api";

type PaymentReport = {
  total: number;
  summary: { received: number; pending: number; overdue: number; paidForMonth: number };
  assigned: PaymentReport["summary"];
  unassigned: PaymentReport["summary"];
  breakdown: ({ gym: string | null; coach: string | null } & PaymentReport["summary"])[];
  comparison: { start: string; end: string; received: number } | null;
  payments: { id: string; name: string; plan: string; amount: number; month: string; status: string; paidAt: string; gym: string | null; coach?: string | null; buyerName?: string; paidOn?: string; parts?: { month: string }[] }[];
};

type AttendanceReport = {
  total: number;
  summary: { came: number; no_show: number; cancelled: number; unmarked: number };
  visits: { id: number; name: string; date: string; time: string; gym: string; discipline: string; coach: string; status: string; cancelledBy: string | null }[];
};

type TrialReport = { signed: number; visited: number; converted: number; start: string; end: string; conversionDays: number; provisional: boolean };
type TrialFollowups = {
  total: number;
  followups: { id: number; name: string; visited_on: string; next_on: string | null; responsible: string | null }[];
};
type MembershipStatus = "active" | "pending" | "unregistered" | "soon" | "expired" | "renewed";
type MembershipReport = {
  total: number; asOf: string; summary: Record<MembershipStatus, number>;
  paidByMonth: { month: string; amount: number }[];
  memberships: { id: number; participantId: number; name: string; plan: string; startsOn: string; endsOn: string | null; paymentStatus: "paid" | "pending" | null; gym: string | null }[];
};
type Report = PaymentReport | AttendanceReport | TrialReport | TrialFollowups | MembershipReport;

const membershipLabels: Record<MembershipStatus, string> = {
  active: "Активные", pending: "Ожидают оплаты", unregistered: "Оплата не зарегистрирована",
  soon: "Заканчиваются за 7 дней", expired: "Истекли в периоде", renewed: "Продлены в периоде",
};

const money = (value: number) => `${value.toLocaleString("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ₽`;
const percentage = (part: number, total: number) => total ? `${Math.round(100 * part / total)}%` : "—";
const shiftDay = (day: string, delta: number) => new Date(Date.parse(day) + delta * 86_400_000).toISOString().slice(0, 10);

export default function AdminReports({ slug, gyms, coaches, disciplines, current, finances, attendance, initialKind, onClient }: {
  slug: string; gyms: Gym[]; coaches: Coach[]; disciplines: Discipline[]; current: string;
  finances: boolean; attendance: boolean; initialKind?: "payments" | "attendance" | "trials" | "memberships" | "trial-followups";
  onClient?: (client: SportClientSelection) => void;
}) {
  const [kind, setKind] = useState<NonNullable<typeof initialKind> | "membership_sales">(initialKind ?? (finances ? "payments" : "attendance"));
  const [period, setPeriod] = useState({
    start: initialKind === "trial-followups" ? shiftDay(current, -29) : `${current.slice(0, 7)}-01`,
    end: current, gym: "", discipline: "", coach_id: "",
  });
  const [page, setPage] = useState(1);
  const [data, setData] = useState<Report>();
  const [membershipStatus, setMembershipStatus] = useState<MembershipStatus>(initialKind === "memberships" ? "soon" : "active");
  const [error, setError] = useState("");
  const params = new URLSearchParams({ start: period.start, end: period.end, gym: period.gym });
  if (kind === "attendance") {
    if (period.discipline) params.set("discipline", period.discipline);
    if (period.coach_id) params.set("coach_id", period.coach_id);
  }
  if (kind === "memberships") params.set("status", membershipStatus);
  if (kind === "membership_sales") params.set("scope", "membership_sales");
  const path = `/manage/reports/${kind === "membership_sales" ? "payments" : kind}?${params}`;
  useEffect(() => {
    const controller = new AbortController();
    setData(undefined);
    setError("");
    sportRequest<Report>(slug, `${path}&page=${page}`, { signal: controller.signal })
      .then((result) => { if (!controller.signal.aborted) setData(result); })
      .catch((reason) => { if (!controller.signal.aborted) setError(reason.message); });
    return () => controller.abort();
  }, [page, path, slug]);

  return <section className="admin-reports">
    <header className="adm-top">
      <div><h1 className="adm-h">Аналитика</h1><p className="admin-hint">Данные по доходам, занятиям и клиентам.</p></div>
      {data && "payments" in data && (kind === "membership_sales"
        ? <a className="admin-secondary" href={`/api/v1/sport/organizations/${encodeURIComponent(slug)}${path}&format=xlsx`}>Скачать Excel</a>
        : <a className="admin-secondary" href={`/api/v1/sport/organizations/${encodeURIComponent(slug)}${path}&format=csv`}>Скачать CSV</a>)}
    </header>
    <form className="admin-editor admin-editor-grid admin-report-filters" onSubmit={(event) => {
      event.preventDefault();
      const fields = new FormData(event.currentTarget);
      setPage(1);
      setPeriod({
        start: String(fields.get("start")), end: String(fields.get("end")), gym: String(fields.get("gym")),
        discipline: String(fields.get("discipline") ?? ""), coach_id: String(fields.get("coach_id") ?? ""),
      });
    }}>
      <label>Отчёт<select value={kind} onChange={(event) => { setPage(1); setKind(event.target.value as typeof kind); }}>
        {finances && <option value="payments">Оплаты</option>}
        {attendance && <option value="attendance">Посещаемость</option>}
        {attendance && finances && <option value="trials">Пробные тренировки</option>}
        {attendance && finances && <option value="trial-followups">Пробные без покупки</option>}
        {finances && <option value="memberships">Абонементы</option>}
        {finances && <option value="membership_sales">Продажи абонементов</option>}
      </select></label>
      <label>С <input type="date" name="start" defaultValue={period.start} required /></label>
      <label>По <input type="date" name="end" defaultValue={period.end} required /></label>
      <label>Зал<select name="gym" defaultValue={period.gym}><option value="">Все залы</option>
        {gyms.map((gym) => <option key={gym.id} value={gym.address}>{gym.name}</option>)}
      </select></label>
      {kind === "attendance" && <>
        <label>Тренер<select name="coach_id" defaultValue={period.coach_id}><option value="">Все тренеры</option>
          {coaches.map((coach) => <option key={coach.id} value={coach.id}>{coach.name}</option>)}
        </select></label>
        <label>Направление<select name="discipline" defaultValue={period.discipline}><option value="">Все направления</option>
          {disciplines.map((discipline) => <option key={discipline.key}>{discipline.name}</option>)}
        </select></label>
      </>}
      <button className="admin-secondary">Применить</button>
    </form>
    {error && <p role="alert">{error}</p>}
    {!data && !error && <p role="status">Загружаем отчёт…</p>}
    {data && "payments" in data && <>
      {kind === "membership_sales" ? <>
        <p>Покупок за период: {data.total}</p>
        {!data.total && <p>За выбранный период оплаченных абонементов нет.</p>}
      </> : <>
      {data.comparison && <dl className="kpis kpis-3 admin-report-comparison" aria-label="Динамика поступлений">
        <div className="kpi"><dt>Поступило за период</dt><dd>{money(data.summary.received)}</dd><small>Выбранный период</small></div>
        <div className="kpi"><dt>Предыдущий период</dt><dd>{money(data.comparison.received)}</dd><small>{data.comparison.start} — {data.comparison.end}</small></div>
        <div className="kpi"><dt>Изменение</dt><dd>{data.summary.received > data.comparison.received ? "+" : ""}{money(data.summary.received - data.comparison.received)}</dd></div>
      </dl>}
      <div className="admin-data-panel admin-report-table">
        <table aria-label="Поступления по залам за выбранный период">
          <thead><tr><th scope="col">Зал</th><th scope="col">Тренер</th><th scope="col">Поступило</th><th scope="col">Ожидается</th><th scope="col">Просрочено</th><th scope="col">За абонементы периода</th></tr></thead>
          <tbody>{data.breakdown?.length ? data.breakdown.map((row) =>
            <tr key={JSON.stringify([row.gym, row.coach])}><th scope="row">{row.gym || "Без привязки к залу"}</th><td>{row.coach || "Не указан"}</td><td>{money(row.received)}</td><td>{money(row.pending)}</td><td>{money(row.overdue)}</td><td>{money(row.paidForMonth)}</td></tr>
          ) : <tr><td colSpan={6}>За выбранный период оплат нет.</td></tr>}</tbody>
        </table>
      </div>
      </>}
      {data.payments.length > 0 && <ul className="admin-report-list">
        {data.payments.map((payment) => <li key={payment.id}>
          <span><strong>{payment.name}</strong><small>{payment.plan} · {payment.parts?.map((part) => part.month).join(", ") || payment.month}</small>
            {kind === "membership_sales" && <small>Покупатель: {payment.buyerName || "не указан"}</small>}</span>
          <span><strong>{money(payment.amount)}</strong><small>{payment.paidOn || payment.paidAt || "Ожидается"} · {payment.gym || "Зал не привязан"} · {payment.coach || "Тренер не указан"}</small></span>
        </li>)}
      </ul>}
    </>}
    {data && "visits" in data && <>
      <dl>
        <div><dt>Записи</dt><dd>{data.total}</dd></div>
        <div><dt>Посещения</dt><dd>{data.summary.came}</dd></div>
        <div><dt>Неявки</dt><dd>{data.summary.no_show}</dd></div>
        <div><dt>Отмены</dt><dd>{data.summary.cancelled}</dd></div>
        <div><dt>Ещё не отмечено</dt><dd>{data.summary.unmarked}</dd></div>
      </dl>
      {data.visits.length > 0 && <ul className="admin-report-list">{data.visits.map((visit) => <li key={visit.id}>
        <span><strong>{visit.name}</strong><small>{[visit.date, visit.time, visit.gym, visit.coach, visit.discipline].filter(Boolean).join(" · ")}</small></span>
        <span>{
          visit.status === "came" ? "Пришёл" : visit.status === "no_show" ? "Не пришёл" : visit.status === "cancelled" ?
            (visit.cancelledBy === "club" ? "Отменено клубом" : visit.cancelledBy === "client" ? "Отменено клиентом" : "Отменено") : "Ещё не отмечено"}
        </span>
      </li>)}</ul>}
    </>}
    {data && "signed" in data && <>
      <p>Заявки с {data.start} по {data.end}. Покупка учитывается в течение {data.conversionDays} дней после визита.</p>
      {data.provisional && <p>Конверсия предварительная: у части участников ещё идёт период после визита.</p>}
      <dl>
        <div><dt>Записался</dt><dd>{data.signed}</dd></div>
        <div><dt>Пришёл</dt><dd>{data.visited} · {percentage(data.visited, data.signed)} записавшихся</dd></div>
        <div><dt>Купил абонемент</dt><dd>{data.converted} · {percentage(data.converted, data.visited)} пришедших</dd></div>
      </dl>
    </>}
    {data && "followups" in data && <>
      <p>Посетили пробное в выбранный период и пока не купили абонемент: {data.total}</p>
      <ul className="admin-report-list">{data.followups.map((item) => <li key={item.id}>
        {onClient ? <button className="admin-text-button" onClick={() => onClient({ id: item.id, participantId: item.id, name: item.name })}>{item.name}</button> : <strong>{item.name}</strong>}
        <span>Пробное {item.visited_on}
          <small>{item.next_on ? `Связаться ${item.next_on}` : "Дата контакта не назначена"}{item.responsible && ` · ${item.responsible}`}</small>
        </span>
      </li>)}</ul>
    </>}
    {data && "memberships" in data && <>
      {!!data.paidByMonth.length && <dl>
        {data.paidByMonth.map(({ month, amount }) => <div key={month}>
          <dt>Оплачено за {new Date(`${month}-01T12:00:00`).toLocaleDateString("ru-RU", { month: "long", year: "numeric" })}</dt>
          <dd>{money(amount)}</dd>
        </div>)}
      </dl>}
      <p>Дата проверки: <time dateTime={data.asOf}>{data.asOf}</time> · Абонементов в выбранной категории: {data.total}</p>
      {membershipStatus === "renewed" && <p>Продление — новый абонемент, который начался в выбранный период через 1–30 дней после окончания предыдущего абонемента того же участника.</p>}
      <div className="seg">{(Object.entries(membershipLabels) as [MembershipStatus, string][]).map(([status, label]) =>
        <button type="button" key={status} aria-pressed={membershipStatus === status} onClick={() => {
          setMembershipStatus(status); setPage(1);
        }}>{label} · {data.summary[status]}</button>)}</div>
      {data.memberships.length > 0 && <ul className="admin-report-list">
        {data.memberships.map((item) => <li key={item.id}>
          <span>{onClient ? <button className="admin-text-button" onClick={() => onClient({ id: item.participantId, participantId: item.participantId, name: item.name })}>{item.name}</button> : <strong>{item.name}</strong>}<small>{item.plan}{item.gym && ` · ${item.gym}`}</small></span>
          <span>{item.startsOn} — {item.endsOn || "Не указана"}<small>{item.paymentStatus === "paid" ? "Оплачено"
            : item.paymentStatus === null ? "Оплата не зарегистрирована"
            : item.startsOn <= data.asOf && item.endsOn && item.endsOn >= data.asOf ? "Действует, ожидает оплаты" : "Ожидает оплаты"}</small></span>
        </li>)}
      </ul>}
    </>}
    {data && "total" in data && data.total === 0 && <p>За этот период записей нет.</p>}
    {data && "total" in data && <AdminPagination page={page} total={data.total} onChange={setPage} />}
  </section>;
}
