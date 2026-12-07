import { PhoneInput } from "./PhoneInput";
import { useEffect, useState } from "react";
import type { Coach } from "./App";
import { sportRequest } from "./admin-api";
import AdminDialog from "./AdminDialog";

export type PanelOptions = { order: string[]; hidden: string[]; trials: "new" | "all" | "unscheduled";
  payments: "all" | "paid" | "pending" | "review" | "outstanding" | "received"; clients: "active" | "trial" };
export type ClubPartner = { name: string; website_url: string; logo_url: string };
export type ClubProfile = {
  name: string; city: string; description: string;
  phone: string | null; address?: string | null; email?: string | null;
  logo_url?: string | null; cover_url?: string | null;
  vk_url?: string | null; telegram_url?: string | null; allow_time_requests?: boolean;
  panel_settings?: PanelOptions;
  partners?: ClubPartner[] | null;
  track_attendance?: boolean;
};

export type CheckoutSettings = { assignment: boolean; variants: number[]; coaches: number[]; venues: number[]; base_lessons?: number; duration_days?: number | null; choose_start_date?: boolean };
type SiteItem = {
  is_active?: boolean;
  checkout_settings?: CheckoutSettings;
  id: number; name?: string; address?: string; description?: string; hours?: string;
  photo_url?: string | null; level?: string; code?: string; price?: number;
  photos?: string[];
  service_ids?: number[];
  booking_kind?: "group" | "trial" | "individual"; monthly?: boolean;
  unit?: string; items?: string[]; featured?: boolean; caption?: string; sort_order?: number; alt_text?: string; image_url?: string;
};
type SiteSection = "venues" | "disciplines" | "plans" | "gallery";
export type SiteCatalog = Record<SiteSection, SiteItem[]>;
export const EMPTY_SITE_CATALOG: SiteCatalog = { venues: [], disciplines: [], plans: [], gallery: [] };
const SITE_SECTION_PATHS: Record<SiteSection, string> = { venues: "gyms", disciplines: "disciplines", plans: "prices", gallery: "gallery" };
const SECTION_LABELS: Record<SiteSection, string> = { venues: "Залы", disciplines: "Направления", plans: "Цены и абонементы", gallery: "Галерея" };
const PLAN_KIND_LABELS = { group: "Групповой", trial: "Пробное", individual: "Индивидуальное" } as const;

async function uploadSitePhoto(slug: string, fields: FormData, name: string): Promise<string | null> {
  const file = fields.get(`${name}_file`);
  if (file instanceof File && file.size > 0) {
    const body = new FormData();
    body.append("photo", file);
    if (name === "image_url") body.append("section", "gallery");
    return (await sportRequest<{ url: string }>(slug, "/manage/site-photo", { method: "POST", body })).url;
  }
  return String(fields.get(name) ?? "").trim() || null;
}

function SitePhotoField({ name, label, url }: { name: string; label: string; url?: string | null }) {
  const [value, setValue] = useState(url ?? "");
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState("");
  useEffect(() => {
    if (!file || !file.type.startsWith("image/")) return;
    const local = URL.createObjectURL(file);
    setPreview(local);
    return () => URL.revokeObjectURL(local);
  }, [file]);
  const image = preview || (/^(https?:\/\/|\/(uploads|photos|static)\/)/i.test(value) ? value : "");
  return <div className="admin-site-photo">
    <label>{label}<input name={name} value={value} onChange={(event) => setValue(event.target.value)} placeholder="Загрузите файл или вставьте ссылку" maxLength={500} /></label>
    <label>Выбрать файл<input name={`${name}_file`} type="file" accept="image/*,.heic,.heif" onChange={(event) => {
      setPreview("");
      setFile(event.target.files?.[0] ?? null);
    }} /></label>
    {image && <img src={image} alt={`Предпросмотр: ${label}`} />}
  </div>;
}

function saveJson<T>(slug: string, path: string, body: object) {
  return sportRequest<T>(slug, path, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
}

export function ClubPartners({ slug, partners, onSaved }: {
  slug: string; partners: ClubPartner[]; onSaved: (profile: ClubProfile) => void;
}) {
  const [editing, setEditing] = useState<number | "new">();
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState("");
  const selected = typeof editing === "number" ? partners[editing] : undefined;

  async function save(nextPartners: () => ClubPartner[] | Promise<ClubPartner[]>) {
    setSaving(true);
    setMessage("");
    try {
      const result = await saveJson<{ organization: ClubProfile }>(slug, "/manage/profile", { partners: await nextPartners() });
      onSaved(result.organization);
      setEditing(undefined);
      setMessage("Партнёры обновлены.");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Не удалось сохранить партнёров.");
    } finally {
      setSaving(false);
    }
  }

  return <section className="admin-editor">
    <div className="adm-top">
      <p className="admin-hint">Партнёры из этого списка появятся на главной странице «Спарты».</p>
      <button className="btn btn-black" type="button" disabled={saving || partners.length >= 20} onClick={() => { setMessage(""); setEditing("new"); }}>Добавить партнёра</button>
    </div>
    {!partners.length && <p>Партнёры пока не добавлены.</p>}
    {partners.map((partner, index) => <div className="admin-partner-row" key={index}>
      <img src={partner.logo_url} alt="" />
      <a href={partner.website_url} target="_blank" rel="noopener noreferrer">{partner.name}</a>
      <div className="admin-form-actions">
        <button type="button" className="admin-secondary" disabled={saving} onClick={() => { setMessage(""); setEditing(index); }}>Изменить</button>
        <button type="button" className="admin-secondary" disabled={saving} onClick={() => {
          if (window.confirm(`Убрать «${partner.name}» с сайта клуба?`)) void save(() => partners.filter((_, n) => n !== index));
        }}>Удалить</button>
      </div>
    </div>)}
    {editing === undefined && message && <p role="status">{message}</p>}
    {editing !== undefined && <AdminDialog title={selected ? "Изменить партнёра" : "Новый партнёр"} busy={saving} onClose={() => setEditing(undefined)}>
      <form className="admin-editor-grid" onSubmit={(event) => {
        event.preventDefault();
        const fields = new FormData(event.currentTarget);
        void save(async () => {
          const logo = await uploadSitePhoto(slug, fields, "logo_url") || selected?.logo_url;
          if (!logo) throw new Error("Загрузите логотип партнёра.");
          const partner = { name: String(fields.get("name") ?? "").trim(), website_url: String(fields.get("website_url") ?? "").trim(), logo_url: logo };
          return editing === "new" ? [...partners, partner] : partners.map((item, index) => index === editing ? partner : item);
        });
      }}>
        <label>Название<input name="name" required maxLength={120} defaultValue={selected?.name} /></label>
        <label>Ссылка на сайт<input type="url" name="website_url" required maxLength={2083} defaultValue={selected?.website_url} placeholder="https://example.ru" /></label>
        <label>Логотип<input type="file" name="logo_url_file" accept="image/*,.heic,.heif" required={!selected} /></label>
        {selected && <img className="admin-partner-logo" src={selected.logo_url} alt={selected.name} />}
        {message && <p className="admin-editor-wide" role="alert">{message}</p>}
        <button className="btn btn-black" type="submit" disabled={saving}>{saving ? "Сохраняем…" : "Сохранить"}</button>
      </form>
    </AdminDialog>}
  </section>;
}

export function ClubSettings({ slug, profile, catalog, onSaved, onCatalogSaved }: {
  slug: string; profile: ClubProfile; catalog: SiteCatalog; onSaved: (value: ClubProfile) => void; onCatalogSaved: (value: SiteCatalog) => void;
}) {
  const [status, setStatus] = useState("");
  const [saving, setSaving] = useState(false);
  const [editing, setEditing] = useState(false);
  return <section>
    <p><a href={`/sport/${encodeURIComponent(slug)}`} target="_blank" rel="noreferrer">Открыть главную страницу ↗</a></p>
    <section className="admin-editor">
      <div className="admin-site-item"><h2 className="adm-sub">О клубе</h2><button className="admin-secondary" type="button" onClick={() => { setStatus(""); setEditing(true); }}>Изменить</button></div>
      <p><strong>{profile.name}</strong>{profile.address && ` · ${profile.address}`}</p>
      {profile.description && <p className="admin-club-description">{profile.description}</p>}
      {!!status && !editing && <p role="status">{status}</p>}
    </section>
    {editing && <AdminDialog title="О клубе" busy={saving} onClose={() => setEditing(false)}><form onSubmit={async (event) => {
      event.preventDefault();
      const fields = new FormData(event.currentTarget);
      const value = (name: string) => String(fields.get(name) ?? "").trim();
      const changes = [["Название", profile.name, value("name")], ["Адрес", profile.address ?? "", value("address")]]
        .filter(([, previous, next]) => previous !== next);
      if (changes.length && !window.confirm(changes.map(([label, previous, next]) => `${label}: ${previous || "—"} → ${next || "—"}`).join("\n")
        + "\nЭти данные изменятся на сайте клуба. Сохранить?")) return;
      setSaving(true);
      setStatus("");
      try {
        const [logo_url, cover_url] = await Promise.all([
          uploadSitePhoto(slug, fields, "logo_url"), uploadSitePhoto(slug, fields, "cover_url"),
        ]);
        const result = await saveJson<{ organization: ClubProfile }>(slug, "/manage/profile", {
          name: value("name"), description: value("description"), address: value("address"),
          phone: value("phone") || null, email: value("email") || null,
          vk_url: value("vk_url") || null, telegram_url: value("telegram_url") || null,
          logo_url, cover_url, allow_time_requests: fields.get("allow_time_requests") === "on",
        });
        onSaved(result.organization);
        setStatus("Настройки клуба сохранены.");
        setEditing(false);
      } catch (error) {
        setStatus(error instanceof Error ? error.message : "Не удалось сохранить настройки.");
      } finally {
        setSaving(false);
      }
    }}>
      <fieldset disabled={saving}><div className="admin-editor-grid">
        <label>Название<input name="name" defaultValue={profile.name} required minLength={2} maxLength={160} /></label>
        <label>Адрес<input name="address" defaultValue={profile.address ?? ""} maxLength={300} /></label>
        <label>Телефон<PhoneInput name="phone" defaultValue={profile.phone ?? ""} /></label>
        <label>Электронная почта<input name="email" type="email" defaultValue={profile.email ?? ""} /></label>
        <label className="admin-editor-wide">Описание<textarea name="description" rows={5} maxLength={4000} defaultValue={profile.description} /></label>
        <label>Сообщество ВКонтакте<input name="vk_url" type="url" defaultValue={profile.vk_url ?? ""} placeholder="https://vk.com/..." maxLength={500} /></label>
        <label>Канал или группа Telegram<input name="telegram_url" type="url" defaultValue={profile.telegram_url ?? ""} placeholder="https://t.me/..." maxLength={500} /></label>
        <label><input type="checkbox" name="allow_time_requests" defaultChecked={profile.allow_time_requests !== false} /> Принимать заявки на подбор времени</label>
        <SitePhotoField name="logo_url" label="Логотип" url={profile.logo_url} />
        <SitePhotoField name="cover_url" label="Фото на главной" url={profile.cover_url} />
      </div><div className="admin-form-actions"><button className="btn btn-black" type="submit">Сохранить</button></div></fieldset>
      {status && <p role="alert">{status}</p>}
    </form></AdminDialog>}
    <SiteCatalogEditor slug={slug} catalog={catalog} onSaved={onCatalogSaved} sections={["venues", "disciplines", "gallery"]} />
  </section>;
}

type PaymentSettings = {
  method: "club" | "qr" | "link"; qr_url?: string | null; payment_url?: string | null;
  methods?: ("cash" | "qr" | "card" | "link" | "transfer")[];
  transfer_recipient?: string | null; transfer_details?: string | null;
  due_day?: number | null; timezone: string;
  proration_method?: "daily" | "weekly" | null; proration_start_day?: number;
  custom_proration?: boolean;
  include_next_month?: boolean;
  proration_bands?: { start: number; end: number; numerator: number; denominator: number }[];
};

type ProrationBand = NonNullable<PaymentSettings["proration_bands"]>[number];
const prorationFields: { key: keyof ProrationBand; label: string; min: number; max: number }[] = [
  { key: "start", label: "Первое число", min: 1, max: 31 },
  { key: "end", label: "Последнее число", min: 1, max: 31 },
  { key: "numerator", label: "Числитель", min: 0, max: 10000 },
  { key: "denominator", label: "Знаменатель", min: 1, max: 10000 },
];
type ProrationPreviewRow = { date: string; amount: string; parts: { amount: string; kind: string; days?: number; monthDays?: number; numerator?: number; denominator?: number }[] };

export function ClubPaymentSettings({ slug }: { slug: string }) {
  const [settings, setSettings] = useState<PaymentSettings>();
  const [methods, setMethods] = useState<NonNullable<PaymentSettings["methods"]>>(["cash", "card"]);
  const [proration, setProration] = useState<PaymentSettings["proration_method"]>(null);
  const [customProration, setCustomProration] = useState(false);
  const standardSparta = slug === "sparta" && !customProration;
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<ProrationPreviewRow[]>([]);
  const [weeklyBands, setWeeklyBands] = useState<ProrationBand[]>([]);
  const [previewError, setPreviewError] = useState("");
  const money = (amount: string) => Number(amount).toLocaleString("ru-RU", { style: "currency", currency: "RUB" });

  function prorationData(fields: FormData) {
    if (proration === "weekly" && weeklyBands.some((band) => prorationFields.some(({ key }) => !Number.isInteger(band[key])))) {
      throw new Error("Заполните все поля диапазонов и долей.");
    }
    return {
      proration_method: proration || null,
      custom_proration: slug === "sparta" && customProration,
      include_next_month: fields.has("include_next_month"),
      proration_start_day: standardSparta ? 11 : Number(fields.get("proration_start_day") ?? settings?.proration_start_day ?? 11),
      proration_bands: proration === "weekly" ? weeklyBands : [],
    };
  }
  useEffect(() => {
    const controller = new AbortController();
    sportRequest<PaymentSettings>(slug, "/manage/payment-settings", { signal: controller.signal })
      .then((data) => {
        setSettings(data);
        setMethods(data.methods ?? (data.method === "qr" ? ["qr"] : data.method === "link" ? ["link"] : ["cash", "card"]));
        setProration(data.proration_method);
        setWeeklyBands(data.proration_bands ?? []);
        setCustomProration(!!data.custom_proration);
      })
      .catch((error) => { if (!controller.signal.aborted) setStatus(error.message); });
    return () => controller.abort();
  }, [slug]);
  return <section>
    {status && <p role="status">{status}</p>}
    {settings && <form className="admin-editor payment-settings-editor" onChange={() => { setPreview([]); setPreviewError(""); }} onSubmit={async (event) => {
      event.preventDefault();
      const fields = new FormData(event.currentTarget);
      setBusy(true);
      setStatus("");
      try {
        const pricing = prorationData(fields);
        const result = await sportRequest<PaymentSettings>(slug, "/manage/payment-settings", {
          method: "PUT", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            method: methods.includes("qr") ? "qr" : methods.includes("link") ? "link" : "club",
            methods,
            qr_url: methods.includes("qr") ? await uploadSitePhoto(slug, fields, "qr_url") : settings.qr_url,
            payment_url: String(fields.get("payment_url") ?? "").trim() || null,
            transfer_recipient: methods.includes("transfer") ? String(fields.get("transfer_recipient") ?? "").trim() : settings.transfer_recipient,
            transfer_details: methods.includes("transfer") ? String(fields.get("transfer_details") ?? "").trim() : settings.transfer_details,
            due_day: fields.get("due_day") === "" ? null : Number(fields.get("due_day")),
            timezone: String(fields.get("timezone") ?? "").trim(),
            ...pricing,
          }),
        });
        setSettings(result);
        setMethods(result.methods ?? methods);
        setProration(result.proration_method);
        setWeeklyBands(result.proration_bands ?? []);
        setStatus("Настройки оплаты сохранены.");
      } catch (error) {
        setStatus(error instanceof Error ? error.message : "Не удалось сохранить настройки.");
      } finally {
        setBusy(false);
      }
    }}>
      <fieldset disabled={busy} key={JSON.stringify(settings)}>
        <section className="payment-settings-block"><h2 className="adm-sub">Способы оплаты</h2><p className="admin-hint">Можно включить несколько вариантов. Клиент увидит только доступные для клуба.</p>
          <div className="payment-method-checks">{([ ["transfer", "Перевод по реквизитам"], ["cash", "Наличные"], ["qr", "QR"], ["card", "Карта в клубе"], ["link", "Ссылка на оплату"] ] as const).map(([code, label]) =>
            <label key={code}><input type="checkbox" checked={methods.includes(code)} onChange={(event) => setMethods((list) => event.target.checked ? [...list, code] : list.filter((item) => item !== code))} />{label}</label>)}</div>
          <div className="admin-editor-grid">
            {methods.includes("transfer") && <>
              <label>Получатель<input name="transfer_recipient" maxLength={180} required defaultValue={settings.transfer_recipient ?? ""} /></label>
              <label className="admin-editor-wide">Банковские реквизиты<textarea name="transfer_details" maxLength={1600} required rows={4} defaultValue={settings.transfer_details ?? ""} /></label>
            </>}
            {methods.includes("qr") && <SitePhotoField name="qr_url" label="QR для всего клуба" url={settings.qr_url} />}
            {methods.includes("link") && <label>Ссылка на оплату<input type="url" name="payment_url" defaultValue={settings.payment_url ?? ""} required /></label>}
          </div>
        </section>
        <section className="payment-settings-block"><h2 className="adm-sub">Сроки и перерасчёт</h2>
        {slug === "sparta" && <label className="payment-settings-toggle"><input type="checkbox" checked={customProration} onChange={(event) => {
          setCustomProration(event.target.checked);
          if (!event.target.checked) setProration("daily");
        }} /> Свои правила перерасчёта</label>}
        <div className="admin-editor-grid">
          <label>Последний день оплаты месячных абонементов<input type="number" min={1} max={28} name="due_day" defaultValue={settings.due_day ?? ""} placeholder="Срок выключен" /></label>
          <label>Перерасчёт<select name="proration_method" value={proration ?? ""} onChange={(event) => setProration((event.target.value || null) as PaymentSettings["proration_method"])}>
            {!standardSparta && <option value="">Полная стоимость</option>}<option value="daily">По дням</option><option value="weekly">По долям за периоды</option>
          </select></label>
          {proration && <label>Первый день перерасчёта<input key={String(standardSparta)} name="proration_start_day" type="number" min={2} max={31} required readOnly={standardSparta} defaultValue={standardSparta ? 11 : settings.proration_start_day ?? 11} /></label>}
          {proration && !standardSparta && <label className="payment-settings-toggle"><input name="include_next_month" type="checkbox" defaultChecked={settings.include_next_month} /> По умолчанию включать следующий месяц после начала перерасчёта</label>}
          {proration === "weekly" && <div className="admin-editor-wide">
            <h3>Диапазоны и доли</h3>
            <p className="admin-hint">Укажите периоды подряд до 31-го числа. Доля 2/3 означает две трети полной цены.</p>
            {weeklyBands.map((band, index) => <fieldset className="admin-editor-grid proration-band" key={index}>
              <legend>Диапазон {index + 1}</legend>
              {prorationFields.map(({ key, label, min, max }) => <label key={key}>{label}<input type="number" min={min} max={max} required
                value={Number.isNaN(band[key]) ? "" : band[key]} onChange={(event) => {
                  const value = event.target.valueAsNumber;
                  setWeeklyBands((rows) => rows.map((row, i) => i === index ? { ...row, [key]: value } : row));
                }} /></label>)}
              <button type="button" className="admin-secondary" onClick={() => { setWeeklyBands((rows) => rows.filter((_, i) => i !== index)); setPreview([]); setPreviewError(""); }}>Удалить диапазон {index + 1}</button>
            </fieldset>)}
            <button type="button" className="admin-secondary" disabled={weeklyBands.length >= 30} onClick={() => {
              setWeeklyBands((rows) => [...rows, { start: NaN, end: NaN, numerator: NaN, denominator: NaN }]); setPreview([]); setPreviewError("");
            }}>Добавить диапазон</button>
          </div>}
          <label>Часовой пояс клуба<input name="timezone" required maxLength={64} defaultValue={settings.timezone} /></label>
        </div></section>
        <section className="payment-settings-block"><h2 className="adm-sub">Предварительный расчёт</h2><div className="admin-editor-grid">
          <label>Месяц для примера<input type="month" name="preview_month" defaultValue={new Date().toISOString().slice(0, 7)} /></label>
          <label>Цена для примера, ₽<input name="preview_price" type="number" min={0} max={100000000} defaultValue={3000} /></label>
          {slug === "sparta" && <label>Период для примера<select name="preview_period"><option value={standardSparta ? "current" : ""}>{standardSparta ? "Текущий месяц" : "По настройкам клуба"}</option>{!standardSparta && <option value="current">Текущий месяц</option>}<option value="current_and_next">Текущий и следующий</option></select></label>}
          <button type="button" className="admin-secondary" onClick={async (event) => {
            const fields = new FormData(event.currentTarget.form!);
            setBusy(true);
            setPreviewError("");
            setPreview([]);
            try {
              if (!fields.get("preview_month") || !fields.get("preview_price")) throw new Error("Укажите месяц и цену для примера.");
              const { rows } = await saveJson<{ rows: ProrationPreviewRow[] }>(slug, "/manage/payment-settings/preview", {
                ...prorationData(fields), month: String(fields.get("preview_month")) + "-01", price: Number(fields.get("preview_price")),
                billing_period: fields.get("preview_period") || null,
                due_day: fields.get("due_day") ? Number(fields.get("due_day")) : null,
              });
              setPreview(rows);
            } catch (reason) { setPreviewError(reason instanceof Error ? reason.message : "Не удалось рассчитать стоимость."); }
            finally { setBusy(false); }
          }}>Показать расчёт по датам</button>
        </div>
        {previewError && <p role="alert">{previewError}</p>}
        {preview.length > 0 && <details open><summary>Расчёт по датам</summary><ul>{preview.map((row) => {
          const breakdown = row.parts.map((part) => {
            const fraction = part.kind === "weekly" ? part.numerator + "/" + part.denominator : part.kind === "daily" ? part.days + "/" + part.monthDays : "полная цена";
            return money(part.amount) + " (" + fraction + ")";
          }).join(" + ");
          return <li key={row.date}>{row.date.slice(-2)}-е число · {breakdown}{row.parts.length > 1 && " = " + money(row.amount)}</li>;
        })}</ul></details>}
        </section>
        <div className="payment-settings-save"><button className="btn btn-black" disabled={!methods.length}>Сохранить</button></div>
      </fieldset>
    </form>}
  </section>;
}

function PlanDuration({ item }: { item?: SiteItem }) {
  const [duration, setDuration] = useState(item?.checkout_settings?.duration_days ? "days" : item?.monthly || !item ? "month" : "legacy");
  return <>
    <label>Срок действия<select name="duration" value={duration} onChange={(event) => setDuration(event.target.value)}>
      <option value="month">До конца календарного месяца</option>
      <option value="days">Количество дней с даты начала</option>
      {item && duration === "legacy" && <option value="legacy">Текущий срок тарифа</option>}
    </select></label>
    {duration === "days" && <label>Дней действия<input type="number" name="duration_days" min={1} max={3650} defaultValue={item?.checkout_settings?.duration_days ?? 30} required /></label>}
  </>;
}

export function SiteCatalogEditor({ slug, catalog, onSaved, sections }: {
  slug: string; catalog: SiteCatalog; onSaved: (value: SiteCatalog) => void; sections: SiteSection[];
}) {
  const [editor, setEditor] = useState<{ section: SiteSection; item?: SiteItem } | null>(null);
  const [galleryVenueId, setGalleryVenueId] = useState<number>();
  const galleryVenue = catalog.venues.find((item) => item.id === galleryVenueId);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  const [services, setServices] = useState<{ id: number; name: string; coach: string | null }[]>();
  const [assignments, setAssignments] = useState<{ coachId: number; coach: string; venueId: number; gym: string }[]>();
  const [assignmentError, setAssignmentError] = useState("");
  const [assignmentRequired, setAssignmentRequired] = useState(false);
  useEffect(() => {
    if (editor?.section !== "plans") return;
    const controller = new AbortController();
    setAssignments(undefined);
    setAssignmentError("");
    sportRequest<NonNullable<typeof assignments>>(slug, "/membership-assignments", { signal: controller.signal })
      .then(setAssignments).catch(error => {
        if (!controller.signal.aborted) setAssignmentError(error.message);
      });
    return () => controller.abort();
  }, [editor, slug]);
  const [kindOverride, setKindOverride] = useState<string>();
  const planKind = kindOverride ?? editor?.item?.booking_kind ?? "group";
  useEffect(() => {
    if (editor?.section !== "plans" || planKind !== "individual") return;
    const controller = new AbortController();
    setServices(undefined);
    sportRequest<NonNullable<typeof services>>(slug, "/manage/services", { signal: controller.signal })
      .then(setServices).catch((error) => { if (!controller.signal.aborted) setMessage(error.message); });
    return () => controller.abort();
  }, [editor, planKind, slug]);

  async function mutate(path: string, method: string, body?: object) {
    await sportRequest(slug, `/manage/${path}`, {
      method,
      ...(body ? { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {}),
    });
    try {
      onSaved(await sportRequest<SiteCatalog>(slug, "/manage?include_payments=false&include_hidden_plans=true"));
      return "Изменения сохранены.";
    } catch {
      return "Изменения сохранены. Обновите страницу, чтобы увидеть актуальный список.";
    }
  }

  async function perform(action: () => Promise<string>) {
    setBusy(true);
    setMessage("");
    try {
      const result = await action();
      setEditor(null);
      setMessage(result);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Не удалось сохранить изменения.");
    } finally {
      setBusy(false);
    }
  }

  const field = (name: string, label: string, value?: string, required = false, maxLength = 160) =>
    <label>{label}<input name={name} required={required} defaultValue={value ?? ""} maxLength={maxLength} /></label>;
  return <section aria-label="Контент сайта">
    {message && !editor && <p role="status">{message}</p>}
    {sections.map((section) => [section, SECTION_LABELS[section]] as const).map(([section, title]) => <div className="admin-editor" key={section}>
      <div className="admin-site-item"><h2 className="adm-sub">{title}</h2><a href={`/sport/${encodeURIComponent(slug)}/${SITE_SECTION_PATHS[section]}`} target="_blank" rel="noreferrer">Открыть страницу ↗</a><button className="admin-secondary" disabled={busy || !!editor || (section === "gallery" && catalog.gallery.length >= 16)} onClick={() => { setMessage(""); setKindOverride(undefined); setEditor({ section }); }}>Добавить</button></div>
      {section === "gallery" && <p className="admin-hint">{catalog.gallery.length} из 16 фото · файл до 5 МБ</p>}
      {section === "plans" && !catalog.plans.length && <p className="admin-hint">Абонементов пока нет.</p>}
      <div className={section === "plans" ? "admin-plan-list" : "admin-site-photo-strip"}>{catalog[section].map((item) => <div className="admin-site-item" key={item.id}>
        {(item.image_url || item.photo_url) && <img className="admin-site-thumb" src={item.image_url || item.photo_url || ""} alt="" loading="lazy" />}
        {section === "plans" ? <>
          <div className="admin-plan-identity">
            <strong>{item.name}</strong>
            <small>{[
              item.booking_kind && PLAN_KIND_LABELS[item.booking_kind],
              item.checkout_settings?.duration_days ? `${item.checkout_settings.duration_days} дн.` : item.monthly && "До конца месяца",
              !!item.checkout_settings?.variants?.length && `Занятий: ${item.checkout_settings.variants.join(", ")}`,
            ].filter(Boolean).join(" · ")}</small>
          </div>
          <strong className="admin-plan-price">{item.price?.toLocaleString("ru-RU")} ₽</strong>
          <span className="admin-plan-publication" data-published={item.is_active !== false}>{item.is_active === false ? "Скрыт" : "На сайте"}</span>
        </> : <span>{item.name || item.caption || item.alt_text || "Фотография"}</span>}
        <div className="admin-form-actions">
          <button className="admin-secondary" disabled={busy || !!editor} onClick={() => { setMessage(""); setKindOverride(undefined); setEditor({ section, item }); }}>Изменить</button>
          {section === "venues" && <button className="admin-secondary" type="button" onClick={() => setGalleryVenueId(item.id)}>Фото · {item.photos?.length ?? (item.photo_url ? 1 : 0)} из 10</button>}
          {(section !== "plans" || item.is_active !== false) && <button className="admin-text-button" disabled={busy || !!editor} onClick={() => {
            if (window.confirm("Убрать эту карточку с сайта?")) void perform(() => mutate(`${section}/${item.id}`, "DELETE"));
          }}>Убрать с сайта</button>}
        </div>
      </div>)}
      </div>
      {editor?.section === section && <AdminDialog title={`${editor.item ? "Редактирование" : "Добавление"} · ${title}`} busy={busy} onClose={() => { setMessage(""); setEditor(null); }}><form className="admin-site-item-editor" onSubmit={(event) => {
        event.preventDefault();
        const fields = new FormData(event.currentTarget);
        const value = (name: string) => String(fields.get(name) ?? "").trim();
        const item = editor.item;
        if (section === "venues" && item?.address && item.address !== value("address") && !window.confirm(
          `Адрес: ${item.address} → ${value("address")}\nВ расписании обновится адрес занятий этого зала. В истории заявок сохранятся исходные данные. Сохранить?`,
        )) return;
        if (section === "plans" && item && item.price !== Number(value("price")) && !window.confirm(
          `Цена: ${item.price} ₽ → ${value("price")} ₽\nНовая цена применяется к новым счетам. Сохранить?`,
        )) return;
        void perform(async () => {
          const body = section === "gallery"
            ? { image_url: await uploadSitePhoto(slug, fields, "image_url"), alt_text: value("alt_text"), caption: value("caption"), sort_order: Number(value("sort_order")) }
            : section === "plans"
              ? (() => {
                  const raw = value("variants").split(/[\s,]+/).filter(Boolean);
                  const variants = raw.map(Number);
                  if (raw.some((entry) => !/^\d+$/.test(entry)) || variants.some((count) => count < 1 || count > 1000)
                    || variants.length > 100 || variants.length !== new Set(variants).size) {
                    throw new Error("Укажите до 100 вариантов числа занятий от 1 до 1000 без повторов.");
                  }
                  const duration = value("duration");
                  const base = variants.length === 1 ? variants[0] : Number(value("base_lessons")) || 12;
                  return {
                    name: value("name"), price: Number(value("price")),
                    unit: duration === "month" ? "за месяц" : duration === "days" ? `${value("duration_days")} дн.` : item?.unit || (planKind !== "group" ? "за занятие" : ""),
                    items: value("items").split(/\r?\n/).map(line => line.trim()).filter(Boolean),
                    code: item?.code ?? crypto.randomUUID(), featured: item?.featured ?? false,
                    booking_kind: planKind, service_ids: fields.getAll("service_ids").map(Number),
                    monthly: duration === "month" || (!duration && !!item?.monthly),
                    is_active: fields.has("is_active"),
                    checkout_settings: fields.has("duration") ? {
                      assignment: fields.has("assignment"), variants, base_lessons: base,
                      choose_start_date: fields.has("choose_start_date"),
                      duration_days: duration === "days" ? Number(value("duration_days")) : null,
                      coaches: assignments ? fields.getAll("coaches").map(Number) : item?.checkout_settings?.coaches ?? [],
                      venues: assignments ? fields.getAll("venues").map(Number) : item?.checkout_settings?.venues ?? [],
                    } : null,
                  };
                })()
              : { name: value("name"), description: value("description"),
                  ...(section === "venues" ? { address: value("address"), hours: value("hours") } : { level: item?.level ?? "", photo_url: await uploadSitePhoto(slug, fields, "photo_url") }) };
          if (section === "gallery" && !("image_url" in body && body.image_url)) throw new Error("Выберите фотографию или укажите ссылку.");
          return mutate(item ? `${section}/${item.id}` : section, item ? "PUT" : "POST", body);
        });
      }}>
        <fieldset disabled={busy}>
          <div className="admin-editor-grid">
            {section !== "gallery" && field("name", section === "plans" ? "Название абонемента" : "Название", editor.item?.name, true, section === "venues" ? 160 : 120)}
            {section === "venues" && <>{field("address", "Адрес", editor.item?.address, true, 300)}{field("hours", "Часы работы", editor.item?.hours)}</>}
            {(section === "venues" || section === "disciplines") && <>
              <label>Описание<textarea name="description" rows={3} maxLength={2000} defaultValue={editor.item?.description} /></label>
              {section === "disciplines" && <SitePhotoField name="photo_url" label="Фото карточки" url={editor.item?.photo_url} />}
            </>}
            {section === "plans" && <>
              <label>Тип абонемента<select name="booking_kind" value={planKind} onChange={(event) => setKindOverride(event.target.value)}>
                <option value="group">Групповая</option><option value="trial">Пробная</option><option value="individual">Индивидуальная</option>
              </select></label>
              {planKind === "group" && !/сертификат/i.test(editor.item?.name || "") ? <>
                <PlanDuration item={editor.item} />
                <label>Количество занятий<input name="variants" defaultValue={editor.item?.checkout_settings?.variants?.join(", ") ?? (slug === "sparta" && editor.item?.code === "base" ? "3, 6, 8, 12" : "")} placeholder="Пусто — безлимит. Например: 4, 8, 12" /></label>
                <label>За сколько занятий указана цена<input type="number" name="base_lessons" min={1} max={1000} defaultValue={editor.item?.checkout_settings?.base_lessons ?? 12} required /></label>
              </> : <p className="admin-hint">Одно занятие по записи.</p>}
              <label>Цена, ₽<input type="number" name="price" min={0} max={2147483647} required defaultValue={editor.item?.price} /></label>
              <label className="admin-editor-wide">Описание<textarea name="items" rows={3} defaultValue={editor.item?.items?.join("\n")} /></label>
              <label><input type="checkbox" name="is_active" defaultChecked={editor.item?.is_active !== false}/>Показывать на сайте</label>
              {planKind === "group" && !/сертификат/i.test(editor.item?.name || "") && <details className="admin-plan-conditions admin-editor-wide">
                <summary>Тренеры и залы</summary>
                <label><input type="checkbox" name="assignment" defaultChecked={editor.item?.checkout_settings?.assignment ?? (slug === "sparta" && editor.item?.code !== "unlimited")}/>При покупке выбрать тренера и зал</label>
                {slug === "sparta" && <label><input type="checkbox" name="choose_start_date" defaultChecked={editor.item?.checkout_settings?.choose_start_date} />При покупке выбрать дату тренировки</label>}
                {assignments && <><fieldset><legend>Доступные тренеры (по умолчанию все)</legend>
                  {[...new Map(assignments.map(a => [a.coachId,a])).values()].map(a => <label key={a.coachId}><input type="checkbox" name="coaches" value={a.coachId}
                    defaultChecked={editor.item?.checkout_settings?.coaches?.includes(a.coachId)}/>{a.coach}</label>)}</fieldset>
                  <fieldset><legend>Доступные залы (пустой выбор — все)</legend>
                  {[...new Map(assignments.map(a => [a.venueId,a])).values()].map(a => <label key={a.venueId}><input type="checkbox" name="venues" value={a.venueId}
                    defaultChecked={editor.item?.checkout_settings?.venues.includes(a.venueId)}/>{a.gym}</label>)}</fieldset></>}
              </details>}
              {planKind === "individual" && <fieldset>
                <legend>Доступные услуги</legend>
                {!services && <p>Загружаем услуги…</p>}
                {services?.length === 0 && <p>Добавьте услуги в разделе «Индивидуальные».</p>}
                {services?.map((item) => <label key={item.id}><input type="checkbox" name="service_ids" value={item.id}
                  defaultChecked={editor.item?.service_ids?.includes(item.id)} />{item.name}{item.coach ? ` · ${item.coach}` : ""}</label>)}
              </fieldset>}
            </>}
            {section === "gallery" && <>
              {field("caption", "Подпись фотографии", editor.item?.caption, false, 200)}
              {field("alt_text", "Описание для экранного диктора", editor.item?.alt_text, false, 200)}
              <label>Порядок показа<input type="number" name="sort_order" min={0} max={2147483647} defaultValue={editor.item?.sort_order ?? catalog.gallery.length} required /></label>
              <SitePhotoField name="image_url" label="Фото для галереи" url={editor.item?.image_url} />
            </>}
          </div>
          <div className="admin-form-actions"><button className="btn btn-black" type="submit" disabled={section === "plans" && (planKind === "individual" ? !services : !assignments)}>Сохранить</button></div>
        </fieldset>
        {message && <p role="alert">{message}</p>}
      </form>
      {section === "venues" && editor.item && <VenuePhotos embedded slug={slug} venue={catalog.venues.find(v => v.id === editor.item!.id) ?? editor.item}
        onClose={() => {}} onSaved={photos => onSaved({ ...catalog, venues: catalog.venues.map(v => v.id === editor.item!.id ? { ...v, photos, photo_url: photos[0] ?? null } : v) })} />}
      </AdminDialog>}
    </div>)}
    {galleryVenue && <VenuePhotos slug={slug} venue={galleryVenue} onClose={() => setGalleryVenueId(undefined)} onSaved={(photos) => {
      onSaved({ ...catalog, venues: catalog.venues.map((item) => item.id === galleryVenue.id ? { ...item, photos, photo_url: photos[0] ?? null } : item) });
    }} />}
  </section>;
}

function VenuePhotos({ slug, venue, onSaved, onClose, embedded = false }: {
  embedded?: boolean;
  slug: string; venue: SiteItem; onSaved: (photos: string[]) => void; onClose: () => void;
}) {
  const [replace, setReplace] = useState<number>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const photos = venue.photos ?? (venue.photo_url ? [venue.photo_url] : []);
  const url = `/manage/venues/${venue.id}/photos`;
  async function save(options: RequestInit) {
    setBusy(true); setError(""); setNotice("");
    try {
      const result = await sportRequest<{ photos: string[] }>(slug, url, options);
      onSaved(result.photos);
      setReplace(undefined);
      setNotice("Фотографии зала сохранены.");
      return true;
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Не удалось сохранить фотографии.");
      return false;
    } finally { setBusy(false); }
  }
  const update = (next: string[]) => save({ method: "PUT", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ expected: photos, photos: next }) });
  const contents = <>
    <p>{photos.length} из 10 фотографий</p>
    {!!photos.length && <ul className="admin-venue-photos">{photos.map((photo, index) => <li key={photo}>
      <img src={photo} alt={index === 0 ? "Обложка зала" : `Фото зала ${index + 1}`} />
      {index === 0 && <strong>Обложка</strong>}
      <div className="admin-form-actions">
        {index > 0 && <button className="admin-secondary" type="button" disabled={busy} onClick={() => void update([photo, ...photos.filter((_, i) => i !== index)])}>Сделать обложкой</button>}
        <button className="admin-secondary" type="button" disabled={busy} onClick={() => { setReplace(index); setError(""); setNotice(""); }}>Заменить</button>
        <button className="admin-text-button" type="button" disabled={busy} onClick={() => {
          if (window.confirm(index === 0 ? "Удалить обложку? Первое оставшееся фото станет обложкой." : `Удалить фото ${index + 1}?`)) {
            void update(photos.filter((_, i) => i !== index));
          }
        }}>Удалить</button>
      </div>
    </li>)}</ul>}
    {(replace !== undefined || photos.length < 10) ? <form key={replace ?? "add"} onSubmit={async (event) => {
      event.preventDefault();
      const form = event.currentTarget;
      const fields = new FormData(form);
      photos.forEach((photo) => fields.append("expected", photo));
      if (replace !== undefined) fields.set("replace_index", String(replace));
      if (await save({ method: "POST", body: fields })) form.reset();
    }}>
      <fieldset disabled={busy} className="admin-editor-grid">
        <label>{replace === undefined ? "Добавить фото" : `Заменить ${replace === 0 ? "обложку" : `фото ${replace + 1}`}`}<input name="photo" type="file" accept="image/*,.heic,.heif" required /></label>
        <button className="btn btn-black" type="submit">Загрузить фото</button>
        {replace !== undefined && <button className="admin-secondary" type="button" onClick={() => setReplace(undefined)}>Отменить замену</button>}
      </fieldset>
    </form> : <p>Достигнут лимит в 10 фотографий. Чтобы добавить новую, удалите или замените одну из текущих.</p>}
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
  </>;
  return embedded ? <section><h3>Фотографии зала</h3>{contents}</section>
    : <AdminDialog title={`Фотографии · ${venue.name ?? venue.address}`} onClose={onClose} busy={busy}>{contents}</AdminDialog>;
}

type Review = { id: number; author: string; rating: number; comment: string; admin_response: string | null };

export function ClubReviews({ slug }: { slug: string }) {
  const [reviews, setReviews] = useState<Review[] | null>(null);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    sportRequest<Review[]>(slug, "/reviews", { signal: controller.signal }).then(setReviews).catch((error) => {
      if (!controller.signal.aborted) setError(error.message);
    });
    return () => controller.abort();
  }, [slug]);
  return <section><h1 className="adm-h">Отзывы</h1>
    <p className="admin-hint">Здесь показаны отзывы из Руми Спорт.</p>
    {error && <p className="sport-admin-alert" role="alert">{error}</p>}
    {!error && !reviews && <p role="status">Загружаем отзывы…</p>}
    {reviews?.length === 0 && <div className="admin-empty">
      <h2>Отзывов пока нет</h2>
      <p>Здесь появятся отзывы, когда посетители клуба их оставят.</p>
    </div>}
    {reviews?.map((review) => <form className="admin-editor" key={review.id} onSubmit={async (event) => {
      event.preventDefault();
      const answer = String(new FormData(event.currentTarget).get("answer")).trim();
      if (!answer || saving) return;
      setSaving(true);
      setError("");
      try {
        const result = await saveJson<{ admin_response: string }>(slug, `/reviews/${review.id}/reply`, { admin_response: answer });
        setReviews((previous) => previous?.map((item) => item.id === review.id ? { ...item, admin_response: result.admin_response } : item) ?? []);
      } catch (error) {
        setError(error instanceof Error ? error.message : "Не удалось сохранить ответ.");
      } finally {
        setSaving(false);
      }
    }}>
      <h2 className="adm-sub">{review.author} · {review.rating}/5</h2>
      <p>{review.comment}</p>
      <fieldset disabled={saving}><div className="admin-editor-grid">
        <label>Ответ клуба<textarea name="answer" rows={3} required maxLength={2000} defaultValue={review.admin_response ?? ""} /></label>
      </div><div className="admin-form-actions"><button className="btn btn-black" type="submit">Сохранить ответ</button></div></fieldset>
    </form>)}
  </section>;
}

type Payroll = {
  commission_percent: number; base_rate: number; bonus: number; notes: string;
  total_sessions: number; total_revenue: number; total_payout: number;
  start: string; end: string;
  sessions: { date: string; gym: string; discipline: string; base: number; revenue: number; booking_ids: number[] }[];
};

export function CoachPayroll({ slug, coaches, canEdit }: { slug: string; coaches: Coach[]; canEdit: boolean }) {
  const [selected, setSelected] = useState(coaches[0]?.id ?? 0);
  return <section><h1 className="adm-h">{canEdit ? "Вознаграждения" : "Моё вознаграждение"}</h1>
    {canEdit && <div className="filters"><select aria-label="Тренер" value={selected} onChange={(event) => setSelected(Number(event.target.value))}>
      {coaches.map((coach) => <option key={coach.id} value={coach.id}>{coach.name}</option>)}
    </select></div>}
    {selected ? <PayrollDetails key={selected} slug={slug} coachId={selected} canEdit={canEdit} /> : <p>Тренеров пока нет.</p>}
  </section>;
}

function PayrollDetails({ slug, coachId, canEdit }: { slug: string; coachId: number; canEdit: boolean }) {
  const [summary, setSummary] = useState<Payroll | null>(null);
  const [status, setStatus] = useState("");
  const [saving, setSaving] = useState(false);
  const path = `/coaches/${coachId}/payroll`;
  const [period, setPeriod] = useState("");
  const summaryPath = `${path}/summary${period}`;
  useEffect(() => {
    const controller = new AbortController();
    sportRequest<Payroll>(slug, summaryPath, { signal: controller.signal }).then(setSummary).catch((error) => {
      if (!controller.signal.aborted) setStatus(error.message);
    });
    return () => controller.abort();
  }, [slug, summaryPath]);
  return <>
    {status && <p role="status">{status}</p>}
    {!status && !summary && <p role="status">Загружаем расчёт…</p>}
    {summary && <div className="kpis kpis-3">
      <div className="kpi"><span>Проведено занятий</span><b>{summary.total_sessions}</b></div>
      <div className="kpi"><span>Сумма записей</span><b>{summary.total_revenue.toLocaleString("ru-RU")} ₽</b></div>
      <div className="kpi kpi-red"><span>К выплате по расчёту</span><b>{summary.total_payout.toLocaleString("ru-RU")} ₽</b></div>
    </div>}
    {summary && <form key={summary.start + summary.end} className="admin-editor admin-editor-grid admin-report-filters" onSubmit={(event) => {
      event.preventDefault();
      const fields = new FormData(event.currentTarget);
      setStatus("");
      setPeriod(`?start=${fields.get("start")}&end=${fields.get("end")}`);
    }}>
      <label>С <input type="date" name="start" required defaultValue={summary.start} /></label>
      <label>По <input type="date" name="end" required defaultValue={summary.end} /></label>
      <button className="admin-secondary">Показать</button>
    </form>}
    {summary?.sessions.map((session) => <p key={session.booking_ids[0]}>
      {session.date} · {session.discipline} · {session.gym} · ставка {session.base} ₽ · сумма записей {session.revenue} ₽
    </p>)}
    {summary && canEdit && <form className="admin-editor" onSubmit={async (event) => {
      event.preventDefault();
      const fields = new FormData(event.currentTarget);
      setSaving(true);
      setStatus("");
      try {
        await saveJson(slug, path, {
          commission_percent: Number(fields.get("commission_percent")),
          base_rate_per_session: Number(fields.get("base_rate_per_session")),
          bonus: Number(fields.get("bonus")), notes: fields.get("notes"),
        });
        setSummary(await sportRequest<Payroll>(slug, summaryPath));
        setStatus("Условия вознаграждения сохранены.");
      } catch (error) {
        setStatus(error instanceof Error ? error.message : "Не удалось сохранить условия.");
      } finally {
        setSaving(false);
      }
    }}>
      <fieldset disabled={saving}><div className="admin-editor-grid">
        <label>Комиссия, %<input type="number" name="commission_percent" min={0} max={100} required defaultValue={summary.commission_percent} /></label>
        <label>Ставка за занятие, ₽<input type="number" name="base_rate_per_session" min={0} required defaultValue={summary.base_rate} /></label>
        <label>Бонус, ₽<input type="number" name="bonus" min={0} required defaultValue={summary.bonus} /></label>
        <label>Примечание<input name="notes" maxLength={255} defaultValue={summary.notes} /></label>
      </div><div className="admin-form-actions"><button className="btn btn-black" type="submit">Сохранить условия</button></div></fieldset>
    </form>}
  </>;
}
