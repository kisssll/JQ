import { useEffect, useState } from "react";
import AdminDialog from "./AdminDialog";
import { sportRequest } from "./admin-api";

type Offer = { id?: number; name: string; description: string; code: string | null; unit: string; value: string;
  starts: string; ends: string; state: string; status?: string; plans: string[]; variants: number[];
  total_limit: number | null; account_limit: number | null; published: boolean };

export default function AdminPromotions({ slug, current, plans }: { slug: string; current: string; plans: { id: string; name: string }[] }) {
  const [offers, setOffers] = useState<Offer[]>([]);
  const [draft, setDraft] = useState<Offer>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const load = () => sportRequest<Offer[]>(slug, "/manage/promotions").then(setOffers);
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
  return <section><h1 className="adm-h">Акции и промокоды</h1>
    <button className="admin-secondary" onClick={() => edit({ name: "", description: "", code: null, unit: "percent", value: "10",
      starts: current, ends: current, state: "draft", plans: [], variants: [], total_limit: null, account_limit: null, published: false })}>Создать предложение</button>
    {offers.map(offer => <article key={offer.id} className="admin-editor"><h2>{offer.name}</h2><p>{offer.status} · {offer.value} {offer.unit === "percent" ? "%" : "₽"} · {offer.code || "Автоматическая акция"}</p>
      <div className="admin-form-actions"><button onClick={() => edit(offer)}>Изменить</button>
      <button onClick={() => edit({ ...offer, id: undefined, state: "draft", name: offer.name + " (копия)" })}>Создать копию</button>
      {offer.state !== "disabled" && <button disabled={busy} onClick={() => save({ ...offer, state: "disabled" })}>Отключить</button>}</div></article>)}
    {error && !draft && <p role="alert">{error}</p>}
    {draft && <AdminDialog title={draft.id ? "Изменить предложение" : "Новое предложение"} busy={busy} onClose={() => setDraft(undefined)}>
      <form className="admin-editor-grid" onSubmit={event => {
        event.preventDefault();
        const fields = new FormData(event.currentTarget);
        const val = (key: string) => String(fields.get(key) || "").trim();
        void save({ ...draft, name: val("name"), description: val("description"), code: val("code") || null,
          unit: val("unit"), value: val("value"), starts: val("starts"), ends: val("ends"), state: val("state"),
          plans: fields.getAll("plans").map(String), variants: fields.getAll("variants").map(Number),
          total_limit: Number(val("total_limit")) || null, account_limit: Number(val("account_limit")) || null, published: fields.has("published") });
      }}>
        <label>Название<input required maxLength={120} name="name" defaultValue={draft.name}/></label>
        <label>Описание<input maxLength={500} name="description" defaultValue={draft.description}/></label>
        <label>Промокод (пусто для автоматической акции)<input name="code" maxLength={64} defaultValue={draft.code || ""}/></label>
        <label>Скидка<input name="value" type="number" step=".01" min=".01" required defaultValue={draft.value}/></label>
        <label>Единица<select name="unit" defaultValue={draft.unit}><option value="percent">Проценты</option><option value="rubles">Рубли</option></select></label>
        <label>Начало<input required type="date" name="starts" defaultValue={draft.starts}/></label>
        <label>Окончание<input required type="date" name="ends" defaultValue={draft.ends}/></label>
        <fieldset><legend>Тарифы (по умолчанию все)</legend>{plans.map(plan => <label key={plan.id}><input type="checkbox" name="plans" value={plan.id} defaultChecked={draft.plans.includes(plan.id)}/>{plan.name}</label>)}</fieldset>
        <fieldset><legend>Варианты пакета</legend>{[3,6,8,12].map(n => <label key={n}><input type="checkbox" name="variants" value={n} defaultChecked={draft.variants.includes(n)}/>{n}</label>)}</fieldset>
        <label>Общий лимит<input type="number" min="1" name="total_limit" defaultValue={draft.total_limit ?? ""}/></label>
        <label>Лимит на аккаунт<input type="number" min="1" name="account_limit" defaultValue={draft.account_limit ?? ""}/></label>
        <label>Состояние<select name="state" defaultValue={draft.state}><option value="draft">Черновик</option><option value="enabled">Включена</option><option value="disabled">Отключена</option></select></label>
        <label><input type="checkbox" name="published" defaultChecked={draft.published}/>Показывать автоматическую акцию на странице цен</label>
        {error && <p role="alert">{error}</p>}<button disabled={busy} className="admin-secondary">Сохранить</button>
      </form></AdminDialog>}
  </section>;
}
