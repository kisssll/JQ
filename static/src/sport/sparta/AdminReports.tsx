import { useEffect, useState } from "react";
import type { Coach, Discipline, Gym } from "./App";
import { sportRequest } from "./admin-api";

type PaymentReport = {
  total: number;
  summary: { received: number; pending: number; overdue: number; paidForMonth: number };
  assigned: PaymentReport["summary"];
  unassigned: PaymentReport["summary"];
  payments: { id: string; name: string; plan: string; amount: number; month: string; status: string; paidAt: string; gym: string | null }[];
};

type AttendanceReport = {
  total: number;
  summary: { came: number; no_show: number; cancelled: number; unmarked: number };
  visits: { id: number; name: string; date: string; time: string; gym: string; discipline: string; coach: string; status: string; cancelledBy: string | null }[];
};

type TrialReport = { signed: number; visited: number; converted: number; start: string; end: string; conversionDays: number };
type MembershipStatus = "active" | "soon" | "expired" | "renewed";
type MembershipReport = {
  total: number; summary: Record<MembershipStatus, number>;
  paidByMonth: { month: string; amount: number }[];
  memberships: { id: number; name: string; plan: string; startsOn: string; endsOn: string | null; paymentStatus: string; gym: string | null }[];
};
type Report = PaymentReport | AttendanceReport | TrialReport | MembershipReport;

const membershipLabels: Record<MembershipStatus, string> = {
  active: "Действующие", soon: "Заканчиваются за 7 дней", expired: "Истекли в периоде", renewed: "Продлены в периоде",
};

const money = (value: number) => `${value.toLocaleString("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ₽`;

export default function AdminReports({ slug, gyms, coaches, disciplines, current, finances, attendance, initialKind }: {
  slug: string; gyms: Gym[]; coaches: Coach[]; disciplines: Discipline[]; current: string;
  finances: boolean; attendance: boolean; initialKind?: "payments" | "attendance" | "trials" | "memberships";
}) {
  const [kind, setKind] = useState(initialKind ?? (finances ? "payments" : "attendance"));
  const [period, setPeriod] = useState({ start: `${current.slice(0, 7)}-01`, end: current, gym: "", discipline: "", coach_id: "" });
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
  const path = `/manage/reports/${kind}?${params}`;
  useEffect(() => {
    const controller = new AbortController();
    setData(undefined);
    setError("");
    sportRequest<Report>(slug, `${path}&page=${page}`, { signal: controller.signal })
      .then((result) => { if (!controller.signal.aborted) setData(result); })
      .catch((reason) => { if (!controller.signal.aborted) setError(reason.message); });
    return () => controller.abort();
  }, [page, path, slug]);

  return <section>
    <h1 className="adm-h">Отчёты</h1>
    <label>Отчёт<select value={kind} onChange={(event) => { setPage(1); setKind(event.target.value as typeof kind); }}>
      {finances && <option value="payments">Оплаты</option>}
      {attendance && <option value="attendance">Посещаемость</option>}
      {attendance && finances && <option value="trials">Пробные тренировки</option>}
      {finances && <option value="memberships">Абонементы</option>}
    </select></label>
    <form className="filters" onSubmit={(event) => {
      event.preventDefault();
      const fields = new FormData(event.currentTarget);
      setPage(1);
      setPeriod({
        start: String(fields.get("start")), end: String(fields.get("end")), gym: String(fields.get("gym")),
        discipline: String(fields.get("discipline") ?? ""), coach_id: String(fields.get("coach_id") ?? ""),
      });
    }}>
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
      <a href={`/api/v1/sport/organizations/${encodeURIComponent(slug)}${path}&format=csv`}>Скачать CSV</a>
      {[{ name: period.gym || "Оплаты по залам", amounts: data.assigned }, { name: "Оплаты без привязки к залу", amounts: data.unassigned }].map(({ name, amounts }) => <div key={name}>
        <h2 className="adm-sub">{name}</h2>
        <dl>
          <div><dt>Поступило за период</dt><dd>{money(amounts.received)}</dd></div>
          <div><dt>Ожидается за месяцы периода</dt><dd>{money(amounts.pending)}</dd></div>
          <div><dt>Из них просрочено</dt><dd>{money(amounts.overdue)}</dd></div>
          <div><dt>Оплачено за абонементы месяцев периода</dt><dd>{money(amounts.paidForMonth)}</dd></div>
        </dl>
      </div>)}
      {data.payments.map((payment) => <p key={payment.id}>
        {payment.name} · {payment.plan} · {payment.month} · {money(payment.amount)} · {payment.paidAt || "Ожидается"} · {payment.gym || "Зал не привязан"}
      </p>)}
    </>}
    {data && "visits" in data && <>
      <dl>
        <div><dt>Записи</dt><dd>{data.total}</dd></div>
        <div><dt>Посещения</dt><dd>{data.summary.came}</dd></div>
        <div><dt>Неявки</dt><dd>{data.summary.no_show}</dd></div>
        <div><dt>Отмены</dt><dd>{data.summary.cancelled}</dd></div>
        <div><dt>Ещё не отмечено</dt><dd>{data.summary.unmarked}</dd></div>
      </dl>
      {data.visits.map((visit) => <p key={visit.id}>
        {[visit.date, visit.time, visit.name, visit.gym, visit.coach, visit.discipline].filter(Boolean).join(" · ")} · {
          visit.status === "came" ? "Пришёл" : visit.status === "no_show" ? "Не пришёл" : visit.status === "cancelled" ?
            (visit.cancelledBy === "club" ? "Отменено клубом" : visit.cancelledBy === "client" ? "Отменено клиентом" : "Отменено") : "Ещё не отмечено"}
      </p>)}
    </>}
    {data && "signed" in data && <>
      <p>Заявки с {data.start} по {data.end}. Покупка учитывается в течение {data.conversionDays} дней после визита.</p>
      <dl>
        <div><dt>Записался</dt><dd>{data.signed}</dd></div>
        <div><dt>Пришёл</dt><dd>{data.visited}</dd></div>
        <div><dt>Купил абонемент</dt><dd>{data.converted}</dd></div>
      </dl>
    </>}
    {data && "memberships" in data && <>
      {!!data.paidByMonth.length && <dl>
        {data.paidByMonth.map(({ month, amount }) => <div key={month}>
          <dt>Оплачено за {new Date(`${month}-01T12:00:00`).toLocaleDateString("ru-RU", { month: "long", year: "numeric" })}</dt>
          <dd>{money(amount)}</dd>
        </div>)}
      </dl>}
      <p>Действие абонементов проверяется на последний день периода.</p>
      <div className="seg">{(Object.entries(membershipLabels) as [MembershipStatus, string][]).map(([status, label]) =>
        <button type="button" key={status} aria-pressed={membershipStatus === status} onClick={() => {
          setMembershipStatus(status); setPage(1);
        }}>{label} · {data.summary[status]}</button>)}</div>
      {data.memberships.map((item) => <p key={item.id}>
        {item.name} · {item.plan} · {item.startsOn} — {item.endsOn || "Не указана"} · {item.paymentStatus === "paid" ? "Оплачено" : "Ожидается оплата"}
        {item.gym && ` · ${item.gym}`}
      </p>)}
    </>}
    {data && "total" in data && data.total === 0 && <p>За этот период записей нет.</p>}
    {data && "total" in data && data.total > 30 && <div className="calendar-controls">
      <button type="button" disabled={page === 1} onClick={() => setPage((value) => value - 1)}>Назад</button>
      <span>Страница {page} из {Math.ceil(data.total / 30)}</span>
      <button type="button" disabled={page * 30 >= data.total} onClick={() => setPage((value) => value + 1)}>Далее</button>
    </div>}
  </section>;
}
