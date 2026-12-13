import { useEffect, useState } from "react";
import AdminDialog from "./AdminDialog";
import BookingFilterSelect from "./BookingFilterSelect";
import RumiDatePicker from "./RumiDatePicker";
import { sportRequest } from "./admin-api";
import "./AdminPromotions.css";

type Offer = { id?: number; name: string; description: string; code: string | null; unit: string; value: string;
  starts: string; ends: string; state: string; status?: string; plans: string[]; variants: number[];
  total_limit: number | null; account_limit: number | null; published: boolean };

const promotionStatusOptions = [
  { value: "all", label: "Все предложения" },
  { value: "Действует", label: "Действуют" },
  { value: "Запланирована", label: "Запланированы" },
  { value: "Завершена", label: "Завершены" },
  { value: "Черновик", label: "Черновики" },
  { value: "Отключена", label: "Отключены" },
  { value: "codes", label: "Только с промокодом" },
];
const promotionUnitOptions = [
  { value: "percent", label: "Проценты" },
  { value: "rubles", label: "Рубли" },
];
const promotionStateOptions = [
  { value: "draft", label: "Черновик" },
  { value: "enabled", label: "Включена" },
  { value: "disabled", label: "Отключена" },
];

export default function AdminPromotions({ slug, current, plans, workspace = false }: { slug: string; current: string; plans: { id: string; name: string }[]; workspace?: boolean }) {
  const [offers, setOffers] = useState<Offer[]>([]);
  const [draft, setDraft] = useState<Offer>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const load = () => sportRequest<Offer[]>(slug, "/manage/promotions").then(setOffers).finally(() => setLoading(false));
  useEffect(() => { load().catch(e => setError(e.message)); }, [slug]);
  const edit = (offer: Offer) => { setError(""); setDraft(offer); };
  async function save(offer: Offer) {
    setBusy(true); setError("");
    try {
      await sportRequest(slug, "/manage/promotions" + (offer.id ? `?offer_id=${offer.id}` : ""), {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(offer),
      });
      setDraft(undefined); await load();
    } catch (e) { setError(e instanceof Error ? e.message : "Не удалось сохранить предложение"); }
    finally { setBusy(false); }
  }
  const useWorkspace = workspace && slug === "sparta";
  const visibleOffers = offers.filter(offer => {
    const matchesText = `${offer.name} ${offer.description} ${offer.code || ""}`.toLocaleLowerCase("ru").includes(query.trim().toLocaleLowerCase("ru"));
    return matchesText && (statusFilter === "all" || (statusFilter === "codes" ? Boolean(offer.code) : offer.status === statusFilter));
  });
  const statusLabel = (offer: Offer) => offer.status || (({ draft: "Черновик", enabled: "Включена", disabled: "Отключена" } as Record<string, string>)[offer.state] || offer.state);
  const displayDate = (value: string) => new Date(`${value}T12:00:00`).toLocaleDateString("ru-RU");
  const updateDraft = (field: "unit" | "state" | "starts" | "ends", value: string) => {
    setDraft(currentDraft => currentDraft ? { ...currentDraft, [field]: value } : currentDraft);
  };
  const promotionForm = (className = "admin-editor-grid", customSelects = false) => <form className={className} onSubmit={event => {
        event.preventDefault();
        const fields = new FormData(event.currentTarget);
        const val = (key: string) => String(fields.get(key) || "").trim();
        void save({ ...draft!, name: val("name"), description: val("description"), code: val("code") || null,
          unit: customSelects ? draft!.unit : val("unit"), value: val("value"), starts: customSelects ? draft!.starts : val("starts"), ends: customSelects ? draft!.ends : val("ends"), state: customSelects ? draft!.state : val("state"),
          plans: fields.getAll("plans").map(String), variants: fields.getAll("variants").map(Number),
          total_limit: Number(val("total_limit")) || null, account_limit: Number(val("account_limit")) || null, published: fields.has("published") });
      }}>
        <label>Название<input required maxLength={120} name="name" defaultValue={draft?.name}/></label>
        <label>Описание<input maxLength={500} name="description" defaultValue={draft?.description}/></label>
        <label>Промокод (пусто для автоматической акции)<input name="code" maxLength={64} defaultValue={draft?.code || ""}/></label>
        <label>Скидка<input name="value" type="number" step=".01" min=".01" required defaultValue={draft?.value}/></label>
        {customSelects ? <BookingFilterSelect label="Единица" value={draft?.unit ?? "percent"} options={promotionUnitOptions} onChange={value => updateDraft("unit", value)} /> :
          <label>Единица<select name="unit" defaultValue={draft?.unit}><option value="percent">Проценты</option><option value="rubles">Рубли</option></select></label>}
        {customSelects ? <>
          <div className="sport-promotion-date-field"><span>Начало</span><RumiDatePicker label="Начало" value={draft?.starts ?? current} onChange={value => updateDraft("starts", value)} /></div>
          <div className="sport-promotion-date-field"><span>Окончание</span><RumiDatePicker label="Окончание" value={draft?.ends ?? current} onChange={value => updateDraft("ends", value)} /></div>
        </> : <>
          <label>Начало<input required type="date" name="starts" defaultValue={draft?.starts}/></label>
          <label>Окончание<input required type="date" name="ends" defaultValue={draft?.ends}/></label>
        </>}
        <fieldset><legend>Тарифы (по умолчанию все)</legend>{plans.map(plan => <label key={plan.id}><input type="checkbox" name="plans" value={plan.id} defaultChecked={draft?.plans.includes(plan.id)}/>{plan.name}</label>)}</fieldset>
        <fieldset><legend>Варианты пакета</legend>{[3,6,8,12].map(n => <label key={n}><input type="checkbox" name="variants" value={n} defaultChecked={draft?.variants.includes(n)}/>{n}</label>)}</fieldset>
        <label>Общий лимит<input type="number" min="1" name="total_limit" defaultValue={draft?.total_limit ?? ""}/></label>
        <label>Лимит на аккаунт<input type="number" min="1" name="account_limit" defaultValue={draft?.account_limit ?? ""}/></label>
        {customSelects ? <BookingFilterSelect label="Состояние" value={draft?.state ?? "draft"} options={promotionStateOptions} onChange={value => updateDraft("state", value)} /> :
          <label>Состояние<select name="state" defaultValue={draft?.state}><option value="draft">Черновик</option><option value="enabled">Включена</option><option value="disabled">Отключена</option></select></label>}
        <label className="sport-promo-publish"><input type="checkbox" name="published" defaultChecked={draft?.published}/>Показывать автоматическую акцию на странице цен</label>
        {error && <p role="alert">{error}</p>}<button disabled={busy} className="admin-secondary">Сохранить</button>
      </form>;

  if (useWorkspace) return <section className="sport-promotions" aria-labelledby="sport-promotions-title">
    <header className="sport-promotions-head"><div><h1 id="sport-promotions-title" className="adm-h">Акции и промокоды</h1><p>Условия, срок действия и применимость к тарифам</p></div>
      {!draft && <button className="admin-secondary" type="button" onClick={() => edit({ name: "", description: "", code: null, unit: "percent", value: "10", starts: current, ends: current, state: "draft", plans: [], variants: [], total_limit: null, account_limit: null, published: false })}>Создать предложение</button>}</header>
    {!draft && <>
      <div className="sport-promotions-filters"><label>Поиск<input type="search" value={query} onChange={event => setQuery(event.target.value)} placeholder="Название или промокод" /></label>
        <BookingFilterSelect label="Показать" value={statusFilter} options={promotionStatusOptions} onChange={setStatusFilter} />
        <span aria-live="polite">{visibleOffers.length} из {offers.length}</span></div>
      {error && <p role="alert" className="sport-promotions-error">{error}</p>}
      {loading ? <p className="sport-promotions-empty" role="status">Загружаем предложения…</p> : visibleOffers.length === 0 ? <p className="sport-promotions-empty">{offers.length ? "По этим условиям ничего не найдено" : "Предложений пока нет"}</p> :
        <div className="sport-promotions-list">{visibleOffers.map(offer => <article key={offer.id} className="sport-promotion-card">
          <div className="sport-promotion-main"><div className="sport-promotion-title"><h2>{offer.name}</h2><span className={`sport-promotion-status ${offer.status === "Действует" ? "is-active" : ""}`}>{statusLabel(offer)}</span></div>
            <p className="sport-promotion-value">{offer.value} {offer.unit === "percent" ? "% скидка" : "₽ скидка"} <span>·</span> {offer.code ? <code>{offer.code}</code> : "Автоматическая акция"}</p>
            <p className="sport-promotion-meta">{displayDate(offer.starts)} — {displayDate(offer.ends)} <span>·</span> {offer.plans.length ? `Тарифов: ${offer.plans.length}` : "Все подходящие тарифы"} <span>·</span> {offer.variants.length ? `Пакеты: ${offer.variants.join(", ")}` : "Любой вариант пакета"}</p>
            {offer.description && <p className="sport-promotion-description">{offer.description}</p>}
            {(offer.total_limit || offer.account_limit) && <p className="sport-promotion-meta">Лимит: {offer.total_limit || "без общего лимита"} всего · {offer.account_limit || "без лимита на аккаунт"} на аккаунт</p>}
            {offer.published && !offer.code && <p className="sport-promotion-meta">Показывается на странице цен</p>}
          </div>
          <div className="sport-promotion-actions"><button type="button" onClick={() => edit(offer)}>Изменить</button><button type="button" onClick={() => edit({ ...offer, id: undefined, state: "draft", name: offer.name + " (копия)" })}>Создать копию</button>{offer.state !== "disabled" && <button type="button" disabled={busy} onClick={() => save({ ...offer, state: "disabled" })}>Отключить</button>}</div>
        </article>)}</div>}
    </>}
    {draft && <div className="sport-promotion-editor"><div className="sport-promotion-editor-head"><div><button type="button" className="sport-promotion-back" disabled={busy} onClick={() => { setError(""); setDraft(undefined); }}>← К предложениям</button><h2>{draft.id ? "Изменить предложение" : "Новое предложение"}</h2><p>Условия применяются при следующем оформлении абонемента.</p></div></div>{promotionForm("sport-promotion-form", true)}</div>}
  </section>;

  return <section><h1 className="adm-h">Акции и промокоды</h1>
    <button className="admin-secondary" onClick={() => edit({ name: "", description: "", code: null, unit: "percent", value: "10",
      starts: current, ends: current, state: "draft", plans: [], variants: [], total_limit: null, account_limit: null, published: false })}>Создать предложение</button>
    {offers.map(offer => <article key={offer.id} className="admin-editor"><h2>{offer.name}</h2><p>{offer.status} · {offer.value} {offer.unit === "percent" ? "%" : "₽"} · {offer.code || "Автоматическая акция"}</p>
      <div className="admin-form-actions"><button onClick={() => edit(offer)}>Изменить</button>
      <button onClick={() => edit({ ...offer, id: undefined, state: "draft", name: offer.name + " (копия)" })}>Создать копию</button>
      {offer.state !== "disabled" && <button disabled={busy} onClick={() => save({ ...offer, state: "disabled" })}>Отключить</button>}</div></article>)}
    {error && !draft && <p role="alert">{error}</p>}
    {draft && <AdminDialog title={draft.id ? "Изменить предложение" : "Новое предложение"} busy={busy} onClose={() => setDraft(undefined)}>
      {promotionForm()}
    </AdminDialog>}
  </section>;
}
