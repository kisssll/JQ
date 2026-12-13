import "./admin-overview.css";
import { PhoneInput } from "./PhoneInput";
import AdminIndividual from "./AdminIndividual";
import AdminPagination from "./AdminPagination";
import AdminReports from "./AdminReports";
import { Fragment, useEffect, useId, useRef, useState } from "react";
import AdminClients, { AdminVisits, type SportClientSelection } from "./AdminClients";
import AdminVacation from "./AdminVacation";
import ReportLinks from "./ReportLinks";
import AdminDocuments, { type ClubDocument, type TrainingAgreements } from "./AdminDocuments";
import AdminDialog from "./AdminDialog";
import AdminSchedule, { isTrainingClosed, type Closure } from "./AdminSchedule";
import { ColumnOptions, useStoredList } from "./PanelPreferences";
import BookingFilterSelect from "./BookingFilterSelect";
import PaymentMonthPicker from "./PaymentMonthPicker";
import RumiDatePicker from "./RumiDatePicker";
import "./panel-settings.css";
import "./panel-menu-drag.css";
import AdminPromotions from "./AdminPromotions";
import AdminStaff, { type SportPermissions, type StaffMember } from "./AdminStaff";
import { ClubPartners, ClubPaymentSettings, ClubReviews, ClubSettings, CoachPayroll, EMPTY_SITE_CATALOG, SiteCatalogEditor, type CheckoutSettings, type PanelOptions, type ClubProfile, type SiteCatalog } from "./AdminClubTabs";
import AdminWorkspaceReviews from "./AdminWorkspaceReviews";
import { SportRequestError, sportRequest } from "./admin-api";
import "./club-settings-workspace.css";

/* ---------------- data ---------------- */

type Page = "/" | "/gyms" | "/coaches" | "/disciplines" | "/schedule" | "/prices" | "/gallery" | "/documents" | "/account" | "/admin" | "/book" | "/buy";
type BookingStatus = "new" | "confirmed" | "came" | "no_show" | "cancelled";
export type Booking = {
  coachContact?: string;
  id: string;
  name: string;
  phone: string;
  email?: string;
  experience?: string;
  discipline: string;
  gym: string;
  date: string;
  time: string;
  status: BookingStatus;
  cancelledBy?: "club" | "client" | null;
  cancellationReason?: string | null;
  kind?: "Пробное" | "Обычное" | "individual";
  participant?: "self" | "child";
  participantId?: number | null;
  childName?: string;
  childAge?: string;
  coach?: string;
  sessionId?: string;
  plan?: Pick<Plan, "id" | "name" | "price">;
  paymentId?: number; hadVisit?: boolean;
  paymentStatus?: "paid" | "pending" | "none";
};
type Payment = {
  id: string;
  name: string;
  participantName?: string | null;
  canAdjustAmount?: boolean;
  plan: string;
  planType?: "gift" | "monthly" | "single" | "individual" | null;
  amount: number;
  parts?: PaymentPart[];
  date: string;
  month?: string;
  paidAt?: string;
  membershipId?: number | null;
  dueDate?: string | null;
  validUntil?: string | null;
  overdue?: boolean;
  status: "paid" | "pending";
  reviewRequestedAt?: string | null;
  representative?: string | null;
  orderNumber?: string;
  phone?: string | null;
  participantId?: number | null;
  bookingId?: number | null;
  allGyms?: boolean;
  gym?: string | null;
  coach?: string | null;
  reportAssignment?: Assignment | null;
  buyerName?: string;
  buyerPhone?: string;
  giverName?: string;
  anonymous?: boolean;
  startsOn?: string | null;
  method: string;
};
type Assignment = { coachId: number; coach: string; venueId: number; gym: string };
const PAYMENT_METHOD_OPTIONS = [
  { value: "cash", label: "Наличные" },
  { value: "card", label: "Карта в клубе" },
  { value: "qr", label: "QR" },
  { value: "link", label: "Ссылка на оплату" },
  { value: "transfer", label: "Перевод по реквизитам" },
] as const;
const PAYMENT_METHOD_LABELS: Record<string, string> = Object.fromEntries(PAYMENT_METHOD_OPTIONS.map(({ value, label }) => [value, label]));

function PaymentFormSelect({ label, name, value, options, onChange, required = false, disabled = false }: {
  label: string; name: string; value: string; options: { value: string; label: string }[];
  onChange: (value: string) => void; required?: boolean; disabled?: boolean;
}) {
  return <div className="sport-schedule-field-select payment-form-select" onKeyDown={(event) => {
    if (event.key === "Escape" && (event.target as HTMLElement).closest(".admin-booking-select-menu")) event.stopPropagation();
  }} onInvalid={(event) => {
    event.preventDefault();
    (event.currentTarget.querySelector(".admin-booking-select-trigger") as HTMLButtonElement | null)?.focus();
  }}>
    <select className="sport-schedule-form-value" aria-label={label} tabIndex={-1} aria-hidden="true" name={name}
      value={value} required={required} disabled={disabled} onChange={(event) => onChange(event.target.value)}>
      {options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
    </select>
    <fieldset className="payment-form-select-fieldset" disabled={disabled}>
      <BookingFilterSelect label={label} value={value} options={options} onChange={onChange}/>
    </fieldset>
  </div>;
}

function PaymentDateField({ label, name, value, onChange, min, max, required = false, disabled = false }: {
  label: string; name: string; value: string; onChange: (value: string) => void;
  min?: string; max?: string; required?: boolean; disabled?: boolean;
}) {
  const [invalidMessage, setInvalidMessage] = useState("");
  return <div className="payment-date-field" onInvalid={(event) => {
    event.preventDefault();
    const validity = (event.target as HTMLInputElement).validity;
    setInvalidMessage(validity.valueMissing ? "Выберите дату." : validity.rangeUnderflow ? `Дата не может быть раньше ${min}.` : `Дата не может быть позже ${max}.`);
    (event.currentTarget.querySelector(".rumi-date-picker-trigger") as HTMLButtonElement | null)?.focus();
  }}>
    <span className="payment-date-label">{label}</span>
    <input className="payment-date-native" type="date" name={name} value={value} min={min} max={max}
      required={required} disabled={disabled} tabIndex={-1} aria-hidden="true"
      onChange={(event) => { setInvalidMessage(""); onChange(event.target.value); }}/>
    <RumiDatePicker label={label} value={value} onChange={(date) => { setInvalidMessage(""); onChange(date); }} min={min} max={max} disabled={disabled}/>
    {invalidMessage && <small className="payment-date-error" role="alert">{invalidMessage}</small>}
  </div>;
}

type PaymentPart = {
  discount?: string; originalAmount?: string; promotion?: { name: string }; manualAdjustment?: boolean;
  lessons?: number; assignment?: Assignment;
  month: string; amount: string; startsOn: string; endsOn: string | null;
  basePrice?: string;
  kind: "full" | "daily" | "weekly" | "single" | "package"; cutoff?: number;
  days?: number; monthDays?: number; numerator?: number; denominator?: number; baseLessons?: number;
  bandStart?: string; bandEnd?: string;
};
type MembershipQuote = {
  amount: string; startsOn: string; endsOn: string | null; dueDate: string | null; parts: PaymentPart[];
  paymentId?: string;
};
type PurchaseAttempt = {
  key: string; details: string; participantId: number; coachId: number; venueId: number;
  startDate?: string;
  lessons?: number; promo: string; period?: "current" | "current_and_next"; quoteKey: string; quote: MembershipQuote;
};
type Participant = { height_cm?: number; weight_kg?: number; id: number; name: string; kind: "self" | "child"; age?: number | null };
type ClientMembership = {
  id: number; participantId: number; club: string; plan: string; startsOn: string; endsOn: string | null;
  planCode?: string | null; membershipStatus?: "inactive" | "active" | "upcoming" | "expired" | "undated";
  payment: Payment | null; group: Training | null;
};
type ClubPaymentInstructions = {
  method: "club" | "qr" | "link"; methods?: ("cash" | "qr" | "card" | "link" | "transfer")[];
  qr_url?: string; payment_url?: string; transfer_recipient?: string; transfer_details?: string;
  custom_proration?: boolean; proration_method?: "daily" | "weekly" | null;
  proration_start_day?: number; include_next_month?: boolean;
};
type ClientAccount = { paidLessons?: Record<number, number>; asOf?: string; profile?: { name: string; phone: string }; bookings: Booking[]; participants: Participant[]; memberships: ClientMembership[]; paymentSettings: ClubPaymentInstructions };
type Plan = {
  checkout_settings?: CheckoutSettings;
  service_ids?: number[];
  booking_kind?: "group" | "individual" | "trial";
  monthly?: boolean;
  id: string;
  name: string;
  price: number;
  unit: string;
  items: string[];
  featured?: boolean;
};

export type Gym = { id: string; address: string; name: string; note: string; disciplines: string[]; hours: string; photo?: string | null; photos?: string[] };
export type Coach = { id: number; name: string; role: string; tags: string; exp: string; about: string; photo?: string | null };
export type Discipline = { key: string; name: string; text: string; level: string; photo?: string | null };
const planKind = (plan: Plan) => plan.booking_kind ?? (plan.id === "trial" || plan.id === "individual" ? plan.id : "group");

type GalleryPhoto = { id?: number; src: string; alt: string; caption?: string; credit?: string };
export type Training = { id: string; days: number[]; time: string; end: string; coach: string; coachId?: number | null; venueId?: number | null; gym: string; discipline: string; active: boolean; acceptsTrials?: boolean; color?: string };
const localDate = (date: Date) => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
const upcomingSlots = (trainings: Training[] = []) => Array.from({ length: 15 }, (_, offset) => {
  const date = new Date(`${today()}T12:00:00`); date.setDate(date.getDate() + offset);
  return trainings.filter((item) => item.active && item.days.includes(date.getDay())).map((item) => ({ ...item, date: localDate(date) }));
}).flat();

const availableTrainingSlots = (trainings: Training[], exceptions: Record<string, boolean>, kind?: Booking["kind"]) =>
  upcomingSlots(trainings).filter((slot) => exceptions[`${slot.date}:${slot.id}`] !== false
    && `${slot.date}T${slot.time}` > clubDateTime() && (kind !== "Пробное" || slot.acceptsTrials !== false));
const calendarDate = (value: string) => {
  const candidate = new Date(`${value}T12:00:00`);
  return /^\d{4}-\d{2}-\d{2}$/.test(value) && localDate(candidate) === value ? candidate : null;
};
const today = () => clubDateTime().slice(0, 10);
function clubDateTime() {
  const pieces = CLUB_CLOCK.formatToParts(new Date());
  const value = (key: string) => pieces.find((part) => part.type === key)?.value;
  return `${value("year")}-${value("month")}-${value("day")}T${value("hour")}:${value("minute")}`;
}
const rub = (n: number) => `${n.toLocaleString("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ₽`;
const venueCount = (count: number) => `${count} ${count % 100 >= 11 && count % 100 <= 14 ? "площадок" : count % 10 === 1 ? "площадка" : count % 10 >= 2 && count % 10 <= 4 ? "площадки" : "площадок"}`;
const fmtDate = (d: string) => new Date(`${d}T12:00:00`).toLocaleDateString("ru-RU");
const fmtDueDate = (d: string) => new Date(`${d}T12:00:00`).toLocaleDateString("ru-RU", { day: "numeric", month: "long", year: "numeric" });
const shortCoach = (name: string) => {
  const [surname, first] = name.split(" ");
  return `${surname} ${first}`;
};

/* ---------------- ui atoms ---------------- */

function Arrow() {
  return (
    <svg
      width="18"
      height="18"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2.2"
      strokeLinecap="square"
    >
      <path d="M4 12h15M13 6l6 6-6 6" />
    </svg>
  );
}
function Close() {
  return (
    <svg
      width="22"
      height="22"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2.2"
    >
      <path d="M5 5l14 14M19 5L5 19" />
    </svg>
  );
}

function Chevron({ previous = false }: { previous?: boolean }) {
  return <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={previous ? "m14 5-7 7 7 7" : "m10 5 7 7-7 7"} /></svg>;
}

function SlidingImage({ src, alt, className = "", onError, lazy = false }: { src: string; alt: string; className?: string; onError?: () => void; lazy?: boolean }) {
  const [shown, setShown] = useState(src);
  const [loaded, setLoaded] = useState("");
  const changing = shown !== src;
  return <>
    {changing && <img className={`${className} photo-previous`} src={shown} alt="" aria-hidden="true" />}
    <img key={src} className={`${className} ${changing ? "photo-next" : ""} ${changing && loaded === src ? "photo-enter" : ""}`} src={src} alt={alt} loading={lazy ? "lazy" : undefined} decoding="async" onLoad={() => setLoaded(src)} onError={onError} onAnimationEnd={() => setShown(src)} />
  </>;
}

/**
 * ФОТОГРАФИИ САЙТА — вставляйте сюда ссылки или импорты.
 * Пример: hero: '/photos/hero.jpg'  (файл положить в папку public/photos)
 * Пока значение пустое, на сайте показывается тёмная заглушка с подписью.
 */
const PHOTOS: Record<string, string> = {
  hero: "/photos/club/hero.jpg", // Главный экран: команда / спарринг
  story: "/photos/club/story.jpg",
  cta: "", // Баннер «Первая тренировка»: зал / ковёр, 2400×1000
  gymsHead: "", // Шапка страницы «Залы», 2400×1000
  coachesHead: "/photos/club/hero.jpg", // Команда клуба
  disciplinesHead: "", // Шапка страницы «Направления», 2400×1000
  pricesHead: "", // Шапка страницы «Цены», 2400×1000
  gym_irk: "/photos/gyms/irk-03.png",
  gym_fr: "/photos/gyms/fr.jpg",
  gym_ssmu: "/photos/gyms/ssmu.jpg",
  coach_0: "/photos/coaches/dmitry-club.jpg",
  coach_1: "/photos/coaches/akim.png",
  coach_2: "/photos/coaches/bogdan.png",
  coach_3: "",
  disc_0: "/photos/disciplines/bjj.png",
  disc_1: "/photos/disciplines/grappling.png",
  disc_2: "/photos/disciplines/mma.png",
  disc_3: "/photos/disciplines/self-defense-02.png",
  disc_4: "/photos/disciplines/bjj.png",
  gallery_1: "/photos/gallery/01.jpg", gallery_2: "/photos/gallery/02.jpg", gallery_3: "/photos/gallery/03.jpg", gallery_4: "/photos/gallery/04.jpg", gallery_5: "/photos/gallery/05.jpg", gallery_6: "/photos/gallery/06.jpg",
};

/** Фото-область. Если в PHOTOS есть ссылка — показывается фото, иначе заглушка с подписью. */
function Photo({
  id,
  label,
  size,
  className = "",
  srcOverride,
  ignoreDefault = false,
  children,
}: {
  id: string;
  label: string;
  size: string;
  className?: string;
  srcOverride?: string;
  ignoreDefault?: boolean;
  children?: React.ReactNode;
}) {
  const src = ignoreDefault ? srcOverride : srcOverride || PHOTOS[id];
  const [failed, setFailed] = useState(false);
  useEffect(() => setFailed(false), [src]);
  return (
    <div className={`ph ${className}`} data-photo={id}>
      {src && !failed ? (
        <SlidingImage className="ph-img" src={src} alt={label} lazy={id !== "hero"} onError={() => setFailed(true)} />
      ) : (
        <div className="ph-meta">
          <span>ФОТО</span>
          {label}
          <em>{size}</em>
        </div>
      )}
      {children && <div className="ph-over">{children}</div>}
    </div>
  );
}

const NAV: [string, Page][] = [
  ["Клуб", "/"],
  ["Залы", "/gyms"],
  ["Тренеры", "/coaches"],
  ["Направления", "/disciplines"],
  ["Расписание", "/schedule"],
  ["Галерея", "/gallery"],
  ["Цены", "/prices"],
];
const PAGES: Page[] = ["/", "/gyms", "/coaches", "/disciplines", "/schedule", "/prices", "/gallery", "/documents", "/account", "/admin", "/book", "/buy"];
const APP_ROOT = document.getElementById("root");
const CLUB_CLOCK = new Intl.DateTimeFormat("en", {
    timeZone: APP_ROOT?.dataset.clubTimezone || "UTC", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  });
const GYM_SLUG = APP_ROOT?.dataset.gymSlug ?? "sparta";
const IS_SPARTA = GYM_SLUG === "sparta";
const SPARTA_HOME_PHOTOS = "/photos/home";
const GYM_NAME = IS_SPARTA ? "СПАРТА" : APP_ROOT?.dataset.gymName ?? "Спортивный клуб";
const GYM_CITY = APP_ROOT?.dataset.gymCity ?? "";
const GYM_LOGO = IS_SPARTA ? `${SPARTA_HOME_PHOTOS}/logo.webp` : APP_ROOT?.dataset.gymLogo || "";
const APP_BASE_PATH = `/sport/${GYM_SLUG}`;
const ADMIN_WORKSPACE = APP_ROOT?.dataset.adminWorkspace === "true";
const CABINET_RETURN = APP_ROOT?.dataset.cabinetReturn;
const HAS_RUMI_SESSION = APP_ROOT?.dataset.authenticated === "true";
const CAN_OPEN_PANEL = APP_ROOT?.dataset.canOpenPanel === "true";

type BookingSelection = Pick<Booking, "sessionId" | "date" | "time" | "gym" | "coach" | "discipline" | "kind">;

function bookingPath(booking: Partial<Booking>) {
  const params = new URLSearchParams();
  for (const key of ["sessionId", "date", "time", "gym", "coach", "discipline", "kind"] as const) {
    const value = booking[key];
    if (value) params.set(key, String(value));
  }
  if (booking.plan?.id) params.set("tariff", booking.plan.id);
  if (booking.participantId) params.set("participant", String(booking.participantId));
  return `${APP_BASE_PATH}/book${params.size ? `?${params}` : ""}`;
}

function clubCabinet(page: Page, tariff?: string) {
  const params = new URLSearchParams(IS_SPARTA ? {} : { club: GYM_SLUG });
  if (page !== "/" && page !== "/account" && page !== "/admin") params.set("from", page.slice(1));
  const coach = new URLSearchParams(location.search).get("coach");
  if (page === "/schedule" && coach) params.set("coach", coach);
  if (tariff) params.set("tariff", tariff);
  const path = IS_SPARTA ? `${APP_BASE_PATH}/account` : "/sport/bookings";
  return params.size ? `${path}?${params}` : path;
}

function spartaCabinetSection(section: string, entry = location.pathname + location.search) {
  const source = new URL(entry, location.origin);
  const params = new URLSearchParams({ section });
  for (const key of ["from", "coach"]) {
    const value = source.searchParams.get(key);
    if (value) params.set(key, value);
  }
  return `${APP_BASE_PATH}/account?${params}`;
}

function currentPage(): Page {
  if (ADMIN_WORKSPACE) return "/admin";
  if (CABINET_RETURN) return "/account";
  const path = (location.pathname.slice(APP_BASE_PATH.length).replace(/\/+$/, "") || "/") as Page;
  return PAGES.includes(path) ? path : "/";
}

function WorkspaceHeader() {
  return <header className="sport-workspace-header">
    <a className="sport-workspace-brand" href="/sport/">
      <img src="/static/images/rumi-sport-logo.svg" alt="Руми Спорт" width="72" height="40" />
    </a>
    <nav className="direction-switch" aria-label="Направление Руми">
      <a href="/directions/beauty">Красота</a>
      <a href="/sport/" aria-current="true">Спорт</a>
    </nav>
    <nav className="sport-workspace-links" aria-label="Бизнес-кабинет">
      <a href="/sport/business/dashboard?clubs=1">Ваши клубы</a>
      <span aria-current="page">Кабинет «Спарты»</span>
    </nav>
  </header>;
}


/* ---------------- app ---------------- */

export default function App() {
  const [page, setPage] = useState<Page>(currentPage);
  const isAdmin = page === "/admin";
  const [menu, setMenu] = useState(false);
  const [solid, setSolid] = useState(false);
  useEffect(() => {
    if (!menu) return;
    const previous = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const closeMenu = (event: KeyboardEvent) => { if (event.key === "Escape") setMenu(false); };
    addEventListener("keydown", closeMenu);
    return () => { document.body.style.overflow = previous; removeEventListener("keydown", closeMenu); };
  }, [menu]);
  useEffect(() => {
    const f = () => setSolid(scrollY > 40);
    f();
    addEventListener("scroll", f, { passive: true });
    return () => removeEventListener("scroll", f);
  }, []);
  const [bookingFor, setBookingFor] = useState<Partial<Booking> | null>(null);
  const [individual, setIndividual] = useState<{ plan?: Plan } | null>(null);
  const [bookings, setBookings] = useState<Booking[]>([]);
  const [bookingCounts, setBookingCounts] = useState({ new: 0, needsTime: 0 });
  const [attention, setAttention] = useState({ unmarked: 0, unconverted: 0, renewals: 0 });
  const [trainings, setTrainings] = useState<Training[]>([]);
  const [gyms, setGyms] = useState<Gym[]>([]);
  const [coaches, setCoaches] = useState<Coach[]>([]);
  const [disciplines, setDisciplines] = useState<Discipline[]>([]);
  const [plans, setPlans] = useState<Plan[]>([]);
  const trialPlan = plans.find((plan) => planKind(plan) === "trial");
  const [gallery, setGallery] = useState<GalleryPhoto[]>([]);
  const [organization, setOrganization] = useState<ClubProfile>({ name: GYM_NAME, city: "", description: "", phone: "" });
  const [siteCatalog, setSiteCatalog] = useState<SiteCatalog>(EMPTY_SITE_CATALOG);
  const [documents, setDocuments] = useState<ClubDocument[]>([]);
  const hasDocuments = documents.length > 0;
  const clubNav: [string, Page][] = hasDocuments ? [...NAV, ["Документы", "/documents"]] : NAV;
  const [agreements, setAgreements] = useState<TrainingAgreements | null>(null);
  const [accountLoginRequired, setAccountLoginRequired] = useState(false);
  const [account, setAccount] = useState<ClientAccount>();
  const [exceptions, setExceptions] = useState<Record<string, boolean>>({});
  const [bookingSelection, setBookingSelection] = useState<BookingSelection>();
  const [scheduleReturn, setScheduleReturn] = useState("");
  const [scheduleLoading, setScheduleLoading] = useState(true);
  const [scheduleError, setScheduleError] = useState("");
  const [managementState, setManagementState] = useState<"loading" | "ready" | "error">("loading");
  const [managementError, setManagementError] = useState("");
  const [managementNeedsLogin, setManagementNeedsLogin] = useState(false);
  const [managementRetry, setManagementRetry] = useState(0);
  const [managementDate, setManagementDate] = useState(today);
  useEffect(() => {
    if (isAdmin) return;
    const controller = new AbortController();
    setScheduleError("");
    setScheduleLoading(true);
    const loadCatalog = async () => {
      try {
        const response = await fetch(`/api/v1/sport/organizations/${encodeURIComponent(GYM_SLUG)}/catalog`, {
          signal: controller.signal,
          cache: "no-cache",
        });
        if (!response.ok) throw new Error("Не удалось загрузить данные клуба");
        const data = await response.json();
        if (controller.signal.aborted) return;
        setOrganization(data.organization);
        setGyms(data.venues.map((item: Gym) => ({ ...item, disciplines: data.disciplines.map((d: Discipline) => d.key) })));
        setCoaches(data.coaches);
        setDisciplines(data.disciplines);
        setPlans(data.plans);
        setGallery(data.gallery);
        setDocuments(data.documents ?? []);
        setAgreements(data.agreements ?? null);
        setTrainings(data.trainings);
        setExceptions(data.exceptions);
      } catch (error) {
        if (!controller.signal.aborted) {
          setScheduleError(error instanceof Error ? error.message : "Не удалось загрузить данные клуба");
        }
      } finally {
        if (!controller.signal.aborted) setScheduleLoading(false);
      }
    };
    void loadCatalog();
    return () => controller.abort();
  }, [isAdmin, page === "/prices" || page === "/buy"]);
  useEffect(() => {
    if (page !== "/account" && page !== "/buy" && page !== "/book") return;
    const controller = new AbortController();
    const loadAccount = async () => {
      try {
        const response = await fetch(`/api/v1/sport/organizations/${encodeURIComponent(GYM_SLUG)}/account`, { signal: controller.signal, cache: "no-store" });
        if (response.status === 401) {
          setAccountLoginRequired(true);
          setAccount(undefined);
          return;
        }
        if (!response.ok) throw new Error("Не удалось загрузить историю заявок");
        const data = await response.json();
        if (controller.signal.aborted) return;
        setBookings(data.bookings);
        setAccount(data);
        setAccountLoginRequired(false);
      } catch (error) {
        if (!controller.signal.aborted && page !== "/book") {
          setScheduleError(error instanceof Error ? error.message : "Не удалось загрузить историю заявок");
        }
      }
    };
    void loadAccount();
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void loadAccount();
    }, 20000);
    return () => { clearInterval(timer); controller.abort(); };
  }, [page]);
  useEffect(() => {
    if (page !== "/admin") return;
    const controller = new AbortController();
    const loadManagement = async (refresh = false) => {
      if (!refresh) {
        setManagementState("loading");
        setManagementError("");
        setManagementNeedsLogin(false);
      }
      try {
        const response = await fetch(
          `/api/v1/sport/organizations/${encodeURIComponent(GYM_SLUG)}/manage?include_payments=false&include_hidden_plans=true`,
          { signal: controller.signal },
        );
        if (response.status === 401) {
          setManagementNeedsLogin(true);
          setManagementError("Сессия завершилась. Войдите, чтобы открыть панель клуба.");
          setManagementState("error");
          throw new Error("Сессия завершилась. Войдите, чтобы открыть панель клуба.");
        }
        if (response.status === 403 && refresh) {
          setManagementError("Доступ к панели клуба изменился.");
          setManagementState("error");
          return;
        }
        if (response.status === 403) {
          throw new Error("У вашего аккаунта нет доступа к панели этого клуба.");
        }
        if (!response.ok) {
          const requestId = response.headers.get("X-Request-ID");
          throw new Error(requestId ? `Не удалось загрузить панель клуба. Код запроса: ${requestId}` : "Не удалось загрузить панель клуба. Попробуйте ещё раз.");
        }
        const data = await response.json() as Omit<SiteCatalog, "venues" | "disciplines" | "plans"> & {
          bookings: Booking[]; bookingCounts: { new: number; needsTime: number }; attention: { unmarked: number; unconverted: number; renewals: number }; payments: Payment[]; trainings: Training[]; exceptions: Record<string, boolean>;
          today: string; role: string; viewerName?: string; viewerId?: number; newTrialCount?: number; permissions: SportPermissions; canAssignPermissions: boolean;
          agreements?: TrainingAgreements | null;
          team: StaffMember[]; coaches: Coach[]; organization: typeof organization;
          venues: { id: number; name: string; address: string; description: string; hours: string; photo_url?: string | null; photos?: string[] }[];
          disciplines: { id: number; name: string; description: string; level: string; photo_url?: string | null }[];
          plans: (Omit<Plan, "id"> & { id: number; code: string })[];
        };
        if (controller.signal.aborted) return;
        setBookings(data.bookings);
        if (data.bookingCounts) setBookingCounts(data.bookingCounts);
        if (data.attention) setAttention(data.attention);
        setNewTrialCount(data.newTrialCount ?? 0);
        setTrainings(data.trainings);
        setExceptions(data.exceptions);
        setManagementRole(data.role);
        setManagementViewer(data.viewerName || "Сотрудник клуба");
        setManagementViewerId(data.viewerId);
        setManagementPermissions(data.permissions);
        setCanAssignPermissions(data.canAssignPermissions);
        setManagementTeam(data.team ?? []);
        setAgreements(data.agreements ?? null);
        setManagementDate(data.today ?? today());
        setOrganization(data.organization);
        setSiteCatalog({ venues: data.venues, disciplines: data.disciplines, plans: data.plans, gallery: data.gallery });
        setCoaches(data.coaches ?? []);
        const disciplines = data.disciplines.map((item) => ({ key: item.name, name: item.name, text: item.description, level: item.level, photo: item.photo_url }));
        setDisciplines(disciplines);
        setGyms(data.venues.map((item) => ({ ...item, id: String(item.id), note: item.description,
          photo: item.photo_url, photos: item.photos, disciplines: disciplines.map((discipline) => discipline.key) })));
        setPlans(data.plans.filter(item => item.is_active !== false).map((item) => ({ ...item, id: item.code })));
        setManagementState("ready");
      } catch (error) {
        if (!refresh && !controller.signal.aborted) {
          setManagementError(error instanceof Error
            ? error.message
            : "Не удалось загрузить панель клуба. Попробуйте ещё раз.");
          setManagementState("error");
        }
      }
    };
    const initial = loadManagement();
    let refreshing = false;
    const timer = window.setInterval(async () => {
      if (refreshing || document.visibilityState !== "visible") return;
      refreshing = true;
      try { await initial; await loadManagement(true); } finally { refreshing = false; }
    }, 20000);
    return () => { clearInterval(timer); controller.abort(); };
  }, [page, managementRetry]);
  const [managementRole, setManagementRole] = useState("");
  const [managementViewer, setManagementViewer] = useState("");
  const [managementViewerId, setManagementViewerId] = useState<number>();
  const [newTrialCount, setNewTrialCount] = useState(0);
  const [managementPermissions, setManagementPermissions] = useState<SportPermissions>({});
  const [canAssignPermissions, setCanAssignPermissions] = useState(false);
  const [managementTeam, setManagementTeam] = useState<StaffMember[]>([]);

  const go = (p: Page) => {
    if (CABINET_RETURN) {
      location.assign(`${APP_BASE_PATH}${p === "/" ? "" : p}`);
      return;
    }
    history.pushState({}, "", `${APP_BASE_PATH}${p === "/" ? "" : p}`);
    setPage(p);
    setMenu(false);
    scrollTo(0, 0);
  };
  useEffect(() => {
    const f = () => setPage(currentPage());
    addEventListener("popstate", f);
    return () => removeEventListener("popstate", f);
  }, []);

  const book = (b: Partial<Booking> = {}) => location.assign(bookingPath(b));
  const choosePlan = (plan: Plan) => {
    if (/сертификат/i.test(plan.name)) {
      location.assign(`${APP_BASE_PATH}/buy?tariff=${encodeURIComponent(plan.id)}`);
    } else if (planKind(plan) === "individual") setIndividual({ plan });
    else if (planKind(plan) === "trial") book({ kind: "Пробное", plan });
    else location.assign(`${APP_BASE_PATH}/buy?tariff=${encodeURIComponent(plan.id)}`);
  };
  const publicOrganization = IS_SPARTA && organization.name.toLocaleLowerCase("ru") === "спарта плюс"
    ? { ...organization, name: GYM_NAME }
    : organization;
  const clubLogo = organization.logo_url && !(IS_SPARTA && organization.logo_url === "/static/sport/sparta/sparta-logo.png")
    ? organization.logo_url : GYM_LOGO;
  const publicGallery = GYM_SLUG === "sparta" ? gallery.map((photo) => photo.src === "/photos/disciplines/self-defense-01.png"
    ? { ...photo, src: "/photos/disciplines/self-defense-02.png" } : photo) : gallery;
  const bookingQuery = new URLSearchParams(location.search);
  const linkedPlan = plans.find((plan) => plan.id === bookingQuery.get("tariff"));
  const bookingParticipant = account?.participants.find((item) => String(item.id) === bookingQuery.get("participant"));
  const requestedSession = bookingQuery.get("sessionId") || undefined;
  const requestedKind = bookingQuery.get("kind");
  const trialBooking = requestedKind === "Пробное" || (linkedPlan && planKind(linkedPlan) === "trial");
  const publicBooking: Partial<Booking> = {
    kind: IS_SPARTA || (requestedKind !== "Обычное" && trialBooking) ? "Пробное" : "Обычное",
    plan: IS_SPARTA && linkedPlan && planKind(linkedPlan) !== "trial" ? undefined : linkedPlan,
    sessionId: requestedSession,
    date: bookingQuery.get("date") || undefined,
    time: bookingQuery.get("time") || undefined,
    gym: bookingQuery.get("gym") || undefined,
    coach: bookingQuery.get("coach") || undefined,
    discipline: bookingQuery.get("discipline") || undefined,
    participantId: bookingParticipant?.id,
    participant: bookingParticipant?.kind,
    childName: bookingParticipant?.kind === "child" ? bookingParticipant.name : undefined,
    childAge: bookingParticipant?.age ? String(bookingParticipant.age) : undefined,
    name: account?.profile?.name || undefined,
    phone: account?.profile?.phone || undefined,
  };

  const bookedDate = publicBooking.date;
  const selectedSlotUnavailable = IS_SPARTA && page === "/book" && !scheduleLoading && !scheduleError
    && !!publicBooking.sessionId && !availableTrainingSlots(trainings, exceptions, publicBooking.kind)
      .some((slot) => slot.id === publicBooking.sessionId && slot.date === bookedDate);
  useEffect(() => {
    if (!selectedSlotUnavailable) return;
    const params = new URLSearchParams({ unavailable: "1" });
    if (bookedDate && calendarDate(bookedDate)) params.set("date", bookedDate);
    location.replace(`${APP_BASE_PATH}/schedule?${params}`);
  }, [selectedSlotUnavailable, bookedDate]);

  if (page === "/admin") {
    if (managementState !== "ready" || !managementRole) {
      const returnPath = ADMIN_WORKSPACE ? location.pathname + location.search : `${APP_BASE_PATH}/admin`;
      const loginHref = `/sport/login?redirect=${encodeURIComponent(returnPath)}`;
      return <>{ADMIN_WORKSPACE && <WorkspaceHeader />}
      <div className={`adm adm-loading-shell${ADMIN_WORKSPACE ? " adm-workspace" : ""}`}>
        <aside className="adm-side sport-admin-state__header">
          <div className="adm-logo">{GYM_LOGO && <img src={GYM_LOGO} alt="" />}<div>{GYM_NAME}<small>Кабинет клуба</small></div></div>
          <a className="adm-site-link" href={APP_BASE_PATH}>Открыть сайт клуба ↗</a>
        </aside>
        <main className="adm-main sport-admin-state">
        <section className="sport-admin-state__card">
          <p className="sport-admin-state__eyebrow">Руми Спорт · кабинет клуба</p>
          <h1>{managementState === "error" ? "Не удалось открыть кабинет" : "Загружаем кабинет"}</h1>
          {managementState === "loading"
            ? <p className="sport-admin-state__message" role="status"><span className="sport-admin-spinner" aria-hidden="true" /> Загружаем данные клуба…</p>
            : <p className="sport-admin-state__message" role="alert">{managementError}</p>}
          <div className="sport-admin-state__actions">
            {managementState === "error" && (
              <button
                type="button"
                className="btn btn-red"
                onClick={() => setManagementRetry((attempt) => attempt + 1)}
              >
                Повторить
              </button>
            )}
            {managementNeedsLogin && <a className="btn btn-black" href={loginHref}>Войти</a>}
            <a className="sport-admin-state__link" href={APP_BASE_PATH}>На страницу клуба</a>
          </div>
        </section>
      </main></div></>;
    }
    return <>{ADMIN_WORKSPACE && <WorkspaceHeader />}
    <Admin key={`${GYM_SLUG}:${managementViewerId}`}
      bookings={bookings} setBookings={setBookings} bookingCounts={bookingCounts} attention={attention}
      trainings={trainings} setTrainings={setTrainings}
      exceptions={exceptions} setExceptions={setExceptions}
      gyms={gyms} coaches={coaches} disciplines={disciplines} plans={plans}
      setCoaches={setCoaches}
      role={managementRole} viewerName={managementViewer} viewerId={managementViewerId} newTrialCount={newTrialCount} slug={GYM_SLUG} team={managementTeam}
      permissions={managementPermissions} canAssignPermissions={canAssignPermissions}
      setTeam={setManagementTeam} organization={organization} clubLogo={clubLogo} onProfileSaved={setOrganization}
      agreements={agreements} onAgreementsSaved={(data) => { setAgreements(data.agreements); setDocuments(data.documents.filter((item) => item.published !== false)); }}
      siteCatalog={siteCatalog} onSiteSaved={(catalog) => {
        setSiteCatalog({ venues: catalog.venues, disciplines: catalog.disciplines, plans: catalog.plans, gallery: catalog.gallery });
        const updated = catalog.disciplines.map((item) => ({ key: item.name ?? "", name: item.name ?? "", text: item.description ?? "", level: item.level ?? "", photo: item.photo_url }));
        setDisciplines(updated);
        setGyms(catalog.venues.map((item) => ({ id: String(item.id), name: item.name ?? "", address: item.address ?? "", note: item.description ?? "",
          hours: item.hours ?? "", photo: item.photo_url, photos: item.photos, disciplines: updated.map((discipline) => discipline.key) })));
        setPlans(catalog.plans.filter(item => item.is_active !== false).map((item) => ({ ...item, id: item.code ?? "", name: item.name ?? "", price: item.price ?? 0, unit: item.unit ?? "", items: item.items ?? [], featured: item.featured })));
      }} current={managementDate} onExit={() => {
        if (ADMIN_WORKSPACE) location.assign(APP_BASE_PATH);
        else go("/");
      }}
    /></>;
  }

  const cabinetTarget = clubCabinet(page);
  const authReturn = IS_SPARTA && page === "/book" ?
    (bookingSelection ? bookingPath({ ...publicBooking, ...bookingSelection }) : location.pathname + location.search) :
    IS_SPARTA && page === "/schedule" ? scheduleReturn || location.pathname + location.search : cabinetTarget;
  const accountHref = HAS_RUMI_SESSION ? cabinetTarget : `/sport/login?redirect=${encodeURIComponent(authReturn)}`;
  const accountLabel = HAS_RUMI_SESSION ? "Личный кабинет" : "Войти";
  const spartaAccountMenu = HAS_RUMI_SESSION && IS_SPARTA ? <details className="sparta-account-menu">
    <summary aria-label="Меню аккаунта"><span aria-hidden="true">{(account?.profile?.name || "Р").trim().charAt(0).toUpperCase() || "Р"}</span></summary>
    <div>
      <a href={spartaCabinetSection("profile", CABINET_RETURN ? undefined : cabinetTarget)}>Личный кабинет</a>
      <a href={spartaCabinetSection("athletes", CABINET_RETURN ? undefined : cabinetTarget)}>Спортсмены</a>
      <a href={spartaCabinetSection("training", CABINET_RETURN ? undefined : cabinetTarget)}>Мои тренировки</a>
      {CAN_OPEN_PANEL && <a href={`${APP_BASE_PATH}/admin`}>Панель клуба</a>}
      <a href="/sport/logout?club=sparta">Выйти</a>
    </div>
  </details> : null;
  const spartaFlow = IS_SPARTA && ["/book", "/buy", "/account"].includes(page);

  return (
    <>
      {spartaFlow ? <header className="sparta-checkout-header">
        <a href={APP_BASE_PATH}>{clubLogo && <img src={clubLogo} alt="" />}СПАРТА</a>
        <div className="sparta-flow-header-actions"><a className="sparta-flow-site" href={APP_BASE_PATH}>На сайт клуба <Arrow /></a>{page === "/account" && spartaAccountMenu}</div>
      </header> : CABINET_RETURN ? <header className={IS_SPARTA ? "sparta-cabinet-header sparta-athlete-header" : "sparta-cabinet-header"}>
        <nav aria-label={IS_SPARTA ? "Кабинет Спарты" : "Кабинет Руми Спорт"}>
          <a className="sparta-cabinet-brand" href={IS_SPARTA ? `${APP_BASE_PATH}/account` : "/sport/"}>
            {clubLogo && <img src={clubLogo} alt="" />}
            <span>{!IS_SPARTA && <>Руми Спорт <i aria-hidden="true">|</i> </>}<strong>{publicOrganization.name}</strong></span>
          </a>
          {spartaAccountMenu || <><a href="/sport/bookings">Все спортивные записи</a>
            {CAN_OPEN_PANEL && <a href={`${APP_BASE_PATH}/admin`}>Перейти на панель клуба</a>}</>}
          {IS_SPARTA ? <div className="sparta-cabinet-links">
            {CAN_OPEN_PANEL && <a className="btn btn-white-line" href={`${APP_BASE_PATH}/admin`}>Панель клуба</a>}
            <a href={CABINET_RETURN} className="sparta-back-to-club">На сайт клуба ↗</a>
          </div> : <a href={CABINET_RETURN} className="btn btn-red">Вернуться на сайт клуба</a>}
        </nav>
      </header> : <header className={`hdr${solid || menu || page !== "/" ? " solid" : ""}${IS_SPARTA ? " sparta-header" : ""}`}>
        <div className="hdr-brand">
          <button className="hdr-logo" onClick={() => go("/")}>
            {clubLogo && <img src={clubLogo} alt="" />}
            <span>{publicOrganization.name}</span>
          </button>
          {IS_SPARTA && <a className="sparta-catalog-link" href="/sport/clubs">К каталогу клубов</a>}
          {!IS_SPARTA && <nav className="direction-switch" aria-label="Направление Руми">
            <a href="/directions/beauty">Красота</a>
            <a href="/sport/" aria-current="true">Спорт</a>
          </nav>}
        </div>
        <nav id="site-navigation" aria-label="Основная навигация" className={menu ? "hdr-nav open" : "hdr-nav"}>
          {clubNav.map(([t, p]) => (
            <button key={p} className={page === p ? "on" : ""} aria-current={page === p ? "page" : undefined} onClick={() => go(p)}>
              {t}
            </button>
          ))}
          <a className="hdr-staff-m sport-club-account-menu" href={accountHref}>{accountLabel}</a>
        </nav>
        <div className="hdr-right">
          <a className="btn btn-red hdr-cta sport-club-account-link" href={accountHref}>{accountLabel}</a>
          {page === "/account" && spartaAccountMenu}
          <button className="hdr-burger" onClick={() => setMenu(!menu)} aria-label={menu ? "Закрыть меню" : "Открыть меню"} aria-expanded={menu} aria-controls="site-navigation">
            {menu ? <Close /> : <span />}
          </button>
        </div>
      </header>}

      {page === "/" && <Home go={go} book={book} trial={trialPlan} onTrial={choosePlan} onIndividual={() => setIndividual({})} organization={publicOrganization} gyms={gyms} gallery={gallery} hasDocuments={hasDocuments} />}
      {page === "/gyms" && (IS_SPARTA ? <SpartaGyms book={book} gyms={gyms} city={organization.city || GYM_CITY} /> : <Gyms book={book} go={go} gyms={gyms} city={organization.city} />)}
      {page === "/coaches" && (IS_SPARTA ? <SpartaCoaches coaches={coaches} loading={scheduleLoading} error={scheduleError} /> : <Coaches book={book} coaches={coaches} trainings={trainings} exceptions={exceptions} scheduleLoading={scheduleLoading} scheduleError={scheduleError} />)}
      {page === "/disciplines" && <Disciplines book={book} disciplines={disciplines} />}
      {page === "/schedule" && <Schedule book={book} gyms={gyms} coaches={coaches} trainings={trainings} exceptions={exceptions} scheduleLoading={scheduleLoading} scheduleError={scheduleError} onReturnChange={setScheduleReturn} />}
      {page === "/gallery" && <Gallery gallery={publicGallery} organization={publicOrganization.name} />}
      {page === "/documents" && <SpartaDocuments documents={documents} loading={scheduleLoading} error={scheduleError} />}
      {page === "/prices" && <Prices choose={choosePlan} individual={() => setIndividual({})} plans={plans} />}
      {page === "/book" && (scheduleLoading || selectedSlotUnavailable) && <main className="sport-public-flow"><p role="status">Загружаем занятия…</p></main>}
      {page === "/book" && scheduleError && <main className="sport-public-flow"><p role="alert">{scheduleError}</p><a href={location.pathname + location.search}>Повторить загрузку</a></main>}
      {page === "/buy" && <BuyPage plans={plans} loading={scheduleLoading} account={account} refresh={async () => setAccount(await sportRequest<ClientAccount>(GYM_SLUG, "/account"))} loginRequired={accountLoginRequired} error={scheduleError} exceptions={exceptions} book={book} />}
      {page === "/account" && <Account account={account} plans={plans} refresh={async () => setAccount(await sportRequest<ClientAccount>(GYM_SLUG, "/account"))} book={book} loginRequired={accountLoginRequired} error={scheduleError} exceptions={exceptions} contactUrl={organization.telegram_url} />}

      {IS_SPARTA && page === "/prices" && <footer className="sparta-prices-footer">
        <a href={APP_BASE_PATH}>Спарта / {organization.city}</a><a href="/sport/">Платформа Руми</a>
      </footer>}
      {!CABINET_RETURN && page !== "/book" && page !== "/buy" && !(IS_SPARTA && ["/prices", "/account"].includes(page)) && <footer className="ftr">
        <div className="ftr-top">
          <div className="ftr-big">
            {IS_SPARTA && clubLogo && <img src={clubLogo} alt="" loading="lazy" />}
            {publicOrganization.name}
          </div>
          <button className="btn btn-red" onClick={() => book()}>
            {IS_SPARTA ? "Запись на пробную тренировку" : "Запись на тренировку"} <Arrow />
          </button>
        </div>
        <div className="ftr-cols">
          <div>
            <b>Залы</b>
            {gyms.map((g) => (
              <p key={g.id}>{g.address}</p>
            ))}
          </div>
          <div>
            <b>Разделы</b>
            {clubNav.map(([t, p]) => (
              <button key={p} onClick={() => go(p)}>
                {t}
              </button>
            ))}
          </div>
          <div>
            <b>Связь</b>
            {organization.phone && <p><a href={`tel:${organization.phone}`}>{organization.phone}</a></p>}
            {organization.email && <p><a href={`mailto:${organization.email}`}>{organization.email}</a></p>}
            {organization.vk_url && <p><a href={organization.vk_url} target="_blank" rel="noreferrer">ВКонтакте</a></p>}
            {organization.telegram_url && <p><a href={organization.telegram_url} target="_blank" rel="noreferrer">Telegram</a></p>}
          </div>
          <div>
            <b>Клуб</b>
            <p>{organization.city} · спортивный клуб</p>
            {organization.address && <p>{organization.address}</p>}
            <button onClick={() => go("/account")}>Мой кабинет</button>
          </div>
        </div>
        {IS_SPARTA && <p className="sparta-platform-credit">Сайт создан на платформе <a href="https://rrumi.ru/sport/" target="_blank" rel="noopener noreferrer">Руми Спорт</a></p>}
      </footer>}


      {individual && <IndividualBooking plan={individual.plan} coaches={coaches} agreements={agreements} onClose={() => setIndividual(null)} />}
      {(bookingFor || (page === "/book" && !scheduleLoading && !scheduleError && !selectedSlotUnavailable)) && (
        <BookingModal
          key={location.pathname + location.search + (page === "/book" ? `${account?.profile?.phone ?? ""}:${bookingParticipant?.id ?? ""}` : "")}
          initial={bookingFor ?? { ...publicBooking, ...bookingSelection }}
          onSelectionChange={IS_SPARTA && page === "/book" ? setBookingSelection : undefined}
          inline={page === "/book"}
          allowTimeRequests={organization.allow_time_requests !== false}
          agreements={agreements}
          trainings={trainings}
          gyms={gyms}
          exceptions={exceptions}
          onClose={() => page === "/book" ? location.assign(APP_BASE_PATH) : setBookingFor(null)}
          onSubmit={async (b) => {
            const consentVersion = document.querySelector<HTMLMetaElement>('meta[name="consent-version"]')?.content ?? "";
            const response = await fetch(`/api/v1/sport/organizations/${encodeURIComponent(GYM_SLUG)}/bookings`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                request_key: b.requestKey,
                name: b.name,
                phone: b.phone,
                email: b.email || null,
                experience: b.experience || null,
                kind: b.kind,
                plan_code: b.plan?.id,
                participant: b.participant,
                participant_id: b.participantId || undefined,
                child_name: b.childName || null,
                child_age: b.participant === "child" ? Number(b.childAge) : null,
                training_id: b.sessionId || null,
                booking_date: b.date || null,
                gym: b.gym,
                discipline: b.discipline,
                pd_consent: b.pdConsent,
                statement_consent: b.statementConsent,
                statement_version: b.statementVersion,
                consent_version: consentVersion,
              }),
            });
            const result = await response.json().catch(() => null) as {
              booking_id?: unknown;
              detail?: unknown;
            } | null;
            if (!response.ok) {
              const detail = typeof result?.detail === "string"
                ? result.detail
                : Array.isArray(result?.detail)
                  ? result.detail.map((item) => item?.msg).filter(Boolean).join(" ")
                  : "";
              throw new Error(detail || "Не удалось отправить заявку");
            }
            if (typeof result?.booking_id !== "number") {
              throw new Error("Сервер не подтвердил сохранение заявки");
            }
            setBookings((items) => [
              { ...b, id: String(result.booking_id), status: "new" },
              ...items,
            ]);
            return result.booking_id;
          }}
        />
      )}
    </>
  );
}

/* ---------------- pages ---------------- */

type Book = (b?: Partial<Booking>) => void;

function AthleteMeasurements({ athlete }: { athlete?: Participant }) {
  return <>
    <label>Рост, см<input type="number" step=".1" min=".1" max="300" name="height_cm" defaultValue={athlete?.height_cm} /></label>
    <label>Вес, кг<input type="number" step=".1" min=".1" max="600" name="weight_kg" defaultValue={athlete?.weight_kg} /></label>
  </>;
}

function BookingSuccess({ id, name, activity, gym, date, time, staffClose }: {
  id: number; name: string; activity: string; gym?: string; date?: string; time?: string; staffClose?: () => void;
}) {
  const cabinet = new URL(clubCabinet("/account"), location.origin);
  cabinet.searchParams.set("booking", String(id));
  const target = cabinet.pathname + cabinet.search;
  return <div className="sport-booking-success">
    <p role="status"><strong>{date && time ? "Ожидает подтверждения клуба" : "Клуб предложит время"}</strong></p>
    <dl>
      <div><dt>Участник</dt><dd>{name}</dd></div>
      <div><dt>Занятие</dt><dd>{activity}</dd></div>
      {gym && <div><dt>Зал</dt><dd>{gym}</dd></div>}
      {date && time && <div><dt>Дата и время</dt><dd>{fmtDueDate(date)} · {time}</dd></div>}
    </dl>
    {staffClose ? <button className="btn btn-black" onClick={staffClose}>Готово</button> : <>
      <a className="btn btn-red" href={target}>Посмотреть статус заявки <Arrow /></a>
      <p>{HAS_RUMI_SESSION ? "Заявка доступна в аккаунте с номером телефона, который указали при записи."
        : "Войдите или зарегистрируйтесь с номером телефона, который указали при записи."}</p>
    </>}
  </div>;
}

function bookingStatus(item: Booking) {
  if (item.status === "new") return item.date && item.time && item.time !== "По согласованию" ? "Ожидает подтверждения клуба" : "Клуб предложит время";
  if (item.status === "confirmed") return "Подтверждена клубом";
  return STATUS[item.status];
}

function invoiceStatus(payment: Payment) {
  return payment.status === "paid" ? "Оплачено" : payment.reviewRequestedAt ? "На проверке" : "Ожидает оплаты";
}

function membershipState(membership: ClientMembership, asOf: string) {
  return membership.membershipStatus ?? (membership.payment?.status !== "paid" ? "inactive"
    : membership.startsOn > asOf ? "upcoming" : !membership.endsOn ? "undated"
    : membership.endsOn < asOf ? "expired" : "active");
}

function Home({ go, book, trial, onTrial, onIndividual, organization, gyms, gallery, hasDocuments }: {
  go: (p: Page) => void; book: Book; trial?: Plan; onTrial: (plan: Plan) => void; onIndividual: () => void;
  organization: ClubProfile; gyms: Gym[]; gallery: GalleryPhoto[]; hasDocuments: boolean;
}) {
  const reasonPhotos = IS_SPARTA
    ? ["beginners", "age-groups", "self-defense"].map((name) => `${SPARTA_HOME_PHOTOS}/${name}.webp`)
    : gallery.slice(0, 3).map((photo) => photo.src);
  const reasons = GYM_SLUG === "sparta"
    ? [
        ["01", "Начать можно с нуля", "Новички занимаются в отдельных группах, без давления.", reasonPhotos[0] ?? ""],
        ["02", "Группы по возрасту", "Занятия для детей, подростков и взрослых.", reasonPhotos[1] ?? ""],
        ["03", "Самооборона", "Учимся защищать себя и близких.", reasonPhotos[2] ?? ""],
      ]
    : [
        ["01", "Начать можно с нуля", "Тренер поможет выбрать подходящую группу и нагрузку.", reasonPhotos[0] ?? ""],
        ["02", "Группы для разных возрастов", "Уточните подходящее расписание у клуба.", reasonPhotos[1] ?? ""],
        ["03", "Техника и физическая подготовка", "Развивайте навыки и уверенность на тренировках.", reasonPhotos[2] ?? ""],
      ];
  return (
    <main className={IS_SPARTA ? "sparta-home" : undefined}>
      <Photo
        id="hero"
        label={IS_SPARTA ? "Команда клуба «Спарта»" : `Фото клуба ${organization.name}`}
        size="2400 × 1400"
        className="cover cover-hero"
        srcOverride={organization.cover_url || (IS_SPARTA ? `${SPARTA_HOME_PHOTOS}/team.webp` : gallery[0]?.src)}
        ignoreDefault
      >
        {IS_SPARTA ? (
          <h1 className="cover-title">Здесь куют <span>характер</span></h1>
        ) : (
          <>
            <p className="tag tag-light">{organization.city}</p>
            <h1 className="cover-title">{organization.name}</h1>
          </>
        )}
        <div className="cover-foot">
          <p>{organization.description || (IS_SPARTA ? "Клуб единоборств в Томске для детей, подростков и взрослых." : "")}</p>
          <div className="row">
            {(!IS_SPARTA || trial) && <button className="btn btn-red" onClick={() => trial ? onTrial(trial) : book({ kind: "Пробное" })}>
              Пробная тренировка <Arrow />
            </button>}
            {IS_SPARTA && <a className="btn btn-white-line" href={APP_BASE_PATH + "/prices"}>Купить абонемент <Arrow /></a>}
            <button className="btn btn-white-line" onClick={() => go("/schedule")}>
              Расписание
            </button>
          </div>
        </div>
      </Photo>

      <section className="club-overview" aria-labelledby="club-overview-title">
        <div className="club-overview-copy">
          <p className="tag">О клубе / {organization.city || GYM_CITY}</p>
          <h2 id="club-overview-title">{IS_SPARTA ? <>Томский клуб <br />единоборств с 2002 года</> : "О клубе"}</h2>
          {GYM_SLUG === "sparta" && <p>В «Спарте» тренируются дети с пяти лет, подростки и взрослые. В 2007 году клуб помог открыть в ТУСУРе школу дзю-дзютцу и студенческую специализацию «Самооборона». Спортсмены клуба выступают за сборную Томской области по грэпплингу и боевому дзю-дзютцу.</p>}
          <p>Можно прийти без опыта. На первой тренировке познакомитесь с тренером, попробуете занятия и вместе подберёте группу.</p>
          <button className="link" onClick={() => go("/coaches")}>Познакомиться с тренерами <Arrow /></button>
        </div>
        <div className="club-start">
          {!IS_SPARTA && <p className="tag">Первая тренировка</p>}
          <h3>{IS_SPARTA ? <>Начать проще, чем<br />кажется</> : <>Начать проще,<br />чем кажется.</>}</h3>
          <ol>
            <li><span>01</span><div><b>Выберите удобный зал</b><p>{GYM_SLUG === "sparta" ? "Три площадки и вечерние занятия по расписанию." : `${venueCount(gyms.length)} клуба с расписанием занятий.`}</p></div></li>
            <li><span>02</span><div><b>Оставьте имя и телефон</b><p>{IS_SPARTA ? "С вами свяжутся для подтверждения записи." : "Администратор свяжется с вами и подтвердит запись."}</p></div></li>
            <li><span>03</span><div><b>Приходите попробовать</b><p>Спортивная форма, вода и желание начать. Пробное занятие бесплатно.</p></div></li>
          </ol>
          {IS_SPARTA ? <a className="btn btn-red" href={APP_BASE_PATH + "/prices"}>Цены и абонементы <Arrow /></a>
            : <button className="btn btn-red" onClick={() => book()}>Выбрать тренировку <Arrow /></button>}
        </div>
      </section>

      <section className={`why-sparta${IS_SPARTA ? " why-sparta-brand" : ""}`} aria-labelledby="why-gym-title">
        {IS_SPARTA && <h2 className="why-title" id="why-gym-title">Почему Спарта?</h2>}
        {!IS_SPARTA && <div className="why-gallery" aria-hidden="true">
          {reasonPhotos.map((photo) => <img key={photo} src={photo} alt="" loading="lazy" decoding="async" />)}
        </div>}
        <div className="why-content">
          {!IS_SPARTA && <h2 className="tag tag-light why-title" id="why-gym-title">Почему {GYM_NAME}</h2>}
          <div className="reasons-over">
            {reasons.map(([n, h, p, photo]) => (
              <article className="why-reason" key={n}>
                {photo && <img className="why-mobile-photo" src={photo} alt="" loading="lazy" decoding="async" />}
                <div className="why-reason-copy">
                  <b>{n}</b>
                  <h3>{h}</h3>
                  <p>{p}</p>
                </div>
              </article>
            ))}
          </div>
        </div>
      </section>

      {IS_SPARTA && <h2 className="sparta-home-strip" id="sparta-info-title">Информация</h2>}
      <section className="tiles" aria-labelledby={IS_SPARTA ? "sparta-info-title" : undefined} aria-label={IS_SPARTA ? undefined : "О клубе"}>
        {(
          [
            [IS_SPARTA ? "Наши залы" : "Залы", venueCount(gyms.length), "/gyms", "gym_irk", "gyms"],
            ["Тренеры", "Команда клуба", "/coaches", "coach_0", "coaches"],
            ["Направления", "Чему мы учим", "/disciplines", "disc_0", "disciplines"],
            ...(IS_SPARTA && hasDocuments ? [["Документы", "", "/documents", "documents", "team"]] : []),
          ] as [string, string, Page, string, string][]
        ).map(([t, s, p, id, photo]) => (
          <button key={p} className="tile" onClick={() => go(p)}>
            <Photo id={id} label={t} size="1200 × 1500" className="tile-ph" srcOverride={IS_SPARTA ? `${SPARTA_HOME_PHOTOS}/${photo}.webp` : undefined} ignoreDefault={!IS_SPARTA}>
              {!IS_SPARTA && <p className="tag tag-light">{s}</p>}
              <div className="tile-cap">
                <h3>{t}</h3>
                <span className="round">
                  <Arrow />
                </span>
              </div>
            </Photo>
          </button>
        ))}
      </section>

      {IS_SPARTA && !!organization.partners?.length && <section className="sparta-partners" aria-labelledby="sparta-partners-title">
        <h2 id="sparta-partners-title">Партнёры клуба</h2>
        <ul>{organization.partners.map((partner, index) => <li key={index}>
          <a href={partner.website_url} target="_blank" rel="noopener noreferrer">
            <img src={partner.logo_url} alt="" loading="lazy" decoding="async" />
            <span>{partner.name}</span>
          </a>
        </li>)}</ul>
      </section>}

      <section className="club-booking">
        <div>
          <h2>{IS_SPARTA ? "Тренировки и абонементы" : "Первая тренировка"}</h2>
        </div>
        <div className="club-booking-actions">
          {IS_SPARTA ? <>
            {trial && <button className="btn btn-red" onClick={() => onTrial(trial)}>
              Записаться на пробную тренировку <Arrow />
            </button>}
            <a className="btn btn-black" href={APP_BASE_PATH + "/prices"}>Купить абонемент <Arrow /></a>
            <button className="btn btn-black" onClick={onIndividual}>Записаться индивидуально <Arrow /></button>
          </> : <>
          <button className="btn btn-red" onClick={() => go("/schedule")}>Записаться на тренировку <Arrow /></button>
          <button className="btn btn-black" onClick={onIndividual}>Записаться индивидуально</button>
          {trial && <button className="btn btn-black" onClick={() => onTrial(trial)}>
            Записаться на пробную тренировку · {trial.price === 0 ? "бесплатно" : rub(trial.price)}
          </button>}
          <a className="btn btn-black" href={`/sport/register?redirect=${encodeURIComponent(clubCabinet("/"))}`}>Зарегистрироваться</a>
          </>}
        </div>
      </section>
    </main>
  );
}

function PageHead({ title, text }: { id: string; title: string; text: string }) {
  if (IS_SPARTA && title !== "Личный кабинет") {
    return <header className="public-page-heading sparta-page-heading"><h1>{title}</h1></header>;
  }
  return <header className="section-heading public-page-heading"><h1>{title}</h1><p>{text}</p></header>;
}

function venuePhotos(gym: Gym): GalleryPhoto[] {
  return (gym.photos ?? (gym.photo ? [gym.photo] : [])).map((src) => ({ src, alt: `Фото зала · ${gym.address}` }));
}

function VenueMap({ city, address }: { city: string; address: string }) {
  const query = [city, address.split(" · ")[0]].filter(Boolean).join(", ");
  return <a className="btn btn-white-line sparta-venue-map" href={`https://2gis.ru/tomsk/search/${encodeURIComponent(query)}`} target="_blank" rel="noreferrer">
    <svg width="17" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><path d="M20 10c0 6-8 11-8 11S4 16 4 10a8 8 0 1 1 16 0Z" /><circle cx="12" cy="10" r="2.5" /></svg>
    На карте <Arrow />
  </a>;
}

function SpartaVenueCard({ gym, city, open }: { gym: Gym; city: string; open: (index: number) => void }) {
  const [selected, setSelected] = useState(0);
  const photos = venuePhotos(gym);
  const isIrkutsk = gym.address.includes("Иркутский");
  const currentIndex = photos.length ? selected % photos.length : 0;
  const photo = photos[currentIndex];
  const move = (step: number) => setSelected((index) => (index + step + photos.length) % photos.length);
  const title = gym.address.split(" · ")[0].replace(/^(пр\.|ул\.)\s*/u, "").replace(",", "");
  return <article className={`sparta-venue${isIrkutsk ? " sparta-venue-featured" : ""}`}>
    {photo && <SlidingImage src={photo.src} alt={photo.alt} className="ph-img" />}
    {photos.length > 1 && <div className="sparta-venue-arrows">
      <button type="button" aria-label={`Предыдущее фото: ${gym.address}`} onClick={() => move(-1)}><Chevron previous /></button>
      <button type="button" aria-label={`Следующее фото: ${gym.address}`} onClick={() => move(1)}><Chevron /></button>
    </div>}
    <div className="sparta-venue-copy">
      <h2>{title}</h2>
      <div>
        <button type="button" className="btn btn-red" onClick={() => open(currentIndex)}>Подробнее</button>
        <VenueMap city={city} address={gym.address} />
      </div>
    </div>
  </article>;
}

function SpartaGyms({ book, gyms, city }: { book: Book; gyms: Gym[]; city: string }) {
  const [openGym, setOpenGym] = useState<Gym | null>(null);
  const [selected, setSelected] = useState(0);
  const photos = openGym ? venuePhotos(openGym) : [];
  const details = openGym && <div className="sparta-venue-details">
    <h2>{openGym.address.includes("Иркутский") ? "Что есть в зале" : openGym.name}</h2>
    <p>{openGym.address}</p>
    {openGym.address.includes("Иркутский") ? <div className="sparta-venue-equipment">
      <h3>Три зоны с татами</h3>
      <ul><li>Мягкое татами для отработки бросков</li><li>Татами для борьбы в партере и в стойке</li><li>Зона самообороны</li></ul>
      <p>Зона с грушами для отработки ударной техники</p>
      <h3>Инвентарь</h3>
      <ul><li>Макивары</li><li>Палки для самообороны</li><li>Манекены для отработки бросков</li></ul>
      <p>Раздевалки и туалет</p>
    </div> : openGym.note && <p>{openGym.note}</p>}
    <div className="row">
      <VenueMap city={city} address={openGym.address} />
      <button className="btn btn-red" onClick={() => { setOpenGym(null); book({ gym: openGym.address }); }}>Записаться <Arrow /></button>
    </div>
  </div>;
  return <main className="sparta-venues">
    <PageHead id="gymsHead" title="Залы" text="" />
    <section className="sparta-venue-grid" aria-label="Площадки клуба">
      {gyms.map((gym) => <SpartaVenueCard key={gym.id} gym={gym} city={city} open={(index) => { setSelected(index); setOpenGym(gym); }} />)}
    </section>
    {openGym && <Modal centered className="gym-modal sparta-venue-modal" label={openGym.address} onClose={() => setOpenGym(null)}>
      {photos.length > 0 ? <PhotoGallery selected={selected} setSelected={setSelected} photos={photos} details={details}
        movePhoto={(step) => setSelected((index) => (index + step + photos.length) % photos.length)} /> : details}
    </Modal>}
  </main>;
}

function Gyms({ book, go, gyms, city }: { book: Book; go: (page: Page) => void; gyms: Gym[]; city: string }) {
  const [openGym, setOpenGym] = useState<Gym | null>(null);
  const [selected, setSelected] = useState(0);
  const photosFor = venuePhotos;
  const photos = openGym ? photosFor(openGym) : [];
  return (
    <main className="venue-page">
      <PageHead id="gymsHead" title="Залы" text={city ? `Адреса тренировочных площадок · ${city}` : "Адреса тренировочных площадок"} />
      <section className="venue-list" aria-label="Площадки клуба">
        {gyms.map((gym) => {
          const venuePhotos = photosFor(gym);
          return (
            <article className="venue-card" key={gym.id}>
              {venuePhotos[0] && (
                <button className="venue-photo" type="button" onClick={() => { setSelected(0); setOpenGym(gym); }} aria-label={`Открыть фотографии: ${gym.address}`}>
                  <img src={venuePhotos[0].src} alt={venuePhotos[0].alt} loading="lazy" decoding="async" />
                  <span>Фото зала <Arrow /></span>
                </button>
              )}
              <div className="venue-copy">
                <p className="tag">{gym.name}</p>
                <h2>{gym.address}</h2>
                {gym.note && <p>{gym.note}</p>}
                <div className="venue-actions">
                  <button className="btn btn-red" onClick={() => book({ gym: gym.address })}>Записаться <Arrow /></button>
                  <a className="link" href={`https://2gis.ru/search/${encodeURIComponent(`${city}, ${gym.address}`)}`} target="_blank" rel="noreferrer">Маршрут в 2ГИС <Arrow /></a>
                </div>
              </div>
            </article>
          );
        })}
      </section>
      <div className="venue-schedule"><button className="btn btn-black" onClick={() => go("/schedule")}>Расписание всех залов <Arrow /></button></div>
      {openGym && photos.length > 0 && (
        <Modal centered className="gym-modal" label="Фотографии зала" onClose={() => setOpenGym(null)}>
          <h2 className="m-title">{openGym.name}</h2>
          <PhotoGallery photos={photos} caption={openGym.address} selected={selected} setSelected={setSelected}
            movePhoto={(step) => setSelected((index) => (index + step + photos.length) % photos.length)} />
        </Modal>
      )}
    </main>
  );
}
function PhotoGallery({ selected, setSelected, movePhoto, photos, caption, details }: { selected: number; setSelected: (index: number) => void; movePhoto: (step: number) => void; photos: GalleryPhoto[]; caption?: string; details?: React.ReactNode }) {
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "ArrowLeft") movePhoto(-1);
      if (event.key === "ArrowRight") movePhoto(1);
    };
    addEventListener("keydown", onKeyDown);
    return () => removeEventListener("keydown", onKeyDown);
  }, [movePhoto]);
  const current = photos[selected];
  return (
    <div className="gym-gallery">
      {caption && <p className="m-note">{caption}</p>}
      <div className="gym-gallery-main">
        <SlidingImage src={current.src} alt={current.alt} />
        {photos.length > 1 && <>
          <button className="gym-photo-arrow gym-photo-prev" type="button" onClick={() => movePhoto(-1)} aria-label="Предыдущее фото"><Chevron previous /></button>
          <button className="gym-photo-arrow gym-photo-next" type="button" onClick={() => movePhoto(1)} aria-label="Следующее фото"><Chevron /></button>
        </>}
      </div>
      {details}
      <div className="gym-gallery-thumbs" aria-label="Выбор фотографии">
        {photos.map((photo, index) => (
          <button
            type="button"
            key={photo.src}
            aria-label={`Открыть фото ${index + 1}: ${photo.alt}`}
            aria-pressed={selected === index}
            onClick={() => setSelected(index)}
          >
            <img src={photo.src} alt="" loading="lazy" decoding="async" />
          </button>
        ))}
      </div>
      <p className="gym-gallery-count" aria-live="polite">Фото {selected + 1} из {photos.length}</p>
    </div>
  );
}

function coachPhoto(coach: Coach) {
  return GYM_SLUG === "sparta" && coach.photo === "/photos/coaches/dmitry.png"
    ? PHOTOS.coach_0 : coach.photo ?? undefined;
}

function SpartaCoaches({ coaches, loading, error }: { coaches: Coach[]; loading: boolean; error: string }) {
  return <main className="sparta-coaches-page">
    <PageHead id="coachesHead" title="Тренеры" text="" />
    {loading && <p className="schedule-note" role="status">Загружаем тренеров…</p>}
    {error && <p className="schedule-note" role="alert">{error}</p>}
    <section aria-label="Тренеры клуба">
      {coaches.map((coach, index) => <article className="sparta-coach" key={coach.id}>
        <Photo id={`coach_${index}`} label={coach.name} size="Квадратный портрет" className={`sparta-coach-photo${coach.name === "Давыдов Дмитрий Михайлович" ? " sparta-coach-photo-full" : ""}`} srcOverride={coachPhoto(coach)} ignoreDefault />
        <div className="sparta-coach-copy">
          <h2>{coach.name}</h2>
          <p className="sparta-coach-role">{coach.role}</p>
          {coach.exp && <p className="sparta-coach-rank">{coach.exp}</p>}
          {coach.about && <p className="sparta-coach-bio">{coach.about}</p>}
          <a className="btn btn-white-line" href={`${APP_BASE_PATH}/schedule?coach=${encodeURIComponent(coach.name)}`}>Расписание тренера</a>
        </div>
      </article>)}
    </section>
  </main>;
}

function Coaches({ book, coaches, trainings, exceptions, scheduleLoading, scheduleError }: { book: Book; coaches: Coach[]; trainings: Training[]; exceptions: Record<string, boolean>; scheduleLoading: boolean; scheduleError: string }) {
  const [selected, setSelected] = useState<number | null>(null);
  const coach = selected !== null ? coaches[selected] : null;
  const profile = coach ? { rank: coach.exp, about: coach.about } : null;
  const regular = coach ? trainings.filter((item) => item.active && item.coach === coach.name) : [];
  return (
    <main>
      <PageHead
        id="coachesHead"
        title="Тренеры"
        text="Тренеры клуба и их регулярное расписание."
      />
      {scheduleLoading && <p className="schedule-note" role="status">Загружаем расписание…</p>}
      {scheduleError && <p className="schedule-note" role="alert">{scheduleError}</p>}
      <section className="coach-roster" aria-label="Тренеры клуба">
        {coaches.map((c, i) => (
          <article className={`coach-card${GYM_SLUG === "sparta" && /руководитель клуба/i.test(c.role) ? " coach-card-lead" : ""}`} key={c.id}>
            <Photo id={`coach_${i}`} label={`Портрет: ${c.name}`} size="Квадратный портрет"
              className="coach-square" srcOverride={coachPhoto(c)} ignoreDefault />
            <div className="coach-card-copy">
              <p>{c.role}</p>
              <h2>{c.name}</h2>
              {c.exp && <p>{c.exp}</p>}
              <button className="link" onClick={() => setSelected(i)} aria-label={`Расписание тренера: ${c.name}`}>Расписание тренера <Arrow /></button>
            </div>
          </article>
        ))}
      </section>
      {coach && profile && selected !== null && <Modal centered className="coach-modal" onClose={() => setSelected(null)}>
        <div className="coach-profile-photo"><Photo id={`coach_${selected}`} label={coach.name} size="Квадратный портрет" className="coach-profile-image" srcOverride={coachPhoto(coach)} ignoreDefault /></div>
        <div className="coach-profile-copy"><p className="tag">Команда клуба</p><h2>{coach.name}</h2><p className="coach-profile-role">{coach.role}</p><p>{profile.about}</p>
          {profile.rank && <dl className="coach-credentials"><div><dt>Квалификация / опыт</dt><dd>{profile.rank}</dd></div></dl>}
          <h3>Где и когда тренирует</h3><div className="coach-profile-schedule">{regular.length ? regular.map((item) => <div key={item.id}><b>{item.days.slice().sort((a,b) => ((a + 6) % 7) - ((b + 6) % 7)).map((day) => ["Вс", "Пн", "Вт", "Ср", "Чт", "Пт", "Сб"][day]).join(" · ")}<span>{item.time}–{item.end}</span></b><p>{item.gym}</p></div>) : <p>Время занятий уточнит администратор.</p>}</div>
          <button className="btn btn-red" onClick={() => { const slot = upcomingSlots(trainings).find((item) => item.coach === coach.name && exceptions[`${item.date}:${item.id}`] !== false); setSelected(null); book(slot ? { coach: coach.name, sessionId: slot.id, discipline: slot.discipline, gym: slot.gym, date: slot.date, time: slot.time } : { coach: coach.name }); }}>Записаться к тренеру <Arrow /></button>
        </div>
      </Modal>}
    </main>
  );
}

const SPARTA_DISCIPLINE_PHOTOS: Record<string, { src: string; previous: string; author: string; source: string; commons?: boolean }> = {
  "Джиу-джитсу (CJJIF)": {
    src: "/photos/disciplines/jiu-jitsu-borba.webp", previous: "/photos/disciplines/jiu-jitsu-club.webp",
    author: "Jonathan Borba", source: "https://www.pexels.com/photo/two-men-practicing-jiu-jitsu-15545731/",
  },
  "Грэпплинг": {
    src: "/photos/disciplines/grappling-williams.webp", previous: "/photos/gyms/irk-club-3.jpg",
    author: "Duren Williams", source: "https://www.pexels.com/photo/two-men-wrestling-11392044/",
  },
  "ММА": {
    src: "/photos/disciplines/mma-bueno.webp", previous: "/photos/disciplines/mma-mmasters.webp",
    author: "Bruno Bueno", source: "https://www.pexels.com/photo/fighters-training-mixed-martial-arts-5424728/",
  },
  "Самбо": {
    src: "/photos/disciplines/sambo-schmittcharly.jpg", previous: "/photos/disciplines/sambo-club.webp",
    author: "Schmittcharly", source: "https://commons.wikimedia.org/wiki/File:Pose_sambo_combat.jpg", commons: true,
  },
};

function Disciplines({ book, disciplines }: { book: Book; disciplines: Discipline[] }) {
  return (
    <main>
      <PageHead
        id="disciplinesHead"
        title="Направления"
        text="Чему мы обучаем. Не знаете, что выбрать — приходите на пробное, тренер подскажет."
      />
      <section className="disc">
        {disciplines.map((d, i) => {
          const selection = IS_SPARTA ? SPARTA_DISCIPLINE_PHOTOS[d.key] : undefined;
          const credited = selection && (!d.photo || d.photo === selection.previous || d.photo === selection.src) ? selection : undefined;
          const photo = credited?.src || d.photo || (IS_SPARTA && d.key === "Самооборона" ? `${SPARTA_HOME_PHOTOS}/self-defense.webp` : undefined);
          return (
            <article className="discipline-row" key={d.key}>
              <Photo
                id={`disc_${i}`}
                label={d.name}
                size="1600 × 1200"
                className={`discipline-image${IS_SPARTA && ["Джиу-джитсу (CJJIF)", "Самбо"].includes(d.key) ? " discipline-image-full" : ""}`}
                srcOverride={photo}
                ignoreDefault
              />
              <div className="discipline-copy">
                {!IS_SPARTA && <p className="tag">{d.level}</p>}
                <h2>{d.name}</h2>
                <p>{d.text}</p>
                {credited && <p className="disc-credit">
                  Фото: <a href={credited.source} target="_blank" rel="noreferrer">{credited.author}</a>
                  {credited.commons ? <> · <a href="https://creativecommons.org/licenses/by-sa/4.0/" target="_blank" rel="noreferrer">CC BY-SA 4.0</a></> : " · Pexels"}
                  {d.key === "Джиу-джитсу (CJJIF)" && " · Иллюстрация тренировки по бразильскому джиу-джитсу"}
                </p>}
                <button className="btn btn-red" onClick={() => book({ discipline: d.key })}>
                  Записаться <Arrow />
                </button>
              </div>
            </article>
          );
        })}
      </section>
    </main>
  );
}

function Prices({ choose, individual, plans }: { choose: (p: Plan) => void; individual: () => void; plans: Plan[] }) {
  const [promotions, setPromotions] = useState<{ name: string; description: string; plans: string[]; variants: number[]; ends: string }[]>([]);
  useEffect(() => {
    if (!IS_SPARTA) return;
    const controller = new AbortController();
    sportRequest<typeof promotions>(GYM_SLUG, "/promotions", { signal: controller.signal }).then(setPromotions).catch(() => {});
    return () => controller.abort();
  }, []);
  const [quotes, setQuotes] = useState<Record<string, MembershipQuote>>({});
  useEffect(() => {
    const controller = new AbortController();
    for (const plan of plans) {
      if (planKind(plan) !== "group" || /сертификат/i.test(plan.name)) continue;
      sportRequest<MembershipQuote>(GYM_SLUG, `/membership-quote/${encodeURIComponent(plan.id)}`, { signal: controller.signal })
        .then((quote) => setQuotes((current) => ({ ...current, [plan.id]: quote })))
        .catch(() => {});
    }
    return () => controller.abort();
  }, [plans]);
  return (
    <main className={IS_SPARTA ? "membership-page sparta-prices" : "membership-page"}>
      <div className="membership-catalog">
      {IS_SPARTA ? <header className="public-page-heading sparta-page-heading"><h1>Цены и абонементы</h1><p>Начните с пробной тренировки или выберите абонемент для себя и ребёнка.</p></header> : <div className="section-heading"><p className="tag">Занятия в {GYM_NAME}</p><h1>Цены и абонементы</h1><p>Стоимость пробной, групповых и индивидуальных тренировок.</p></div>}
      {(() => {
        const category = (plan: Plan) => /сертификат/i.test(plan.name) || planKind(plan) === "individual" ? "other" : planKind(plan);
        const groups = IS_SPARTA ? [
          { key: "trial", title: "", items: plans.filter(plan => category(plan) === "trial") },
          { key: "group", title: "Абонементы", items: plans.filter(plan => category(plan) === "group") },
          { key: "other", title: "Другие форматы", items: plans.filter(plan => category(plan) === "other") },
        ] : [{ key: "all", title: "", items: plans }];
        return groups.filter(group => group.items.length).map(group => <section key={group.key} className={`membership-options membership-options-${group.key}`} aria-label={group.title || "Варианты занятий"}>
          {group.title && <h2 className="sparta-price-group-title">{group.title}</h2>}
          {group.items.map((plan) => {
          const gift = /сертификат/i.test(plan.name);
          const unlimited = plan.id === "unlimited" || /безлимит|без ограничени/i.test(`${plan.name} ${plan.unit}`);
          const count = `${plan.unit} ${plan.name}`.match(/\b\d+\s+(?:заняти[еяй]|трениров(?:ка|ки|ок))/i)?.[0];
          const quote = quotes[plan.id];
          const full = quote?.parts.find((part) => part.kind === "full");
          const remainder = quote?.parts.find((part) => part.kind === "daily" || part.kind === "weekly");
          return <article className={`membership-option ${planKind(plan) === "trial" ? "membership-trial" : ""} ${IS_SPARTA && unlimited ? "membership-unlimited" : ""}${gift ? " membership-gift" : ""}`} key={plan.id}>
          <div className="membership-label"><span>{IS_SPARTA && planKind(plan) === "trial" ? "Первое занятие" : unlimited ? "Без ограничений" : count || plan.unit}</span>{!IS_SPARTA && plan.featured && <b>Популярное</b>}</div>
          <div className="membership-description"><h2>{plan.name}</h2>
          <ul>{plan.items.map((item) => <li key={item}>{item}</li>)}</ul></div>
          <div className="membership-price">
            <button type="button" className="membership-value link" onClick={() => choose(plan)}>
              {full && remainder ? priceHeadline(quote?.parts, Number(quote?.amount))
                : plan.price ? priceRub(Number(quote?.amount ?? plan.price))
                : planKind(plan) !== "trial" && /уточня/i.test(plan.unit) ? "Стоимость уточняется" : "Бесплатно"}
            </button>
            {full && remainder && <><small>Следующий месяц + остаток текущего</small><strong>Итого к оплате — {priceRub(Number(quote?.amount))}</strong></>}
          </div>
          {!gift && planKind(plan) === "group" && promotions.filter(item => (!item.plans.length || item.plans.includes(plan.id)) &&
            (!item.variants.length || plan.id === "base")).map((item, index) => <p key={index}><b>{item.name}</b> · до {fmtDueDate(item.ends)}<br/>{item.description}
            {!!item.variants.length && <small>Для пакетов на {item.variants.join(", ")} занятий</small>}</p>)}
          {plan.monthly && !gift && <p className="membership-intro">Календарный месяц</p>}
          {quote && <div className="membership-terms">
            {quote.endsOn && <span>{IS_SPARTA ? `С ${fmtDueDate(quote.startsOn)} по ${fmtDueDate(quote.endsOn)}` : `Действует до ${fmtDueDate(quote.endsOn)} включительно`}</span>}
            {!!quote.parts.length && <details><summary>Как рассчитана цена</summary>
              {quote.parts.map((part) => <p key={part.month}>{paymentPartLabel(part)} · {priceRub(Number(part.amount))}</p>)}
              <p>{priceExplanation(remainder ?? quote.parts[0], quote.parts.length > 1)}</p>
            </details>}
          </div>}
          <button className={planKind(plan) === "trial" ? "btn btn-red" : "btn btn-black"} onClick={() => choose(plan)}>
            {gift ? IS_SPARTA ? "Подарить" : "Оформить сертификат" : planKind(plan) === "trial" ? IS_SPARTA ? "Записаться" : "Записаться на пробную тренировку" : planKind(plan) === "individual" ? IS_SPARTA ? "Записаться" : "Записаться индивидуально" : IS_SPARTA ? "Оформить" : "Выбрать абонемент"} <Arrow />
          </button>
        </article>})}
        </section>);
      })()}
      {!plans.some((plan) => planKind(plan) === "individual") && <button className="btn btn-black" onClick={individual}>Записаться индивидуально <Arrow /></button>}
      <div className="membership-help"><span>Не знаете, с чего начать?</span><p>Оставьте заявку на пробное занятие. Администратор поможет выбрать зал и подходящую тренировку.</p>{plans.find((plan) => planKind(plan) === "trial") && <button className="link" onClick={() => { const trial = plans.find((plan) => planKind(plan) === "trial"); if (trial) choose(trial); }}>Записаться на пробную тренировку <Arrow /></button>}</div>
      </div>
      <section className="membership-faq"><div>{!IS_SPARTA && <p className="tag">Перед первым визитом</p>}<h2>{IS_SPARTA ? "Вопросы и ответы" : <>Ещё пара<br />вопросов.</>}</h2></div><div>{(IS_SPARTA ? [
        ["Что взять на первую тренировку?", "Удобную спортивную форму и воду. Остальное подскажет тренер после знакомства."],
        ["Можно заниматься без подготовки?", "Да. Тренер подберёт группу и нагрузку под ваш уровень."],
        ["Можно записать ребёнка?", "Да. В личном кабинете добавьте ребёнка как участника и выберите подходящую группу."],
        ["Как действует абонемент?", "Абонементы действуют в указанный период. Точные даты видны до оплаты и в личном кабинете."],
        ["Как оплатить абонемент?", "Выберите тариф и участника. Доступные способы оплаты появятся при оформлении. Если оплатили по QR-коду, отправьте перевод на проверку."],
      ] : [
        ["Что взять с собой?", "Удобную спортивную форму и воду. Если понадобится специальная экипировка, тренер расскажет о ней заранее."],
        ["Можно записать ребёнка?", "Да. Выберите «Мой ребёнок» в форме, укажите его имя и возраст, а также свой телефон для связи."],
        ["Можно ли заниматься без подготовки?", "Да, можно начать с нуля. Расскажите администратору о своём опыте — он поможет подобрать группу."],
        ["Как оплатить абонемент?", "Стоимость и способ оплаты уточнит администратор клуба. У него можно уточнить срок действия и условия выбранного варианта."],
      ]).map(([q, a]) => <details key={q}><summary>{q}<span aria-hidden="true">+</span></summary><p>{a}</p></details>)}</div></section>
    </main>
  );
}

function weekDates(offset: number) {
  const start = new Date(`${today()}T12:00:00`);
  start.setDate(start.getDate() - ((start.getDay() + 6) % 7) + offset * 7);
  return Array.from({ length: 7 }, (_, i) => { const date = new Date(start); date.setDate(start.getDate() + i); return date; });
}

function Schedule({ book, gyms, coaches, trainings, exceptions, scheduleLoading, scheduleError, onReturnChange }: { book: Book; gyms: Gym[]; coaches: Coach[]; trainings: Training[]; exceptions: Record<string, boolean>; scheduleLoading: boolean; scheduleError: string; onReturnChange: (path: string) => void }) {
  const [query] = useState(() => new URLSearchParams(location.search));
  const requestedDate = query.get("date") || "";
  const returnDate = calendarDate(requestedDate);
  const day = returnDate ? requestedDate : "";
  const [week, setWeek] = useState(() => returnDate ?
    Math.floor(Math.round((returnDate.getTime() - weekDates(0)[0].getTime()) / 86400000) / 7) : 0);
  const [gym, setGym] = useState(query.get("gym") || "all");
  const [coach, setCoach] = useState(query.get("coach") || "all");
  const activeCoach = coaches.some((item) => item.name === coach) ? coach : "all";
  const activeGym = gyms.some((item) => item.address === gym) ? gym : "all";
  const dates = weekDates(week);
  const firstDay = localDate(dates[0]);
  const selectedDay = dates.some((date) => localDate(date) === day) ? day : firstDay;
  useEffect(() => {
    const params = new URLSearchParams(query);
    params.set("date", selectedDay);
    if (gym === "all") params.delete("gym");
    else params.set("gym", gym);
    if (coach === "all") params.delete("coach");
    else params.set("coach", coach);
    onReturnChange(`${APP_BASE_PATH}/schedule?${params}`);
    return () => onReturnChange("");
  }, [query, selectedDay, gym, coach, onReturnChange]);
  const visibleGyms = gyms.filter((item) => activeGym === "all" || item.address === activeGym);
  const slotsFor = (date: Date, address: string) => trainings.filter((item) => item.active && item.days.includes(date.getDay()) && item.gym === address && (activeCoach === "all" || item.coach === activeCoach)).sort((a, b) => a.time.localeCompare(b.time));
  const hasResults = dates.some((date) => visibleGyms.some((item) => slotsFor(date, item.address).length > 0));
  return (
    <main className={IS_SPARTA ? "timetable-page sparta-timetable" : "timetable-page"}>
      {IS_SPARTA ? <PageHead id="scheduleHead" title="Расписание" text="" /> : <div className="section-heading timetable-heading"><div><p className="tag">Расписание{GYM_CITY ? ` / ${GYM_CITY}` : ""}</p><h1>Групповые тренировки</h1><p>Выберите зал и тренировку. Записаться можно прямо из расписания.</p></div></div>}
      <section className="timetable-section" aria-label="Расписание тренировок">
        {query.get("unavailable") === "1" && <p className="timetable-no-results" role="status">
          Выбранное занятие уже недоступно. {day ? `Посмотрите другие занятия на ${fmtDueDate(day)} или выберите другую дату.` : "Выберите другое занятие в расписании."}
        </p>}
        <div className="timetable-toolbar"><div className="gym-tabs" aria-label="Выбор зала"><button aria-pressed={activeGym === "all"} onClick={() => setGym("all")}>Все залы</button>{gyms.map((g) => <button key={g.id} aria-pressed={gym === g.address} onClick={() => setGym(g.address)}>{g.name}</button>)}</div><label className="timetable-coach"><span>Тренер</span><select value={activeCoach} onChange={(e) => setCoach(e.target.value)}><option value="all">Все тренеры</option>{coaches.map((c) => <option key={c.id} value={c.name}>{shortCoach(c.name)}</option>)}</select></label></div>
        <div className="timetable-week"><div><h2>Неделя тренировок</h2><p>Занятия по залам</p></div><div className="week-switch"><button aria-label="Предыдущая неделя" onClick={() => setWeek(Math.max(0, week - 1))} disabled={week <= 0}><Chevron previous /></button><strong>{dates[0].toLocaleDateString("ru-RU", { day: "numeric", month: "short" })} — {dates[6].toLocaleDateString("ru-RU", { day: "numeric", month: "short" })}</strong><button aria-label="Следующая неделя" onClick={() => setWeek(week + 1)}><Chevron /></button>{week !== 0 && <button className="week-reset" onClick={() => setWeek(0)}>Эта неделя</button>}</div></div>
        {scheduleLoading && <p className="timetable-no-results" role="status">Загружаем расписание…</p>}
        {scheduleError && <p className="timetable-no-results" role="alert">{scheduleError}</p>}
        {!scheduleLoading && !scheduleError && !hasResults && <p className="timetable-no-results">По этим фильтрам занятий нет. Выберите другой зал или тренера.</p>}
        <table className="timetable">
          <caption className="page-title-sr">Тренировки по дням недели и залам</caption>
          <thead><tr><th scope="col">День</th>{visibleGyms.map((g) => <th key={g.id} scope="col"><b>{g.name}</b><span>{g.address}</span></th>)}</tr></thead><tbody>
          {dates.map((date) => {
            const key = localDate(date);
            const dayEmpty = visibleGyms.every((g) => slotsFor(date, g.address).length === 0);
            return <tr className={`${key === today() ? "is-today" : ""} ${dayEmpty ? "is-empty-day" : ""} ${key === day ? "is-return-date" : ""}`} key={key}><th scope="row"><b>{date.toLocaleDateString("ru-RU", { weekday: "long" })}</b><span>{date.toLocaleDateString("ru-RU", { day: "numeric", month: "short" })}{key === today() && <em>Сегодня</em>}</span></th>{visibleGyms.map((g) => { const slots = slotsFor(date, g.address); return <td key={g.id} className={!slots.length ? "is-empty-cell" : ""}><span className="timetable-mobile-gym">{g.address}</span>{slots.length ? slots.map((slot) => {
              const held = exceptions[`${key}:${slot.id}`] !== false;
              const past = `${key}T${slot.time}` <= clubDateTime();
              return <article className={`timetable-session ${!held ? "is-cancelled" : ""} ${past ? "is-past" : ""}`} key={slot.id}><div><b>{slot.time}<span>–{slot.end}</span></b><p>{shortCoach(slot.coach)}</p>{slot.discipline !== "Направление уточняется" && <small>{slot.discipline}</small>}</div>{!held ? <span className="session-status">Отменена</span> : past ? <span className="session-status">Завершена</span> : <button aria-label={`Записаться: ${fmtDate(key)}, ${slot.time}, ${shortCoach(slot.coach)}, ${g.address}`} onClick={() => book({ sessionId: slot.id, coach: slot.coach, discipline: slot.discipline, gym: slot.gym, date: key, time: slot.time })}>Записаться <Arrow /></button>}</article>;
            }) : <span className="timetable-dash" aria-label="Нет занятий">—</span>}</td>; })}</tr>;
          })}
          </tbody>
        </table>
        <div className="timetable-footnote"><span>Расписание повторяется каждую неделю. Отмены отмечаем на конкретную дату.</span><span>Запись подтвердит администратор.</span></div>
      </section>
    </main>
  );
}

function Gallery({ gallery, organization }: { gallery: GalleryPhoto[]; organization: string }) {
  const [selected, setSelected] = useState<number | null>(null);
  const movePhoto = (step: number) => setSelected((current) => ((current ?? 0) + step + gallery.length) % gallery.length);
  const photo = selected === null ? null : gallery[selected];
  return <main className={IS_SPARTA ? "sparta-gallery" : undefined}>
    {!IS_SPARTA && <PageHead id="story" title="Галерея" text={`Фотографии ${organization}.`} />}
    <section className="gallery-page">
      <div className="gallery-heading">
        <h1>Тренировки и жизнь клуба</h1>
      </div>
      <div className="gallery-grid">{gallery.map((item, i) => <button className="gallery-open" key={item.id ?? i} onClick={() => setSelected(i)} aria-label="Открыть фото">
        <Photo id={`club_gallery_${i}`} srcOverride={item.src} label={item.alt} size="1600 × 1200" className="gallery-tile">
          {item.caption && <span className="gallery-album-caption">{item.caption}</span>}
        </Photo>
      </button>)}</div>
      {gallery.length === 0 && <p>Фотографии пока не добавлены.</p>}
    </section>
    {photo && <Modal centered className="gym-modal" label="Фотографии клуба" onClose={() => setSelected(null)}>
      <PhotoGallery photos={gallery} caption={photo.caption} selected={selected!} setSelected={setSelected} movePhoto={movePhoto} />
    </Modal>}
  </main>;
}

function SpartaDocuments({ documents, loading, error }: { documents: ClubDocument[]; loading: boolean; error: string }) {
  return <main className="sparta-documents">
    <h1>Документы клуба</h1>
    {loading && !documents.length && <p role="status">Загружаем документы…</p>}
    {!loading && error && <p role="alert">Не удалось загрузить документы клуба. Обновите страницу, чтобы повторить попытку.</p>}
    {!loading && !error && !documents.length && <p>Документы пока не опубликованы.</p>}
      {!!documents.length && <div className="sparta-document-grid">{documents.map((document, index) => {
        const title = document.title.trim().toLowerCase();
        const isForm = /^(анкета|заявление)(\s|$)/u.test(title);
        const audience = title === "заявление для юношей" ? "Для родителей" : isForm ? "Для спортсменов" : "Документы клуба";
        const format = /\.pdf(?:[?#]|$)/i.test(document.url) ? "PDF" : "Файл";
        const purpose = isForm ? "Для заполнения" : title.startsWith("договор ") ? "Договор" : title.startsWith("положение ") ? "Положение" : "";
        return <a className="sparta-document" key={document.id} href={document.url} target="_blank" rel="noopener noreferrer">
          <span className="sparta-document-top" aria-hidden="true"><b>{String(index + 1).padStart(2, "0")}</b><span>{audience}</span></span>
          <h2>{document.title}</h2>
          <span className="sparta-document-bottom" aria-hidden="true"><span>{[format, purpose].filter(Boolean).join(" · ")}</span><span className="sparta-document-arrow">↗</span></span>
        </a>;
      })}</div>}
  </main>;
}

function paymentPartLabel(part: PaymentPart) {
  if (part.kind === "package") return `${part.lessons} занятий за ${part.month}`;
  if (part.kind === "single") return "Разовая покупка абонемента";
  const start = new Date(`${part.kind === "full" ? `${part.month}-01` : part.startsOn}T12:00:00`);
  const end = new Date(`${part.endsOn}T12:00:00`);
  const dates = new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "long" }).formatRange(start, end);
  const days = part.kind === "daily" ? ` · ${part.days} из ${part.monthDays} дней` : "";
  const fraction = part.kind === "weekly" ? ` · доля ${part.numerator}/${part.denominator}` : "";
  return `${dates} · ${part.kind === "full" ? "полный месяц" : "За остаток месяца"}${days}${fraction}`;
}

function priceRub(amount: number) {
  return `${new Intl.NumberFormat("ru-RU", {
    minimumFractionDigits: Number.isInteger(amount) ? 0 : 2,
    maximumFractionDigits: 2,
  }).format(amount)} ₽`;
}

function priceHeadline(parts: PaymentPart[] | undefined, amount: number) {
  const full = parts?.find((part) => part.kind === "full");
  const remainder = parts?.find((part) => part.kind === "daily" || part.kind === "weekly");
  return full && remainder
    ? `${priceRub(Number(full.amount)).replace(/\s*₽$/, "")} + ${priceRub(Number(remainder.amount))}`
    : priceRub(amount);
}

function PriceSummary({ amount, parts, endsOn, checkout = false }: { amount: number; parts?: PaymentPart[]; endsOn?: string | null; checkout?: boolean }) {
  const combined = !!parts?.find((part) => part.kind === "full")
    && !!parts?.find((part) => part.kind === "daily" || part.kind === "weekly");
  const basePrice = parts?.find((part) => part.basePrice != null)?.basePrice;
  return <div className="sport-price-summary">
    {!checkout && <strong className="sport-price-headline">{priceHeadline(parts, amount)}</strong>}
    {parts?.[0]?.promotion && <span>{parts[0].promotion.name} · скидка {priceRub(parts.reduce((sum, part) => sum + Number(part.discount || 0), 0))}</span>}
    {parts?.[0]?.assignment && <span>{parts[0].assignment.coach} · {parts[0].assignment.gym}</span>}
    {!checkout && parts?.[0]?.lessons && <span>Занятий: {parts[0].lessons}</span>}
    {combined && <span>Следующий месяц + остаток текущего</span>}
    {combined && !checkout && <b>Итого к оплате — {priceRub(amount)}</b>}
    {basePrice != null && <span>Базовая цена: {priceRub(Number(basePrice))}</span>}
    {endsOn && !checkout && <span>Действует до {fmtDueDate(endsOn)} включительно</span>}
    {!!parts?.length && <details open={!checkout && parts.some((part) => part.kind === "weekly" || part.kind === "daily") ? true : undefined}><summary>Как рассчитана цена</summary>
      {parts.map((part) => <p key={part.month}>{paymentPartLabel(part)} · {priceRub(Number(part.amount))}</p>)}
      <p>{priceExplanation(parts.find((part) => part.kind === "daily" || part.kind === "weekly") ?? parts[0], combined)}</p>
    </details>}
    {checkout && <div className="sparta-checkout-total"><b>Итого к оплате</b><strong>{priceRub(amount)}</strong></div>}
  </div>;
}

function priceExplanation(part: PaymentPart, combined: boolean) {
  if (part.manualAdjustment) return "Итоговую сумму согласовал администратор клуба.";
  if (part.kind === "package") return `Цена базового пакета × выбранное число занятий ÷ ${part.baseLessons ?? 12}.`;
  if (part.kind === "single") return "Стоимость абонемента по тарифу клуба. Срок действия уточнит клуб.";
  if (part.kind === "full") return "Тариф оплачивается за календарный месяц по полной цене.";
  const periods = combined ? "оставшиеся дни текущего месяца и следующий месяц целиком" : "оставшиеся дни текущего месяца";
  const rule = part.kind === "daily"
    ? `${new Date(`${part.startsOn}T12:00:00`).toLocaleDateString("ru-RU", { month: "long" }).replace(/^./, (letter) => letter.toUpperCase())}: осталось ${part.days} из ${part.monthDays} дней.`
    : `Применена доля ${part.numerator}/${part.denominator} для покупок с ${fmtDueDate(part.bandStart!)} по ${fmtDueDate(part.bandEnd!)}.`;
  return `После ${part.cutoff}-го числа оплачиваются ${periods}. ${rule}`;
}

function BuyPage({ account, plans, loading, refresh, book, loginRequired, error, exceptions }: {
  account?: ClientAccount; plans: Plan[]; loading: boolean; refresh: () => Promise<void>; book: Book; loginRequired: boolean; error: string; exceptions: Record<string, boolean>;
}) {
  const search = new URLSearchParams(location.search);
  const tariff = search.get("tariff");
  const selected = plans.find((plan) => plan.id === tariff);
  if (!selected && loading) return <main className="sport-public-flow"><p role="status">Загружаем тарифы…</p></main>;
  if (!selected && error) return <main className="sport-public-flow"><p role="alert">{error}</p></main>;
  if (!tariff) return <main className="sport-public-flow"><a className="sport-public-back" href={APP_BASE_PATH}>← На сайт клуба</a>
    <section className="sport-public-card"><p className="tag">{GYM_NAME}</p><h1>Выберите абонемент</h1>
      {search.has("unavailable") && <p>Прежний тариф больше недоступен. Выберите действующий абонемент клуба.</p>}
      <div className="sport-public-tariffs">{plans.filter((plan) => planKind(plan) === "group" || /сертификат/i.test(plan.name)).map((plan) => {
        const query = new URLSearchParams({ tariff: plan.id });
        const booking = search.get("booking");
        if (booking) query.set("booking", booking);
        const participant = search.get("participant");
        if (participant) query.set("participant", participant);
        return <a key={plan.id} href={`${APP_BASE_PATH}/buy?${query}`}><b>{plan.name}</b><span>{priceRub(plan.price)}</span></a>;
      })}</div>
    </section></main>;
  if (!selected) return IS_SPARTA ? <main className="sparta-client-flow">
    <FlowState eyebrow="Выбор абонемента" title="Абонемент не найден" icon="ticket" heading="Выберите другой абонемент">
      <p>Тариф недоступен. Вернитесь к списку, чтобы посмотреть действующие варианты.</p>
      <a className="btn btn-red" href={`${APP_BASE_PATH}/prices`}>К списку тарифов</a>
    </FlowState>
  </main> : <main className="sport-public-flow"><section className="sport-public-card"><h1>Абонемент не найден</h1><a href={`${APP_BASE_PATH}/buy`}>Выбрать другой</a></section></main>;
  if (/сертификат/i.test(selected.name)) return <GiftPage plan={selected} account={account} loginRequired={loginRequired} />;
  return <Account account={account} plans={plans} refresh={refresh} book={book} loginRequired={loginRequired}
    error={error} exceptions={exceptions} checkoutOnly />;
}

const flowIconPaths = {
  check: "M20 11.1V12a8 8 0 1 1-4.7-7.3M8 12l3 3 9-9",
  calendar: "M7 3v4m10-4v4M4 10h16M9 14l6 5m0-5-6 5M5 5h14a1 1 0 0 1 1 1v14H4V6a1 1 0 0 1 1-1z",
  file: "M6 3h8l4 4v14H6zM14 3v5h4M9 12h6m-6 4h6",
  clock: "M12 7v5h4m5 0a9 9 0 1 1-18 0 9 9 0 0 1 18 0z",
  ticket: "M3 6h18v4a2 2 0 0 0 0 4v4H3v-4a2 2 0 0 0 0-4z M14 9v1m0 4v1",
  bank: "M3 9h18L12 3zM4 21h16M7 12v6m5-6v6m5-6v6",
  person: "M12 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21v-2a6 6 0 0 1 6-6h4a6 6 0 0 1 6 6v2",
};
type FlowIconName = keyof typeof flowIconPaths;

function FlowIcon({ name }: { name: FlowIconName }) {
  return <svg className="sparta-flow-icon" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d={flowIconPaths[name]} /></svg>;
}

function FlowState({ eyebrow, title, icon, heading, children, id }: {
  eyebrow: string; title: string; icon: FlowIconName; heading: string; children: React.ReactNode; id?: string;
}) {
  const Title = id ? "h2" : "h1";
  return <section className="sparta-flow-state">
    <p className="sparta-flow-kicker">{eyebrow}</p>
    <Title id={id} className="sparta-flow-title">{title}</Title>
    <div className="sparta-flow-panel">
      <FlowIcon name={icon} />
      <h3>{heading}</h3>
      {children}
    </div>
  </section>;
}

type GiftOrder = { certificateCode?: string; payment: Payment; gift: { recipient: string; giver: string | null; anonymous: boolean }; paymentSettings: ClubPaymentInstructions };

function BankTransferDetails({ payment, settings, heading = true }: { payment: Payment; settings?: ClubPaymentInstructions; heading?: boolean }) {
  const [message, setMessage] = useState("");
  const recipient = settings?.transfer_recipient;
  const details = settings?.transfer_details;
  if (!settings?.methods?.includes("transfer") || !recipient || !details || !payment.orderNumber) return null;
  const purpose = `Оплата заказа ${payment.orderNumber}`;
  const copy = async (value: string, confirmation: string) => {
    try { await navigator.clipboard.writeText(value); setMessage(confirmation); }
    catch { setMessage("Не удалось скопировать. Выделите текст вручную."); }
  };
  return <section className="sport-transfer-details" aria-label="Перевод по реквизитам">
    {heading && <h3>Перевод по реквизитам</h3>}
    <dl><dt>Получатель</dt><dd>{recipient}</dd><dt>Реквизиты</dt><dd>{details}</dd>
      <dt>Сумма</dt><dd>{priceRub(payment.amount)}</dd><dt>Назначение платежа</dt><dd>{purpose}</dd></dl>
    <button className="admin-secondary" type="button" onClick={() => void copy(details, "Реквизиты скопированы.")}>Скопировать реквизиты</button>
    <button className="admin-secondary" type="button" onClick={() => void copy(purpose, "Назначение платежа скопировано.")}>Скопировать назначение</button>
    {message && <p role="status">{message}</p>}
  </section>;
}

function onlinePaymentUrl(settings?: ClubPaymentInstructions, payment?: Payment) {
  if (payment?.parts?.some((part) => part.manualAdjustment)) return;
  const allowsLink = settings?.methods ? settings.methods.includes("link") : settings?.method === "link";
  if (allowsLink && payment?.status === "pending" && !payment.overdue && !payment.reviewRequestedAt) {
    return settings?.payment_url;
  }
}

function membershipPaymentMethods(settings: ClubPaymentInstructions | undefined, payment: Payment) {
  const methods = settings?.methods ?? (settings?.method === "qr" ? ["qr"] : settings?.method === "link" ? ["link"] : ["cash"]);
  return [
    { id: "qr", label: "QR-код", available: (IS_SPARTA || !payment.parts?.some((part) => part.manualAdjustment)) && methods.includes("qr") && settings?.qr_url },
    { id: "link", label: "Платёжная ссылка", available: onlinePaymentUrl(settings, payment) },
    { id: "transfer", label: "Банковский перевод", available: methods.includes("transfer") && settings?.transfer_recipient && settings?.transfer_details && payment.orderNumber },
    { id: "club", label: "Оплата в клубе", available: methods.includes("cash") || methods.includes("card") },
  ].filter((method) => method.available);
}

function GiftPage({ plan, account, loginRequired }: { plan: Plan; account?: ClientAccount; loginRequired: boolean }) {
  const [order, setOrder] = useState<GiftOrder>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [anonymous, setAnonymous] = useState(false);
  const [paymentOpen, setPaymentOpen] = useState(true);
  const [copied, setCopied] = useState(false);
  const heading = useId();
  const paymentButton = useRef<HTMLButtonElement>(null);
  const [requestKey] = useState(() => crypto.randomUUID());
  const orderId = new URLSearchParams(location.search).get("order");
  useEffect(() => {
    if (!orderId || !account) return;
    const controller = new AbortController();
    sportRequest<GiftOrder>(GYM_SLUG, `/account/gifts/${encodeURIComponent(orderId)}`, { signal: controller.signal })
      .then(setOrder).catch((reason) => { if (!controller.signal.aborted) setError(reason.message); });
    return () => controller.abort();
  }, [orderId, account]);
  const loginReturn = `${APP_BASE_PATH}/buy${location.search}`;
  const giftPaymentUrl = onlinePaymentUrl(order?.paymentSettings, order?.payment);
  const paymentDetails = order && (
      <div className="sport-gift-payment"><h2 id={heading}>Оплата сертификата</h2><p>Для: <strong>{order.gift.recipient}</strong></p>
        {order.gift.giver && <p>От: <strong>{order.gift.giver}</strong></p>}
        <h2>Итого к оплате — {priceRub(Number(order.payment.amount))}</h2>
        {order.payment.status === "pending" && !order.payment.reviewRequestedAt && <BankTransferDetails payment={order.payment} settings={order.paymentSettings} />}
        {(order.paymentSettings.methods?.includes("cash") || order.paymentSettings.methods?.includes("card") || (!order.paymentSettings.methods && order.paymentSettings.method === "club")) && <p>Оплата в клубе: {[order.paymentSettings.methods?.includes("cash") && "наличные", order.paymentSettings.methods?.includes("card") && "карта"].filter(Boolean).join(" или ") || "у администратора"}.</p>}
        {(order.paymentSettings.methods?.includes("qr") || (!order.paymentSettings.methods && order.paymentSettings.method === "qr")) && order.paymentSettings.qr_url && <img src={order.paymentSettings.qr_url} width={220} height={220} alt="QR клуба для оплаты" />}
        {giftPaymentUrl && <a className="btn btn-red" href={giftPaymentUrl}>Оплатить онлайн</a>}
        {order.certificateCode && <div><p>Код сертификата: <b>{order.certificateCode}</b></p>
          <a className="btn btn-red" download href={`/api/v1/sport/organizations/${GYM_SLUG}/account/gifts/${order.payment.id}/card.pdf`}>Скачать сертификат</a>
          <a href={`/api/v1/sport/organizations/${GYM_SLUG}/certificates/${order.certificateCode}`}>Проверить код</a></div>}
        {order.payment.status === "paid" ? <p role="status">Оплата сертификата подтверждена{order.payment.orderNumber && ` · ${order.payment.orderNumber}`}</p> : order.payment.reviewRequestedAt ? <p role="status">Ожидает проверки</p> : <div className="sport-payment-actions">
        <button className="btn btn-black" onClick={async () => {
          try { await navigator.clipboard.writeText(Number(order.payment.amount).toFixed(2).replace(".", ",")); setCopied(true); setError(""); }
          catch { setError("Не удалось скопировать сумму."); }
        }}>{copied ? "Сумма скопирована" : "Скопировать сумму"}</button>
        <button className="btn btn-red" disabled={busy || !!order.payment.overdue} onClick={async () => {
          setBusy(true); setError("");
          try { setOrder(await sportRequest<GiftOrder>(GYM_SLUG, `/account/gifts/${order.payment.id}/review`, { method: "POST" })); }
          catch (reason) { setError(reason instanceof Error ? reason.message : "Не удалось отправить оплату на проверку"); }
          finally { setBusy(false); }
        }}>Я оплатил</button></div>}
        {order.payment.overdue && <p role="alert">Срок оплаты счёта истёк.</p>}
        {error && <p role="alert">{error}</p>}
      </div>
  );
  if (IS_SPARTA && order?.certificateCode && order.payment.status === "paid") return <main className="sparta-client-flow">
    <FlowState eyebrow="Подарочный сертификат" title="Сертификат готов" icon="check" heading={plan.name}>
      <p>Оплата подтверждена. Скачайте PDF и отправьте его получателю.</p>
      <dl className="sparta-flow-details"><dt>Для кого</dt><dd>{order.gift.recipient}</dd><dt>Код сертификата</dt><dd>{order.certificateCode}</dd></dl>
      <a className="btn btn-red" download href={`/api/v1/sport/organizations/${GYM_SLUG}/account/gifts/${order.payment.id}/card.pdf`}>Скачать сертификат</a>
      <a href={`/api/v1/sport/organizations/${GYM_SLUG}/certificates/${order.certificateCode}`}>Проверить код</a>
    </FlowState>
  </main>;
  return <main className="sport-public-flow"><a className="sport-public-back" href={`${APP_BASE_PATH}/prices`}>← К абонементам</a>
    <section className="sport-public-card"><p className="tag">{GYM_NAME}</p><h1>{plan.name}</h1>
      <p className="sport-public-price">{priceRub(plan.price)}</p>
      {loginRequired && <><p>Войдите, чтобы сохранить заказ и вернуться к оформлению.</p>
        <a className="btn btn-red" href={`/sport/login?redirect=${encodeURIComponent(loginReturn)}`}>Войти</a>
        <a className="btn btn-black" href={`/sport/register?redirect=${encodeURIComponent(loginReturn)}`}>Зарегистрироваться</a></>}
      {account && !order && !orderId && <form className="form sport-gift-form" onSubmit={async (event) => {
        event.preventDefault(); setBusy(true); setError("");
        const values = new FormData(event.currentTarget);
        try {
          const created = await sportRequest<GiftOrder>(GYM_SLUG, "/account/gifts", {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ plan_code: plan.id, request_key: requestKey,
              buyer_name: values.get("buyer_name"), buyer_phone: values.get("buyer_phone"),
              giver_name: values.get("giver_name"), recipient_name: values.get("recipient_name"), anonymous,
              pd_consent: values.get("pd_consent") === "on" }),
          });
          setOrder(created);
          const params = new URLSearchParams(location.search);
          params.set("order", created.payment.id);
          history.replaceState({}, "", `${APP_BASE_PATH}/buy?${params}`);
          const paymentUrl = onlinePaymentUrl(created.paymentSettings, created.payment);
          if (paymentUrl) window.location.assign(paymentUrl);
        } catch (reason) { setError(reason instanceof Error ? reason.message : "Не удалось оформить сертификат"); }
        finally { setBusy(false); }
      }}>
        <h2>Подарочный сертификат</h2>
        <label>От кого<input name="giver_name" required minLength={2} maxLength={100} placeholder="Имя дарителя" defaultValue={account.profile?.name} /></label>
        <label>Кому<input name="recipient_name" required minLength={2} maxLength={100} placeholder="Имя получателя" /></label>
        <label className="full"><input type="checkbox" checked={anonymous} onChange={(event) => setAnonymous(event.target.checked)} /> Анонимно для получателя</label>
        {anonymous && <p className="full">Получатель увидит сертификат без имени дарителя.</p>}
        <h3 className="full">Контакт покупателя для клуба</h3>
        <label>ФИО покупателя<input name="buyer_name" required minLength={2} maxLength={100} defaultValue={account.profile?.name} /></label>
        <label>Телефон<PhoneInput name="buyer_phone" required defaultValue={account.profile?.phone} /></label>
        <label className="full"><input type="checkbox" name="pd_consent" required /> Согласен на обработку контактных данных для оформления заказа</label>
        <button className="btn btn-red full" disabled={busy}>Перейти к оплате</button>
      </form>}
      {order && IS_SPARTA && <button ref={paymentButton} type="button" className="btn btn-red" onClick={() => setPaymentOpen(true)}>Открыть оплату</button>}
      {IS_SPARTA ? order && paymentOpen && <Modal centered className="sport-payment-modal sparta-payment" labelledBy={heading} returnFocus={paymentButton} onClose={() => setPaymentOpen(false)}>{paymentDetails}</Modal> : paymentDetails}
      {!order && error && <p role="alert">{error}</p>}
    </section></main>;
}

function Account({ account, plans, refresh, book, loginRequired, error, exceptions, checkoutOnly = false, contactUrl }: {
  account?: ClientAccount; plans: Plan[]; refresh: () => Promise<void>; book: Book; loginRequired: boolean; error: string; exceptions: Record<string, boolean>; checkoutOnly?: boolean; contactUrl?: string | null;
}) {
  const [savedAttempt] = useState<PurchaseAttempt | undefined>(() => {
    const key = new URLSearchParams(location.search).get("attempt");
    try { return key ? JSON.parse(sessionStorage.getItem(`sport:${GYM_SLUG}:attempt:${key}`) ?? "null") ?? undefined : undefined; }
    catch { return undefined; }
  });
  const [selected, setSelected] = useState(savedAttempt?.participantId);
  const participantStorageKey = `sport:${GYM_SLUG}:participant`;
  const [rememberedParticipant, rememberParticipant] = useState(() => {
    try { return Number(sessionStorage.getItem(participantStorageKey)) || undefined; } catch { return undefined; }
  });
  const selectParticipant = (id?: number) => {
    setSelected(id);
    rememberParticipant(id);
    try {
      if (id) sessionStorage.setItem(participantStorageKey, String(id));
      else sessionStorage.removeItem(participantStorageKey);
    } catch { /* Storage is optional. */ }
  };
  const search = new URLSearchParams(location.search);
  const requestedTariff = search.get("tariff");
  const requestedBooking = search.get("booking");
  const requestedRefresh = checkoutOnly ? search.get("refresh") : null;
  const requestedRenewal = checkoutOnly ? search.get("renew") : null;
  const requestedInvoice = search.get("invoice");
  const requestedSection = search.get("section");
  const [section, setSection] = useState(checkoutOnly || requestedTariff ? "payment" : requestedBooking || (CABINET_RETURN && !IS_SPARTA) ? "training"
    : IS_SPARTA && (requestedSection === "athletes" || requestedSection === "training" || requestedSection === "payment") ? requestedSection : "profile");
  const [editProfile, setEditProfile] = useState<"self" | "child" | "edit">();
  const [editAccountName, setEditAccountName] = useState(false);
  const [checkoutPerson, setCheckoutPerson] = useState<"self" | "child">();
  const athleteCreateKey = useRef<string | undefined>(undefined);
  const newChild = () => { athleteCreateKey.current = crypto.randomUUID(); };
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const performing = useRef(false);
  const [activePayment, setActivePayment] = useState<string>();
  const [paymentOpen, setPaymentOpen] = useState(false);
  const [pickedPaymentMethod, setPickedPaymentMethod] = useState<string>();
  const [reviewedPayment, setReviewedPayment] = useState<Payment>();
  const [billingPeriod, setBillingPeriod] = useState(savedAttempt?.period);
  const paymentHeading = useId();
  const paymentTrigger = useRef<HTMLButtonElement>(null);
  const participantPicker = useRef<HTMLSelectElement>(null);
  const bookingFocus = useRef<HTMLDivElement>(null);
  const targetBooking = account?.bookings.find((item) => item.id === requestedBooking);
  const refreshInvoice = requestedRefresh ? account?.memberships.find((item) => item.payment?.id === requestedRefresh) : undefined;
  const resumedInvoice = requestedInvoice ? account?.memberships.find((item) => item.payment?.id === requestedInvoice) : undefined;
  const renewal = requestedRenewal ? account?.memberships.find((item) => String(item.id) === requestedRenewal && item.planCode === requestedTariff && item.payment?.status === "paid") : undefined;
  const refreshId = refreshInvoice?.payment?.id;
  const selectedPlan = plans.find((plan) => plan.id === requestedTariff && planKind(plan) === "group" && !/сертификат/i.test(plan.name));
  const participantId = refreshInvoice?.participantId ?? resumedInvoice?.participantId ?? selected ?? renewal?.participantId ?? targetBooking?.participantId ?? (Number(search.get("participant")) || rememberedParticipant);
  const participant = account?.participants?.find((item) => item.id === participantId)
    ?? ((!selectedPlan || account?.participants.length === 1) ? account?.participants[0] : undefined);
  const chooseStartDate = IS_SPARTA && !requestedRefresh && !!selectedPlan?.checkout_settings?.choose_start_date;
  const assigned = !!selectedPlan && (selectedPlan.checkout_settings?.assignment ?? (IS_SPARTA && selectedPlan.id !== "unlimited"));
  const [pickedStartDate, setStartDate] = useState(savedAttempt?.startDate ?? "");
  const startDate = chooseStartDate ? pickedStartDate : "";
  const variants = selectedPlan?.checkout_settings?.variants ?? (IS_SPARTA && selectedPlan?.id === "base" ? [3, 6, 8, 12] : []);
  const packagePlan = !!variants.length;
  const [choices, setChoices] = useState<Assignment[]>([]);
  const [choiceError, setChoiceError] = useState("");
  const [pickedCoach, setCoachId] = useState(savedAttempt?.coachId);
  const [pickedVenue, setPickedVenue] = useState(savedAttempt?.venueId);
  const [promo, setPromo] = useState(savedAttempt?.promo ?? "");
  const [promoInput, setPromoInput] = useState(savedAttempt?.promo ?? "");
  const [selectedLessons, setLessons] = useState(savedAttempt?.lessons);
  const previous = refreshInvoice ?? renewal ?? account?.memberships.find((item) => item.participantId === participant?.id && item.planCode === selectedPlan?.id && item.payment?.status === "paid");
  const previousPart = previous?.payment?.parts?.find((part) => part.assignment || part.lessons);
  const preferredLessons = selectedLessons ?? previousPart?.lessons ?? selectedPlan?.checkout_settings?.base_lessons ?? 12;
  const lessons = variants.includes(preferredLessons) ? preferredLessons : Math.max(0, ...variants);
  const purchaseRequest = useRef(savedAttempt);
  useEffect(() => {
    if (!assigned) return;
    const controller = new AbortController();
    sportRequest<Assignment[]>(GYM_SLUG, `/membership-assignments?plan_code=${encodeURIComponent(selectedPlan!.id)}`, { signal: controller.signal })
      .then(setChoices).catch(error => { if (!controller.signal.aborted) setChoiceError(error.message); });
    return () => controller.abort();
  }, [assigned, selectedPlan?.id]);
  const coachChoices = [...new Map(choices.map(row => [row.coachId, row])).values()];
  const previousAssignment = previousPart?.assignment;
  const validPrevious = choices.find(row => row.coachId === previousAssignment?.coachId && row.venueId === previousAssignment?.venueId);
  const coachId = pickedCoach ?? validPrevious?.coachId ?? (!chooseStartDate && coachChoices.length === 1 ? coachChoices[0].coachId : 0);
  const venues = choices.filter(row => row.coachId === coachId);
  const venueId = venues.find(row => row.venueId === pickedVenue)?.venueId
    ?? (pickedVenue === undefined && validPrevious?.coachId === coachId ? validPrevious.venueId
      : !chooseStartDate && venues.length === 1 ? venues[0].venueId : 0);
  const paymentSettings = account?.paymentSettings;
  const earliestStart = account?.asOf || today();
  const dateReady = !chooseStartDate || startDate >= earliestStart;
  const checkoutDay = Number((startDate || earliestStart).slice(-2));
  const defaultsToNextMonth = paymentSettings?.proration_method
    && paymentSettings.include_next_month && checkoutDay >= (paymentSettings.proration_start_day ?? 11);
  const includesNextMonth = refreshInvoice ? (refreshInvoice.payment?.parts?.length ?? 0) > 1 : !!renewal || defaultsToNextMonth;
  const checkoutPeriod = !packagePlan && IS_SPARTA && selectedPlan?.monthly
    ? billingPeriod ?? (includesNextMonth ? "current_and_next" : "current") : undefined;
  const quoteKey = `${selectedPlan?.id ?? ""}:${participant?.id ?? ""}:${checkoutPeriod ?? ""}:${refreshId ?? ""}:${coachId}:${venueId}:${lessons}:${promo}${startDate ? `:${startDate}` : ""}`;
  const [preview, setPreview] = useState<{ key: string; quote: MembershipQuote } | undefined>(
    savedAttempt && { key: savedAttempt.quoteKey, quote: savedAttempt.quote });
  const [quoteError, setQuoteError] = useState<{ key: string; message: string }>();
  const quote = preview?.key === quoteKey ? preview.quote : undefined;
  useEffect(() => {
    if (targetBooking && section === "training") bookingFocus.current?.focus();
  }, [targetBooking?.id, section]);
  useEffect(() => {
    if (quote?.paymentId) { setActivePayment(quote.paymentId); setPaymentOpen(true); }
  }, [quote?.paymentId]);
  useEffect(() => {
    if (resumedInvoice?.payment) {
      setActivePayment(resumedInvoice.payment.id);
      setPaymentOpen(true);
    }
  }, [resumedInvoice?.payment?.id]);
  useEffect(() => {
    if (!selectedPlan || !participant || requestedInvoice || !dateReady || (assigned && !venueId) || (requestedRefresh && !refreshId)) return;
    if (savedAttempt?.quoteKey === quoteKey && purchaseRequest.current?.key === savedAttempt.key) return;
    const controller = new AbortController();
    const query = new URLSearchParams();
    if (participant) query.set("participant_id", String(participant.id));
    if (promo) query.set("promo_code", promo);
    if (startDate) query.set("start_date", startDate);
    if (assigned) { query.set("coach_id", String(coachId)); query.set("venue_id", String(venueId)); }
    if (packagePlan) query.set("lessons", String(lessons));
    if (checkoutPeriod) query.set("billing_period", checkoutPeriod);
    if (refreshId) query.set("refresh_payment_id", refreshId);
    setQuoteError(undefined);
    sportRequest<MembershipQuote>(GYM_SLUG, `/membership-quote/${encodeURIComponent(selectedPlan.id)}?${query}`, { signal: controller.signal })
      .then((result) => { if (!controller.signal.aborted) setPreview({ key: quoteKey, quote: result }); })
      .catch((reason) => { if (!controller.signal.aborted) setQuoteError({ key: quoteKey, message: reason.message }); });
    return () => controller.abort();
  }, [quoteKey, requestedInvoice]);
  async function perform(action: () => Promise<void>) {
    if (performing.current) return;
    performing.current = true;
    setBusy(true); setMessage("");
    try { await action(); } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : "Не удалось выполнить действие");
    } finally { performing.current = false; setBusy(false); }
  }

  const bookings = account?.bookings.filter((item) => participant ? item.participantId === participant.id : true) ?? [];
  const clock = clubDateTime();
  const upcoming = bookings.filter((item) => item.time && `${item.date}T${item.time}` >= clock && (item.status === "new" || item.status === "confirmed"))
    .sort((a, b) => a.date.localeCompare(b.date) || a.time.localeCompare(b.time));
  const pending = bookings.filter((item) => item.status === "new" && (!item.date || !item.time));
  const history = bookings.filter((item) => item.status === "cancelled" || item.status === "came" || item.status === "no_show"
    || (item.date && item.time && `${item.date}T${item.time}` < clock));
  const memberships = account?.memberships?.filter((item) => item.participantId === participant?.id) ?? [];
  const existingInvoice = assigned || checkoutPeriod || requestedRefresh || requestedInvoice ? undefined : memberships.find((item) =>
    item.payment?.status === "pending" && item.payment.plan === selectedPlan?.name
    && item.payment.validUntil && item.payment.validUntil >= today());
  useEffect(() => {
    if (existingInvoice?.payment) { setActivePayment(existingInvoice.payment.id); setPaymentOpen(true); }
  }, [existingInvoice?.payment?.id]);
  const storedMembership = memberships.find((item) => item.payment?.id === activePayment);
  const activeMembership = storedMembership?.payment?.status === "pending" && reviewedPayment && reviewedPayment.id === activePayment
    ? { ...storedMembership, payment: reviewedPayment } : storedMembership;
  const checkoutInvoice = (quote?.paymentId ? memberships.find((item) => item.payment?.id === quote.paymentId) : undefined) ?? existingInvoice;
  const settings = account?.paymentSettings;
  const paymentMethods = activeMembership?.payment ? membershipPaymentMethods(settings, activeMembership.payment) : [];
  const paymentMethod = paymentMethods.some((method) => method.id === pickedPaymentMethod) ? pickedPaymentMethod : paymentMethods[0]?.id;
  const asOf = account?.asOf || today();
  const membershipSections = [
    { title: "Действующие абонементы", items: memberships.filter((item) => item.payment?.status !== "pending" && membershipState(item, asOf) === "active") },
    { title: "Будущие абонементы", items: memberships.filter((item) => item.payment?.status !== "pending" && membershipState(item, asOf) === "upcoming") },
    { title: "Ожидающие оплаты", items: memberships.filter((item) => item.payment?.status === "pending") },
    { title: "История покупок", items: memberships.filter((item) => {
      const state = membershipState(item, asOf);
      return item.payment?.status !== "pending" && state !== "active" && state !== "upcoming";
    }) },
  ].filter((group) => group.items.length > 0);
  const groupSlots = memberships.flatMap((membership) => !membership.group || membership.payment?.status !== "paid" || !membership.endsOn ? [] :
    upcomingSlots([membership.group]).filter((slot) => slot.date >= membership.startsOn
      && (!membership.endsOn || slot.date <= membership.endsOn)
      && `${slot.date}T${slot.time}` >= clock
      && exceptions[`${slot.date}:${slot.id}`] !== false
      && !upcoming.some((item) => item.sessionId === slot.id && item.date === slot.date)));
  const showBooking = (item: Booking) => <div key={item.id}>
    <b>{item.date ? `${fmtDate(item.date)}${item.time && item.time !== "По согласованию" ? ` · ${item.time}` : ""}` : "Время уточняется"}</b>
    <span>{[item.kind === "individual" ? "Индивидуальная тренировка" : item.kind === "Пробное" ? "Пробная тренировка" : "Групповая тренировка", item.discipline, item.gym, item.coach].filter(Boolean).join(" · ")}</span>
    {item.coachContact && <a href={`tel:${item.coachContact}`}>Телефон тренера: {item.coachContact}</a>}
    {item.plan && <span>{item.plan.name} · {rub(item.plan.price)}</span>}
    <small className={IS_SPARTA ? `sport-booking-status status-${item.status}` : undefined}>{bookingStatus(item)}</small>
    {IS_SPARTA && item.kind === "Пробное" && item.status === "came" && <a href={`${APP_BASE_PATH}/buy?${new URLSearchParams({ booking: item.id })}`}>Выбрать абонемент</a>}
  </div>;
  const dashboard = IS_SPARTA && !checkoutOnly && !!account;
  const activePass = memberships.find((item) => membershipState(item, asOf) === "active");
  const openInvoice = memberships.find((item) => item.payment?.status === "pending")?.payment;
  const nextPass = memberships.find((item) => membershipState(item, asOf) === "upcoming");
  const stateLabel = (item: ClientMembership) => {
    switch (membershipState(item, asOf)) {
      case "active": return `Действует до ${fmtDueDate(item.endsOn!)} включительно`;
      case "upcoming": return `Начнёт действовать ${fmtDueDate(item.startsOn)}`;
      case "expired": return `Действие закончилось ${fmtDueDate(item.endsOn!)}`;
      case "undated": return "Дата окончания не указана. Уточните срок в клубе.";
      default: return "Пока не действует";
    }
  };
  const openPayment = (id: string) => { setActivePayment(id); setPickedPaymentMethod(undefined); setPaymentOpen(true); setMessage(""); };
  const renewPass = (item: ClientMembership) => {
    const available = plans.some((plan) => plan.id === item.planCode && planKind(plan) === "group" && !/сертификат/i.test(plan.name));
    return available && item.planCode
      ? `${APP_BASE_PATH}/buy?${new URLSearchParams({ tariff: item.planCode, renew: String(item.id) })}`
      : `${APP_BASE_PATH}/buy?unavailable=1`;
  };
  const previousPass = activePass ?? memberships.find((item) => item.payment?.status === "paid");
  const purchaseUrl = previousPass ? renewPass(previousPass) : `${APP_BASE_PATH}/buy`;
  const nearest = [...upcoming, ...groupSlots].sort((a, b) => a.date.localeCompare(b.date) || a.time.localeCompare(b.time))[0];
  const bookForParticipant = () => {
    const previous = bookings[0];
    book(participant ? { plan: selectedPlan, participantId: participant.id, participant: participant.kind,
      childName: participant.kind === "child" ? participant.name : undefined,
      childAge: participant.age ? String(participant.age) : undefined,
      name: account?.profile?.name || previous?.name, phone: account?.profile?.phone || previous?.phone } : {});
  };
  const picker = !!account?.participants.length && <label className="sport-participant-picker">{IS_SPARTA ? <><span className="sport-participant-avatar" aria-hidden="true">{(participant?.name || "У").split(/\s+/).slice(0, 2).map((part) => part[0]).join("").toUpperCase()}</span><span className="sport-participant-caption">Участник <strong>{participant?.name}</strong></span></> : "Участник"}<select ref={participantPicker} aria-label="Участник" disabled={busy || !!refreshId || !!resumedInvoice} value={participant?.id ?? ""} onChange={(event) => { setPreview(undefined); selectParticipant(event.target.value ? Number(event.target.value) : undefined); setActivePayment(undefined); setPaymentOpen(false); setEditProfile(undefined); setBillingPeriod(undefined); setCoachId(undefined); setPickedVenue(undefined); setLessons(undefined); }}>
    {selectedPlan && <option value="">Выберите спортсмена</option>}
    {account.participants.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
  </select></label>;
  const sections = <nav className="filters" aria-label="Разделы кабинета">
    {(dashboard ? [["profile", "Главная"], ["training", "Тренировки"], ["payment", "Абонементы"], ["athletes", "Профиль"]] :
      [["profile", "Профиль"], ["training", "Мои тренировки"], ["payment", "Абонементы и оплата"]])
      .map(([key, label]) => <button key={key} type="button" aria-pressed={section === key} className="btn btn-black" onClick={() => {
        if (dashboard) window.history.replaceState(null, "", spartaCabinetSection(key));
        setSection(key);
      }}>
        {label}
        {dashboard && key === "training" && upcoming.length > 0 && <span className="sport-cabinet-count" aria-hidden="true">{upcoming.length}</span>}
      </button>)}
  </nav>;

  const loginPath = checkoutOnly ? `${APP_BASE_PATH}/buy` : CABINET_RETURN && !IS_SPARTA ? "/sport/bookings" : `${APP_BASE_PATH}/account`;
  const loginReturn = encodeURIComponent(`${loginPath}${location.search}`);
  const checkoutLayout = IS_SPARTA && checkoutOnly;
  const dashboardCopy = section === "training" ? ["Тренировки", "Мои тренировки", "Проверьте ближайшие занятия, заявки и посещения."]
    : section === "payment" ? ["Абонементы", "Мои абонементы", "Здесь видны ваши абонементы и их статус."]
    : section === "athletes" ? ["Профиль", "Профиль", "Управляйте данными спортсмена."]
    : ["Главная", "", "Здесь видны ваши записи на тренировки и статус абонемента."];

  return <><main hidden={IS_SPARTA && checkoutOnly && paymentOpen && !!activeMembership?.payment} className={`sport-cabinet ${IS_SPARTA ? "sparta-account" : ""} ${checkoutOnly ? "sport-public-checkout" : ""} ${dashboard ? "sparta-dashboard" : ""} ${dashboard && section === "profile" ? "sparta-athlete-overview" : ""}`}>
    <section className="account-page">
      <div className="account-card">
        {checkoutLayout && <a className="sparta-checkout-back" href={`${APP_BASE_PATH}/buy`}>← К абонементам</a>}
        <div className="sport-cabinet-title">
          {!checkoutLayout && !(dashboard && section === "profile") && <span>{dashboard ? `Личный кабинет / ${dashboardCopy[0]}` : `Руми Спорт${CABINET_RETURN || checkoutOnly ? ` · ${GYM_NAME}` : ""}`}</span>}
          <h1>{requestedTariff ? requestedRenewal ? "Продление абонемента" : "Оформление абонемента" : dashboard ? dashboardCopy[1] || "Личный кабинет" : section === "athletes" ? "Профиль" : "Личный кабинет"}</h1>
          {dashboard && section !== "profile" && <p>{dashboardCopy[2]}</p>}
          {checkoutLayout ? <p>Выберите участника и параметры тренировок, затем проверьте срок действия и сумму.</p>
            : checkoutOnly && selectedPlan && <p className="sport-public-selected">{selectedPlan.name}</p>}
        </div>
        {error && <p className="sport-app-alert" role="alert">{error}</p>}
        {loginRequired && <><p>{IS_SPARTA && checkoutOnly ? "Войдите или зарегистрируйтесь, чтобы оформить абонемент." : "Войдите с номером телефона, который указали при записи."}</p>
          <div className="sport-account-auth-actions">
            <a className={`btn ${IS_SPARTA && checkoutOnly ? "btn-red" : "btn-black"}`} href={`/sport/login?redirect=${loginReturn}`}>Войти</a>
            <a className="btn btn-black" href={`/sport/register?redirect=${loginReturn}`}>Зарегистрироваться</a>
          </div></>}
        {dashboard && section === "profile" ? null : dashboard ? <aside className="sport-cabinet-sidebar">{picker}{sections}
          {contactUrl && <div className="sport-cabinet-help"><strong>Нужна помощь?</strong><a href={contactUrl} target="_blank" rel="noreferrer">Написать клубу <Arrow /></a></div>}
        </aside> : !checkoutLayout && picker}
        {message && <p role="status">{message}</p>}
        {account && <>
          {!checkoutOnly && !dashboard && sections}
          {(section === "profile" || section === "athletes") && <div className="account-records sport-profile">
            {dashboard && <section className="sport-profile-card" aria-label="Данные аккаунта">
              <div className="sport-profile-details">
                <div><small>ФИО аккаунта</small><strong>{account.profile?.name || "Не указано"}</strong></div>
              </div>
              {editAccountName ? <form className="form sport-checkout-fields sport-athlete-edit" onSubmit={(event) => {
                event.preventDefault();
                const name = String(new FormData(event.currentTarget).get("full_name") ?? "").trim();
                void perform(async () => {
                  if (name.split(/\s+/).length < 2) throw new Error("Укажите фамилию и имя.");
                  const response = await fetch("/api/v1/users/me", {
                    method: "PATCH",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ full_name: name }),
                  });
                  if (!response.ok) {
                    const error = await response.json().catch(() => null);
                    throw new Error(typeof error?.detail === "string" ? error.detail : "Не удалось сохранить ФИО.");
                  }
                  await refresh();
                  setEditAccountName(false);
                  setMessage("ФИО аккаунта сохранено.");
                });
              }}>
                <label>Фамилия, имя, отчество (при наличии)
                  <input name="full_name" autoComplete="name" autoFocus required maxLength={100} defaultValue={account.profile?.name} disabled={busy} />
                </label>
                <button className="btn btn-red" disabled={busy}>Сохранить</button>
                <button className="admin-secondary" type="button" disabled={busy} onClick={() => setEditAccountName(false)}>Отмена</button>
              </form> : <div className="sport-profile-actions">
                <button type="button" className="admin-secondary" disabled={busy} onClick={() => setEditAccountName(true)}>Изменить ФИО аккаунта</button>
              </div>}
            </section>}
            {dashboard && section === "profile" && <h2 className="sparta-overview-profile"><FlowIcon name="person" />Профиль</h2>}
            {!dashboard && <h2>Карточка спортсмена</h2>}
            <div className="sport-profile-card">
              <div className="sport-profile-details">
                {dashboard && section === "profile" ? account.participants.filter(item => item.kind === "child").map(item => <div key={item.id}>
                  <small>Ребёнок</small><strong>{item.name}</strong>
                  <button type="button" className="admin-secondary" disabled={busy} onClick={() => { selectParticipant(item.id); setEditProfile("edit"); }}>Изменить</button>
                </div>) : <div><small>{participant?.kind === "child" ? "Ребёнок" : "Участник"}</small><strong>{participant?.name || account.profile?.name || "Имя не указано"}</strong>{participant?.age != null && <small>Возраст: {participant.age}</small>}</div>}
                {section !== "profile" && participant?.kind === "child" && <div><small>Представитель</small><strong>{account.profile?.name || "ФИО не указано"}</strong></div>}
                {participant?.height_cm && <div><small>Рост</small><strong>{participant.height_cm} см</strong></div>}
                {participant?.weight_kg && <div><small>Вес</small><strong>{participant.weight_kg} кг</strong></div>}
                <div><small>Телефон</small><strong>{account.profile?.phone || "Не указан"}</strong></div>
              </div>
              <div className="sport-profile-actions">
              <button type="button" className="btn btn-black" disabled={busy} onClick={() => { newChild(); setEditProfile("child"); }}>Добавить ребёнка</button>
                {dashboard && section !== "profile" && <a className="admin-secondary" href="/sport/profile">Изменить ФИО в аккаунте</a>}
                {!account.participants.some((item) => item.kind === "self") && <button type="button" className="btn btn-black" onClick={() => setEditProfile("self")}>Добавить себя</button>}
                {participant && <button type="button" className="btn btn-black" onClick={() => setEditProfile("edit")}>Изменить данные спортсмена</button>}
              </div>
            </div>
            {editProfile && <form key={editProfile + participant?.id} className="form sport-checkout-fields sport-athlete-edit" onSubmit={(event) => {
              event.preventDefault();
              const fields = new FormData(event.currentTarget);
              const kind = editProfile === "edit" ? participant?.kind : editProfile;
              void perform(async () => {
                const result = await sportRequest<{ id: number }>(GYM_SLUG, editProfile === "edit" ? `/account/participants/${participant?.id}` : "/account/participants", {
                  method: editProfile === "edit" ? "PUT" : "POST", headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ kind, name: fields.get("name"), age: Number(fields.get("age")) || null, height_cm: Number(fields.get("height_cm")) || null, weight_kg: Number(fields.get("weight_kg")) || null, request_key: editProfile === "child" ? athleteCreateKey.current : undefined }),
                });
                await refresh(); selectParticipant(result.id); setEditProfile(undefined);
                if (requestedTariff) setSection("payment");
              });
            }}>
              <label>ФИО<input name="name" required minLength={2} maxLength={100} defaultValue={editProfile === "edit" ? participant?.name : editProfile === "self" ? account.profile?.name : ""}/></label>
              {(editProfile === "child" || (editProfile === "edit" && participant?.kind === "child")) && <label>Возраст<input name="age" type="number" min={5} max={17} required defaultValue={editProfile === "edit" ? participant?.age ?? undefined : undefined}/></label>}
              {(editProfile === "self" || editProfile === "edit" && participant?.kind === "self") && <label>Возраст<input type="number" min={18} max={120} name="age" defaultValue={editProfile === "edit" ? participant?.age ?? "" : ""}/></label>}
              <AthleteMeasurements athlete={editProfile === "edit" ? participant : undefined} />
              <button className="btn btn-red" disabled={busy}>Сохранить</button>
            </form>}
            {dashboard && section === "athletes" && <section className="sport-cabinet-panel"><h2>Оплаченные занятия</h2><p>Занятий за текущий месяц: {account.paidLessons?.[participant?.id ?? 0] ?? 0}</p></section>}
          </div>}
          {dashboard && section === "profile" && <div className="sparta-overview-grid">
            <section className="sparta-flow-panel">
              <h2><FlowIcon name="ticket" />Абонемент</h2>
              <p>{activePass ? `${activePass.plan} · ${stateLabel(activePass)}` : nextPass ? stateLabel(nextPass) : "Активного абонемента нет"}</p>
              {picker}
              {openInvoice ? <button type="button" className="btn btn-red" onClick={() => openPayment(openInvoice.id)}>Открыть счёт · {priceRub(openInvoice.amount)}</button>
                : <a className="btn btn-red" href={participant && !previousPass ? `${purchaseUrl}?participant=${participant.id}` : purchaseUrl}>{previousPass ? "Продлить абонемент" : "Оформить абонемент"}</a>}
              <a href={spartaCabinetSection("payment")}>Мои абонементы</a>
            </section>
            <section className="sparta-flow-panel">
              <h2><FlowIcon name="calendar" />Расписание</h2>
              <p>{pending.length ? "Есть заявки без подтверждённого времени" : nearest ? "Ближайшая запись" : "У вас пока нет записи"}</p>
              {nearest && <div className="sparta-overview-session"><time dateTime={nearest.date}>{fmtDate(nearest.date)}<strong>{nearest.time}</strong></time>
                <span><b>{nearest.discipline || "Тренировка"}</b><small>{[nearest.gym, nearest.coach].filter(Boolean).join(" · ")}</small></span></div>}
              <a className="btn btn-black" href={`${APP_BASE_PATH}/schedule`}>Смотреть расписание клуба</a>
              <a href={spartaCabinetSection("training")}>Мои тренировки</a>
            </section>
          </div>}
          {section === "training" && <div className="account-records">
            {requestedBooking && (targetBooking ? <div ref={bookingFocus} tabIndex={-1} className="sport-booking-target" aria-label="Выбранная заявка">
              <h2>Ваша заявка</h2>
              <p>{targetBooking.childName || targetBooking.name}</p>
              {showBooking(targetBooking)}
            </div> : <p role="status">Заявка недоступна в этом аккаунте. Проверьте номер телефона, указанный при записи.</p>)}
            {dashboard ? <section className="sport-cabinet-hero">
              <p className="sport-cabinet-kicker">Расписание</p>
              <h2>{upcoming.length || groupSlots.length ? "Предстоящие тренировки" : "Нет предстоящих тренировок"}</h2>
              <p>После записи здесь появятся время, зал и статус занятия.</p>
              <button type="button" className="btn btn-black" onClick={bookForParticipant}>Выбрать тренировку <Arrow /></button>
            </section> : <h2>Мои тренировки</h2>}
            {!dashboard && !upcoming.length && <p>Ближайших записей нет.</p>}
            {upcoming.filter((item) => item.id !== targetBooking?.id).map(showBooking)}
            {pending.some((item) => item.id !== targetBooking?.id) && <><h3>Заявки без времени</h3>{pending.filter((item) => item.id !== targetBooking?.id).map(showBooking)}</>}
            {!!groupSlots.length && <><h3>По расписанию группы</h3>
              {groupSlots.map((slot, index) => <div key={`${slot.id}:${slot.date}:${index}`}>
                <b>{fmtDate(slot.date)} · {slot.time}</b><span>{slot.gym} · {slot.coach} · {slot.discipline}</span><small>Занятие в расписании</small>
              </div>)}</>}
            {history.some((item) => item.id !== targetBooking?.id) && <details><summary>История тренировок и посещений</summary>{history.filter((item) => item.id !== targetBooking?.id).map(showBooking)}</details>}
            {dashboard && !history.some((item) => item.id !== targetBooking?.id) && <section className="sport-cabinet-panel"><h2>История посещений</h2><p>Посещённых тренировок пока нет.</p></section>}
          </div>}
          {section === "payment" && <div className="account-records">
            {dashboard && !selectedPlan ? <section className="sport-cabinet-hero">
              <p className="sport-cabinet-kicker">Абонемент</p>
              <h2>{activePass?.plan || "Выберите абонемент"}</h2>
              <p>{activePass ? stateLabel(activePass) : nextPass ? stateLabel(nextPass) : "Действующего абонемента пока нет."}</p>
              <a className="btn btn-black" href={purchaseUrl}>{previousPass ? "Продлить абонемент" : "Выбрать тариф"} <Arrow /></a>
              {previousPass && <a className="admin-secondary" href={`${APP_BASE_PATH}/buy`}>Все доступные абонементы</a>}
            </section> : !selectedPlan && <h2>Абонементы и оплата</h2>}
            {!dashboard && !selectedPlan && <a className="btn btn-black" href={`${APP_BASE_PATH}/prices`}>Выбрать тариф</a>}
            {requestedInvoice && !resumedInvoice && <p role="alert">Счёт недоступен в этом аккаунте.</p>}
            {resumedInvoice?.payment && <section className="sport-checkout-summary">
              <p>{invoiceStatus(resumedInvoice.payment)} · {priceRub(resumedInvoice.payment.amount)}</p>
              <button type="button" className="btn btn-red" onClick={() => openPayment(resumedInvoice.payment!.id)}>Открыть заказ</button>
              <a href={`${APP_BASE_PATH}/account?section=payment`}>К моим абонементам</a>
            </section>}
            <div className="sparta-checkout-layout">
            <div className="sparta-checkout-options">
            {selectedPlan && !requestedInvoice && <div className="sport-checkout-person">
              {checkoutLayout ? <><h2 className="sparta-checkout-step"><span>1</span>Кто будет тренироваться</h2>{picker}</>
                : IS_SPARTA && <h3>1. Условия абонемента</h3>}
              {!IS_SPARTA && <h3>За кого оформляем абонемент</h3>}
              {!IS_SPARTA && participant && <p>{participant.name}{participant.kind === "child" && participant.age != null ? ` · возраст ${participant.age}` : ""}</p>}
              {participant?.kind === "child" && <p>Представитель: {account.profile?.name || "не указан"} · {account.profile?.phone || "телефон не указан"}</p>}
              {!participant && <p>{account.participants.length ? "Выберите, на кого оформить абонемент." : "Добавьте себя или ребёнка, чтобы продолжить оформление."}</p>}
              {!participant && <div className="sport-profile-actions">
                {!account.participants.some((item) => item.kind === "self") && <button type="button" className="btn btn-black" onClick={() => setCheckoutPerson("self")}>Добавить себя</button>}
                <button type="button" className="btn btn-black" disabled={busy} onClick={() => { newChild(); setCheckoutPerson("child"); }}>Добавить ребёнка</button>
              </div>}
              {checkoutPerson && <form className="form sport-checkout-fields" key={checkoutPerson} onSubmit={(event) => {
                event.preventDefault();
                const fields = new FormData(event.currentTarget);
                void perform(async () => {
                  const created = await sportRequest<{ id: number }>(GYM_SLUG, "/account/participants", {
                    method: "POST", headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({
                      kind: checkoutPerson, name: fields.get("name"),
                      age: checkoutPerson === "child" ? Number(fields.get("age")) : null,
                      height_cm: Number(fields.get("height_cm")) || null,
                      weight_kg: Number(fields.get("weight_kg")) || null,
                      request_key: checkoutPerson === "child" ? athleteCreateKey.current : undefined,
                    }),
                  });
                  await refresh();
                  selectParticipant(created.id);
                  setCheckoutPerson(undefined);
                });
              }}>
                <label>{checkoutPerson === "self" ? "Ваше имя и фамилия" : "Имя и фамилия ребёнка"}<input name="name" required minLength={2} maxLength={100} autoComplete={checkoutPerson === "self" ? "name" : "off"} defaultValue={checkoutPerson === "self" ? account.profile?.name : ""} /></label>
                {checkoutPerson === "child" && <label>Возраст ребёнка<input name="age" type="number" inputMode="numeric" min={5} max={17} placeholder="От 5 до 17 лет" required /></label>}
                <button className="btn btn-red" disabled={busy}>Сохранить участника</button>
              </form>}
            </div>}
            {checkoutLayout && participant && !requestedInvoice && (assigned || chooseStartDate || packagePlan || checkoutPeriod) && <h2 className="sparta-checkout-step sparta-checkout-training"><span>2</span>Параметры тренировок</h2>}
            <div className="sparta-checkout-parameters">
            {assigned && participant && !requestedInvoice && <fieldset className="sport-billing-period sport-checkout-assignment" aria-label={checkoutLayout ? "Тренер и зал" : undefined} disabled={busy}>
              {!checkoutLayout && <legend>Тренер и зал</legend>}
              {!chooseStartDate && coachChoices.length === 1 ? <p>Тренер: {coachChoices[0].coach}</p> : <label>Тренер<select required value={coachId} onChange={event => { setCoachId(Number(event.target.value)); setPickedVenue(0); }}>
                <option value={0}>Выберите тренера</option>
                {coachChoices.map(row => <option key={row.coachId} value={row.coachId}>{row.coach}</option>)}
              </select></label>}
              {(chooseStartDate || !!coachId) && (!chooseStartDate && venues.length === 1 ? !checkoutLayout && <p>Зал: {venues[0].gym}</p> : <label>Зал<select required disabled={!coachId} value={venueId} onChange={event => setPickedVenue(Number(event.target.value))}>
                <option value={0}>Выберите зал</option>
                {venues.map(row => <option key={row.venueId} value={row.venueId}>{row.gym}</option>)}
              </select></label>)}
              {choiceError && <p role="alert">{choiceError}</p>}
              {renewal && previousAssignment && !validPrevious && choices.length > 0 && <p>Прежнее сочетание тренера и зала недоступно для этого тарифа. Выберите доступный вариант.</p>}
            </fieldset>}
            {chooseStartDate && participant && !requestedInvoice && <div className="sport-billing-period">
              <label>{selectedPlan?.checkout_settings?.duration_days === 1 ? "Дата тренировки" : "Дата начала абонемента"}
                <input type="date" required disabled={busy} min={earliestStart} value={startDate} onChange={event => setStartDate(event.target.value)} />
              </label>
              {startDate && !dateReady && <p role="status">Выберите сегодняшнюю или будущую дату.</p>}
            </div>}
            {packagePlan && participant && !requestedInvoice && <div className="sport-billing-period">
              <label>Занятий в пакете<select value={lessons} disabled={busy} onChange={event => setLessons(Number(event.target.value))}>
                {variants.map(n => <option key={n}>{n}</option>)}
              </select></label>
            </div>}
            </div>
            {checkoutLayout && assigned && !chooseStartDate && participant && !requestedInvoice && venues.length === 1 && <p className="sparta-checkout-venue">Зал: {venues[0].gym}</p>}
            {checkoutPeriod && participant && !requestedInvoice && <fieldset className="sport-billing-period" disabled={busy || !!checkoutInvoice?.payment}>
              <legend>Период оплаты</legend>
              <label><input type="radio" name="membership-period" checked={checkoutPeriod === "current"} onChange={() => { setPreview(undefined); setBillingPeriod("current"); }} /> До конца месяца начала</label>
              <label><input type="radio" name="membership-period" checked={checkoutPeriod === "current_and_next"} onChange={() => { setPreview(undefined); setBillingPeriod("current_and_next"); }} /> Месяц начала и следующий</label>
              {checkoutInvoice?.payment && <small>Для участника уже есть счёт. Его период указан в деталях оплаты.</small>}
            </fieldset>}
            {IS_SPARTA && selectedPlan && participant && !requestedInvoice && <details className="sport-checkout-promo"><summary>{promo ? `Промокод: ${promo}` : checkoutLayout ? "Добавить промокод" : "У меня есть промокод"}</summary><form onSubmit={(event) => {
              event.preventDefault();
              setPromo(promoInput.trim());
            }}>
              <label>Промокод<input maxLength={64} value={promoInput} onChange={event => setPromoInput(event.target.value)} /></label>
              <button type="submit" className="btn btn-black" disabled={busy || !promoInput.trim()}>Применить</button>
              {promo && <button type="button" className="btn btn-black" disabled={busy} onClick={() => { setPromo(""); setPromoInput(""); }}>Убрать код</button>}
            </form></details>}
            {selectedPlan && quoteError?.key === quoteKey && <p role="status">{quoteError.message}</p>}
            {account && requestedRefresh && !refreshId && <p role="alert">Счёт недоступен в этом аккаунте.</p>}
            {selectedPlan && participant && !requestedInvoice && dateReady && (!requestedRefresh || refreshId) && (!assigned || venueId > 0) && !quote && quoteError?.key !== quoteKey && <p role="status">Рассчитываем стоимость…</p>}
            </div>
            {selectedPlan && quote && participant && !requestedInvoice && <div className="sport-checkout-summary">
              {checkoutLayout && <h2>Ваш абонемент</h2>}
              <div className="sparta-checkout-meta">
              <span>{checkoutLayout ? "Тариф" : ""}<b>{checkoutInvoice?.plan || selectedPlan.name}</b></span>
              {(!checkoutLayout || checkoutInvoice?.payment?.name && checkoutInvoice.payment.name !== participant.name) && <span>Участник: {checkoutInvoice?.payment?.name || participant.name}</span>}
              {checkoutLayout && packagePlan && <span>Пакет<b>{lessons} трен.</b></span>}
              <span>{checkoutLayout ? "Период" : "Период:"} <b>{fmtDueDate(checkoutInvoice?.startsOn || quote.startsOn)}{quote.endsOn ? ` — ${fmtDueDate(quote.endsOn)}` : ""}</b></span>
              </div>
              {!refreshId && <button type="button" className="admin-secondary" onClick={() => {
                participantPicker.current?.focus();
                try { participantPicker.current?.showPicker?.(); } catch { /* The focused native select remains available. */ }
              }}>Изменить участника</button>}
              {packagePlan && !checkoutLayout && <span>Тренировок в пакете: {lessons}</span>}
              {IS_SPARTA && !assigned && selectedPlan.monthly && <span>Все залы и тренеры клуба. Занятия бронируются отдельно.</span>}
              <PriceSummary amount={Number(quote.amount)} parts={quote.parts} endsOn={quote.endsOn} checkout={checkoutLayout} />
              {!quote.endsOn && <span>Срок действия уточнит клуб</span>}
              {quote.dueDate && <small>Оплатить до {fmtDueDate(quote.dueDate)} включительно</small>}
              <button ref={paymentTrigger} className="btn btn-red sport-checkout-primary" disabled={busy} onClick={() => {
                if (checkoutInvoice?.payment) {
                  const paymentUrl = IS_SPARTA ? undefined : onlinePaymentUrl(settings, checkoutInvoice.payment);
                  if (paymentUrl) {
                    window.location.assign(paymentUrl);
                    return;
                  }
                  openPayment(checkoutInvoice.payment.id);
                  return;
                }
                void perform(async () => {
                const details = JSON.stringify([quoteKey, quote]);
                const attempt = search.get("attempt");
                if (purchaseRequest.current?.details !== details) {
                  const key = crypto.randomUUID();
                  purchaseRequest.current = { details, key, participantId: participant.id, coachId, venueId,
                    startDate: startDate || undefined, lessons: packagePlan ? lessons : undefined, promo, period: checkoutPeriod, quoteKey, quote };
                  try {
                    if (attempt) sessionStorage.removeItem(`sport:${GYM_SLUG}:attempt:${attempt}`);
                    sessionStorage.setItem(`sport:${GYM_SLUG}:attempt:${key}`, JSON.stringify(purchaseRequest.current));
                  } catch { /* Storage is optional. */ }
                  search.set("attempt", key);
                  window.history.replaceState(null, "", `${location.pathname}?${search}`);
                }
                const response = await fetch(`/api/v1/sport/organizations/${encodeURIComponent(GYM_SLUG)}/account/memberships`, {
                  method: "POST", headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ participant_id: participant.id, plan_code: selectedPlan.id, request_key: purchaseRequest.current.key, promo_code: promo, coach_id: assigned ? coachId : undefined, venue_id: assigned ? venueId : undefined, start_date: startDate || undefined, lessons: packagePlan ? lessons : undefined, billing_period: checkoutPeriod, refresh_payment_id: refreshId ? Number(refreshId) : undefined, expected: quote }),
                });
                const result = await response.json();
                if (response.status === 409 && result.detail?.quote) {
                  setPreview({ key: quoteKey, quote: result.detail.quote });
                  setMessage("Сумма или период изменились. Проверьте новые условия и подтвердите ещё раз.");
                  return;
                }
                if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Не удалось оформить абонемент");
                try { sessionStorage.removeItem(`sport:${GYM_SLUG}:attempt:${purchaseRequest.current.key}`); } catch { /* Storage is optional. */ }
                search.delete("attempt");
                search.delete("refresh");
                search.set("invoice", result.payment.id);
                window.history.replaceState(null, "", `${location.pathname}?${search}`);
                const paymentUrl = IS_SPARTA ? undefined : onlinePaymentUrl(settings, result.payment);
                if (paymentUrl) {
                  window.location.assign(paymentUrl);
                  return;
                }
                await refresh();
                setPreview({ key: quoteKey, quote: { ...quote, paymentId: result.payment.id } });
                openPayment(result.payment.id);
                });
              }}>{checkoutInvoice?.payment ? "Открыть счёт" : refreshId ? "Подтвердить новый расчёт" : "Перейти к оплате"}{checkoutLayout && <Arrow />}</button>
              {checkoutLayout && <small className="sparta-checkout-next">На следующем шаге вы выберете способ оплаты.</small>}
            </div>}
            </div>
            {!memberships.length && !selectedPlan && (dashboard ? <section className="sport-cabinet-panel"><h2>История абонементов</h2><p>Оформленных абонементов пока нет.</p></section> : <p>Абонементов пока нет.</p>)}
            {!checkoutOnly && membershipSections.map(({ title, items }) => <section className="sport-membership-list" key={title}>
              <h3>{title}</h3>
              {items.map((membership) => {
              const payment = membership.payment?.status === "pending" && reviewedPayment?.id === membership.payment.id ? reviewedPayment : membership.payment;
              return <div className="sport-membership-record" key={membership.id}>
                <b>{membership.plan} · {membership.club}</b>
                <span>{payment?.name || participant?.name}</span>
                <span>Абонемент: {stateLabel(membership)}</span>
                {IS_SPARTA && membership.group && <span>Группа: {membership.group.discipline} · {membership.group.gym} · {membership.group.time}</span>}
                {payment && <>
                  <span>Счёт: {invoiceStatus(payment)} · {priceRub(payment.amount)}</span>
                  {payment.dueDate && <small>Оплатить до {fmtDueDate(payment.dueDate)} включительно</small>}
                  {payment.paidAt && <small>Дата оплаты: {fmtDate(payment.paidAt)}</small>}
                  {(IS_SPARTA || payment.status !== "paid") && <button className="btn btn-black" type="button" onClick={() => openPayment(payment.id)}>{payment.status === "paid" || payment.reviewRequestedAt ? "Посмотреть статус" : "Открыть счёт"}</button>}
                </>}
              </div>;
              })}
            </section>)}
          </div>}
        </>}
        {!dashboard && !checkoutOnly && !(selectedPlan && section === "payment") && <button className="btn btn-red" onClick={bookForParticipant}><span>Записаться на тренировку{!IS_SPARTA && participant ? ` · ${participant.name}` : ""}</span> <Arrow /></button>}
      </div>
    </section>
  </main>
    {IS_SPARTA && paymentOpen && activeMembership?.payment && (() => {
      const payment = activeMembership.payment;
      const close = () => { setPaymentOpen(false); setMessage(""); };
      const report = (label: string, style = "btn btn-red") => <button type="button" className={style}
        disabled={busy || !!payment.reviewRequestedAt} onClick={() => void perform(async () => {
          const result = await sportRequest<{ payment: Payment }>(GYM_SLUG, `/account/payments/${payment.id}/review`, { method: "POST" });
          setReviewedPayment(result.payment);
          void refresh().then(() => setReviewedPayment(current => current?.id === result.payment.id ? undefined : current)).catch(() => {});
        })}>{label}</button>;
      const period = fmtDueDate(activeMembership.startsOn) + (activeMembership.endsOn ? " — " + fmtDueDate(activeMembership.endsOn) : "");
      const content = payment.status === "paid" || payment.reviewRequestedAt ?
        <FlowState id={paymentHeading} eyebrow="Оплата абонемента" title={payment.status === "paid" ? "Оплата подтверждена" : "Платёж на проверке"}
          icon={payment.status === "paid" ? "check" : "clock"} heading={payment.status === "paid" ? stateLabel(activeMembership) : "Платёж передан клубу"}>
          <p>{activeMembership.plan} · {period}</p><a className="btn btn-red" href={spartaCabinetSection("payment")}>Перейти к абонементам</a>
        </FlowState> : payment.overdue ?
        <FlowState id={paymentHeading} eyebrow="Оплата абонемента" title="Срок оплаты истёк" icon="clock" heading="Обновите расчёт перед оплатой">
          <p>Если вы уже перевели деньги, отправьте платёж на проверку.</p>
          {activeMembership.planCode ? <a className="btn btn-red" href={APP_BASE_PATH + "/buy?" + new URLSearchParams({ tariff: activeMembership.planCode, refresh: payment.id })}>Обновить расчёт</a>
            : <p>Для нового расчёта обратитесь в клуб.</p>}
          {report("Я уже оплатил", "link")}
        </FlowState> : paymentMethod === "transfer" ?
        <FlowState id={paymentHeading} eyebrow="Оплата абонемента" title="По реквизитам" icon="bank" heading="Перевод по реквизитам">
          <p>Сверьте получателя, сумму и назначение платежа в приложении банка.</p>
          <BankTransferDetails payment={payment} settings={settings} heading={false} />
          {report("Я оплатил · отправить на проверку")}
          {paymentMethods.length > 1 && <button type="button" className="link" onClick={() => setPickedPaymentMethod(paymentMethods.find(method => method.id !== "transfer")?.id)}>Другой способ оплаты</button>}
        </FlowState> :
        <section>
          <p className="sparta-flow-kicker">Абонемент «Спарта»</p>
          <h2 className="sparta-flow-title" id={paymentHeading}>Оплата абонемента</h2>
          <div className="sparta-payment-layout">
            <section className="sparta-flow-panel sparta-payment-methods">
              <h3>Как хотите оплатить?</h3>
              {paymentMethods.length > 1 && <fieldset className="sparta-payment-choices" aria-label="Способ оплаты">
                {paymentMethods.map(method => <button type="button" key={method.id} aria-pressed={paymentMethod === method.id}
                  onClick={() => setPickedPaymentMethod(method.id)}>{method.id === "qr" ? "По QR-коду" : method.id === "transfer" ? "По реквизитам" : method.label}</button>)}
              </fieldset>}
              {!paymentMethod && <p>Уточните способ оплаты у клуба.</p>}
              {paymentMethod === "club" && <p>Счёт сохранён. Оплатите его у администратора клуба.</p>}
              {paymentMethod === "qr" && settings?.qr_url && <div className="sparta-qr-instructions">
                <img src={settings.qr_url} width={110} height={110} alt="QR клуба для оплаты" />
                <div>
                  <strong>Откройте приложение банка</strong>
                  {payment.parts?.some((part) => part.manualAdjustment)
                    ? <p>QR содержит реквизиты клуба. В приложении банка введите <strong>{priceRub(payment.amount)}</strong>.</p>
                    : <p>Наведите камеру на QR-код и проверьте сумму.</p>}
                </div>
              </div>}
              {paymentMethod === "link" && <a className="btn btn-red" href={onlinePaymentUrl(settings, payment)}>Открыть платёжную ссылку</a>}
              {paymentMethod && paymentMethod !== "club" && <>
                <h3>Уже перевели деньги?</h3>
                {report("Я оплатил(а)")}
                <small>Абонемент станет доступен после подтверждения оплаты клубом.</small>
              </>}
            </section>
            <section className="sparta-flow-panel sparta-payment-summary">
              <ol className="sparta-payment-steps"><li>1. Оформление</li><li aria-current="step">2. Оплата</li><li>3. Проверка</li></ol>
              <h3>{activeMembership.plan}</h3>
              <dl className="sparta-flow-details"><dt>Спортсмен</dt><dd>{payment.name}</dd><dt>Период</dt><dd>{period}</dd></dl>
              <PriceSummary amount={payment.amount} parts={payment.parts} endsOn={activeMembership.endsOn} checkout />
            </section>
          </div>
        </section>;
      return checkoutOnly ? <main className="sparta-client-flow sparta-payment-page">
        <button type="button" className="sparta-checkout-back link" onClick={close}>← К абонементу</button>
        {content}{message && <p className="sparta-payment-error" role="alert">{message}</p>}
      </main> : <Modal centered className="sparta-client-payment" labelledBy={paymentHeading} returnFocus={paymentTrigger} onClose={close}>
        {content}{message && <p className="sparta-payment-error" role="alert">{message}</p>}
      </Modal>;
    })()}
    {!IS_SPARTA && paymentOpen && activeMembership?.payment && <Modal centered className="sport-payment-modal" labelledBy={paymentHeading} returnFocus={paymentTrigger} onClose={() => { setPaymentOpen(false); setMessage(""); }}>
      <>
      <h2 id={paymentHeading}>{IS_SPARTA ? "2. Оплата абонемента" : "Оплата абонемента"}</h2>
      <p className="sport-payment-person">Спортсмен: {activeMembership.payment.name} · {activeMembership.plan}</p>
      {account?.profile && <p>Владелец аккаунта: {account.profile.name || account.profile.phone}</p>}
      <p>Счёт: {invoiceStatus(activeMembership.payment)}</p>
      {IS_SPARTA && <p>Период с {fmtDueDate(activeMembership.startsOn)}{activeMembership.endsOn ? ` по ${fmtDueDate(activeMembership.endsOn)}` : ""}</p>}
      <PriceSummary amount={activeMembership.payment.amount} parts={activeMembership.payment.parts} endsOn={activeMembership.endsOn} />
      {activeMembership.payment.overdue ? <div className="sport-payment-actions">
        <p>Срок оплаты счёта истёк. Если перевод уже сделан, сообщите клубу об оплате этого счёта.</p>
        {activeMembership.planCode && !activeMembership.payment.parts?.some((part) => part.manualAdjustment) ? <a className="btn btn-black" href={`${APP_BASE_PATH}/buy?${new URLSearchParams({ tariff: activeMembership.planCode, refresh: activeMembership.payment.id })}`}>Обновить расчёт</a>
          : <p>Для обновления счёта обратитесь к администратору клуба.</p>}
      </div> : <>
      {paymentMethods.length > 1 && <fieldset className="sport-billing-period">
        <legend>Способ оплаты</legend>
        {paymentMethods.map((method) => <label key={method.id}><input type="radio" name="payment-method" checked={paymentMethod === method.id} onChange={() => setPickedPaymentMethod(method.id)} /> {method.label}</label>)}
      </fieldset>}
      {!paymentMethod && <p>Уточните способ оплаты у клуба.</p>}
      {paymentMethod === "club" && <p>Счёт сохранён. Оплатите его у администратора клуба.</p>}
      {paymentMethod === "transfer" && <BankTransferDetails payment={activeMembership.payment} settings={settings} />}
      {paymentMethod === "qr" && settings?.qr_url && <div className="sport-payment-qr-block"><img className="sport-payment-qr" src={settings.qr_url} width={220} height={220} alt="QR клуба для оплаты" /><p>Наведите камеру в приложении банка на QR-код.</p></div>}
      <div className="sport-payment-links">
        {!IS_SPARTA && <button className="btn btn-black" type="button" onClick={() => void perform(async () => {
          await navigator.clipboard.writeText(activeMembership.payment!.amount.toFixed(2).replace(".", ","));
          setMessage("Сумма скопирована.");
        })}>Скопировать сумму</button>}
        {paymentMethod === "link" && <a className="btn btn-red" href={onlinePaymentUrl(settings, activeMembership.payment)}>Открыть платёжную ссылку</a>}
      </div>
      </>}
      <div className="sport-payment-actions">
        {(activeMembership.payment.overdue || (paymentMethod && paymentMethod !== "club")) && <button className="btn btn-red" disabled={busy || !!activeMembership.payment.reviewRequestedAt} onClick={() => void perform(async () => {
          const payment = activeMembership.payment!;
          const result = await sportRequest<{ payment: Payment }>(GYM_SLUG, `/account/payments/${payment.id}/review?expected_amount=${payment.amount.toFixed(2)}`, { method: "POST" });
          setReviewedPayment(result.payment);
          void refresh().then(() => {
            setReviewedPayment((current) => current?.id === result.payment.id ? undefined : current);
          }).catch(() => {});
        })}>{activeMembership.payment.reviewRequestedAt ? "На проверке" : activeMembership.payment.overdue ? "Я уже оплатил" : "Я оплатил"} <Arrow /></button>}
        <button className="btn btn-black" type="button" onClick={() => setPaymentOpen(false)}>Закрыть</button>
      </div>
      </>
    </Modal>}
  </>;
}

/* ---------------- modals ---------------- */

function Modal({ onClose, children, centered = false, className = "", label = "Информация клуба", labelledBy, returnFocus, inline = false, workspaceScreen = false, screenBackLabel = "← Назад" }: { onClose: () => void; children: React.ReactNode; centered?: boolean; className?: string; label?: string; labelledBy?: string; returnFocus?: React.RefObject<HTMLElement | null>; inline?: boolean; workspaceScreen?: boolean; screenBackLabel?: string }) {
  const panel = useRef<HTMLDivElement>(null);
  const close = useRef(onClose);
  close.current = onClose;
  const paymentModal = className.includes("payment-confirm-modal") || className.includes("payment-adjustment-modal");
  useEffect(() => {
    if (inline) return;
    const previousFocus = document.activeElement as HTMLElement | null;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const focusable = () => Array.from(panel.current?.querySelectorAll<HTMLElement>('button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex="0"]') ?? []).filter(item => item.getClientRects().length > 0);
    panel.current?.focus();
    const f = (e: KeyboardEvent) => {
      if (e.key === "Escape") { e.preventDefault(); close.current(); }
      if (e.key !== "Tab") return;
      const items = focusable();
      const first = items[0], last = items[items.length - 1];
      if (!first) { e.preventDefault(); return; }
      const outsideItems = !items.some((item) => item === document.activeElement);
      if (e.shiftKey && (document.activeElement === first || outsideItems)) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && (document.activeElement === last || outsideItems)) { e.preventDefault(); first.focus(); }
    };
    addEventListener("keydown", f);
    return () => {
      removeEventListener("keydown", f);
      document.body.style.overflow = previousOverflow;
      const target = previousFocus?.isConnected && previousFocus !== document.body ? previousFocus : returnFocus?.current;
      target?.focus({ preventScroll: true });
    };
  }, [inline, returnFocus]);
  if (inline) return IS_SPARTA ? <main className="sparta-client-flow">{children}</main>
    : <main className="sport-public-flow"><a href={APP_BASE_PATH} className="sport-public-back">← На сайт клуба</a><section className="sport-public-card">{children}</section></main>;
  if (workspaceScreen) return <section className={`admin-work-screen ${className}`} aria-label={labelledBy ? undefined : label}>
    <div ref={panel} className="admin-work-screen-content" tabIndex={-1} role="region" aria-label={labelledBy || label}>
      <div className="admin-work-screen-bar"><button type="button" className="admin-secondary" onClick={onClose}>{screenBackLabel}</button></div>
      {children}
    </div>
  </section>;
  return (
    <div className={`modal ${centered ? "modal-centered" : ""} ${className}`} onMouseDown={onClose}>
      <div ref={panel} className="modal-box" role="dialog" aria-modal="true" aria-labelledby={labelledBy} aria-label={labelledBy ? undefined : label} tabIndex={-1} onMouseDown={(e) => e.stopPropagation()}
        onKeyDown={(event) => {
          if (!paymentModal || event.key !== "Escape") return;
          event.preventDefault();
          event.stopPropagation();
          if (!(event.target as HTMLElement).closest(".admin-booking-select-menu")) close.current();
        }}>
        <button className="modal-x" onClick={onClose} aria-label="Закрыть">
          <Close />
        </button>
        {children}
      </div>
    </div>
  );
}

type IndividualService = { id: number; name: string; price: number; duration_minutes: number; dated_window?: boolean };

function IndividualBooking({ plan, coaches, agreements, onClose }: {
  plan?: Plan; coaches: Coach[]; agreements: TrainingAgreements | null; onClose: () => void;
}) {
  const [account, setAccount] = useState<ClientAccount>();
  const [personId, setPersonId] = useState("");
  const person = account?.participants.find((item) => String(item.id) === personId);
  const agreement = agreements?.[person?.kind === "child" ? "minor" : "adult"];
  useEffect(() => {
    const controller = new AbortController();
    sportRequest<ClientAccount>(GYM_SLUG, "/account", { signal: controller.signal }).then(setAccount).catch(() => {});
    return () => controller.abort();
  }, []);
  const [coach, setCoach] = useState("");
  const [services, setServices] = useState<IndividualService[]>([]);
  const [slotLoading, setSlotLoading] = useState(false);
  const [serviceId, setServiceId] = useState("");
  const [date, setDate] = useState("");
  const [slots, setSlots] = useState<string[]>([]);
  const [slot, setSlot] = useState("");
  const [accepted, setAccepted] = useState("");
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [done, setDone] = useState<{ id: number; name: string; activity: string; gym?: string }>();
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  const sending = useRef(false);
  const [requestKey] = useState(() => crypto.randomUUID?.());
  const service = services.find((item) => String(item.id) === serviceId);
  useEffect(() => {
    if (!coach) return;
    const controller = new AbortController();
    setLoading(true);
    fetch(`/api/v1/sport/coaches/${coach}/services`, { signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error("Не удалось загрузить услуги тренера.");
        const items: IndividualService[] = await response.json();
        if (!controller.signal.aborted) setServices(plan ? items.filter((item) => item.dated_window || plan.service_ids?.includes(item.id)) : items);
      })
      .catch((reason: Error) => { if (!controller.signal.aborted) setError(reason.message); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [coach, plan]);
  useEffect(() => {
    if (!coach || !service || !date) return;
    const controller = new AbortController();
    setSlotLoading(true);
    const params = new URLSearchParams({ date, service_id: String(service.id), duration_minutes: String(service.duration_minutes) });
    fetch(`/api/v1/sport/coaches/${coach}/available-slots?${params}`, { signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error("Не удалось загрузить свободное время.");
        const data = await response.json();
        if (!controller.signal.aborted) setSlots(data.slots);
      })
      .catch((reason: Error) => { if (!controller.signal.aborted) setError(reason.message); })
      .finally(() => { if (!controller.signal.aborted) setSlotLoading(false); });
    return () => controller.abort();
  }, [coach, service, date, reload]);

  return <Modal centered label="Индивидуальная запись" onClose={onClose}>
    <h2 className="m-title">{done ? "Заявка принята" : "Индивидуальная тренировка"}</h2>
    {done ? <BookingSuccess {...done} date={date} time={slot} /> :
      <form className="form sport-booking-form" onSubmit={async (event) => {
        event.preventDefault();
        if (!slot || !service || sending.current) return;
        const fields = new FormData(event.currentTarget);
        sending.current = true;
        setSaving(true);
        setError("");
        try {
          const response = await fetch(`/api/v1/sport/organizations/${encodeURIComponent(GYM_SLUG)}/book-coach`, {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              request_key: requestKey, participant_id: person?.id, coach_id: Number(coach), service_id: service.id, plan_code: plan?.id,
              start_time: `${date}T${slot}:00`, name: fields.get("name"), phone: fields.get("phone"),
              pd_consent: true, statement_consent: !!agreement && accepted === agreement.version,
              statement_version: agreement?.version,
              consent_version: document.querySelector<HTMLMetaElement>('meta[name="consent-version"]')?.content ?? "",
            }),
          });
          if (!response.ok) {
            const result = await response.json().catch(() => null);
            if (response.status === 409) { setSlot(""); setSlots([]); setReload((value) => value + 1); }
            throw new Error(typeof result?.detail === "string" ? result.detail : "Не удалось отправить заявку.");
          }
          const result = await response.json() as { booking_id?: number; service?: string; gym?: string };
          if (typeof result.booking_id !== "number") throw new Error("Сервер не подтвердил сохранение заявки");
          setDone({ id: result.booking_id, name: person?.name || String(fields.get("name")).trim(),
            activity: result.service || service.name, gym: result.gym });
        } catch (reason) {
          setError(reason instanceof Error ? reason.message : "Не удалось отправить заявку.");
        } finally {
          sending.current = false;
          setSaving(false);
        }
      }}>
        {plan && <p className="m-text full">{plan.name} · {rub(plan.price)}</p>}
        <label>Тренер<select required value={coach} onChange={(event) => {
          setCoach(event.target.value); setServices([]); setServiceId(""); setSlots([]); setSlot(""); setError("");
        }}><option value="">Выберите тренера</option>{coaches.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
        <label>Услуга<select required value={serviceId} disabled={!services.length} onChange={(event) => {
          setServiceId(event.target.value); setSlots([]); setSlot(""); setError("");
        }}><option value="">Выберите услугу</option>{services.map((item) => <option key={item.id} value={item.id}>{item.name} · {plan || item.price ? rub(plan?.price ?? item.price) : "стоимость уточняется"}</option>)}</select></label>
        {coach && !loading && !services.length && !error && <p className="full">Для этого тренера нет подходящих услуг.</p>}
        <label>Дата<input type="date" required value={date} min={today()} disabled={!service} onChange={(event) => {
          setDate(event.target.value); setSlots([]); setSlot(""); setError("");
        }} /></label>
        <label>Время<select required disabled={!slots.length} value={slot} onChange={(event) => setSlot(event.target.value)}>
          <option value="">Выберите время</option>{slots.map((time) => <option key={time}>{time}</option>)}
        </select></label>
        {!!service && date && !slots.length && !slotLoading && !loading && !error && <p className="full">У тренера пока нет свободного времени для записи. Выберите другую дату или тренера.</p>}
        {!!account?.participants.length && <label className="full">За кого запись<select value={personId} onChange={(event) => {
          setPersonId(event.target.value); setAccepted("");
        }}><option value="">Записать себя</option>{account.participants.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>}
        <label>Телефон<PhoneInput key={`phone:${personId}`} required name="phone" defaultValue={person ? account?.profile?.phone : undefined} readOnly={!!person && !!account?.profile?.phone} /></label>
        <label>Телефон<PhoneInput key={`phone:${personId}`} required name="phone" defaultValue={person ? account?.profile?.phone : undefined} readOnly={!!person && !!account?.profile?.phone} /></label>
        {agreement && <div className="full">
          <details><summary>{agreement.title}</summary><p style={{ whiteSpace: "pre-wrap" }}>{agreement.text}</p></details>
          <label><input type="checkbox" required checked={accepted === agreement.version} onChange={(event) => setAccepted(event.target.checked ? agreement.version : "")} /> Принимаю согласие на посещение тренировок</label>
        </div>}
        <label className="booking-consent full"><input type="checkbox" required /><span>Даю <a href="/sport/legal/consent" target="_blank" rel="noreferrer">согласие на обработку персональных данных</a>.</span></label>
        {error && <p role="alert" className="booking-error">{error}</p>}
        <button className="btn btn-red wide" disabled={saving || !slot || (IS_SPARTA && !agreement)}>{saving ? "Отправляем…" : "Отправить заявку"}</button>
      </form>}
  </Modal>;
}

function BookingNameFields({ prefix, title, initial }: { prefix: string; title: string; initial: string }) {
  const [lastName, firstName, ...patronymic] = initial.trim().split(/\s+/);
  const [withoutPatronymic, setWithoutPatronymic] = useState(false);
  return <fieldset className="sport-booking-name">
    <legend>{title}</legend>
    <label>Фамилия<input name={`${prefix}_last`} defaultValue={firstName ? lastName : ""} required maxLength={60} /></label>
    <label>Имя<input name={`${prefix}_first`} defaultValue={firstName ?? lastName} required maxLength={60} /></label>
    <label>Отчество<input name={`${prefix}_middle`} defaultValue={patronymic.join(" ")} required={!withoutPatronymic} disabled={withoutPatronymic} maxLength={60} /></label>
    <label><input type="checkbox" checked={withoutPatronymic} onChange={(event) => setWithoutPatronymic(event.target.checked)} /> Нет отчества</label>
  </fieldset>;
}

function BookingModal({
  initial,
  allowTimeRequests = true,
  agreements,
  trainings,
  gyms,
  exceptions,
  onClose,
  onSubmit,
  centered = false,
  inline = false,
  staff = false,
  onSelectionChange,
  workspaceScreen = false,
  onComplete,
}: {
  initial: Partial<Booking>;
  allowTimeRequests?: boolean;
  agreements: TrainingAgreements | null;
  trainings: Training[];
  gyms: Gym[];
  exceptions: Record<string, boolean>;
  onClose: () => void;
  onSubmit: (b: Omit<Booking, "id" | "status"> & { pdConsent: boolean; statementConsent: boolean; statementVersion?: string; requestKey?: string }) => Promise<number>;
  centered?: boolean;
  inline?: boolean;
  staff?: boolean;
  onSelectionChange?: (selection: BookingSelection) => void;
  workspaceScreen?: boolean;
  onComplete?: (id: number) => void;
}) {
  const now = new Date(`${today()}T12:00:00`);
  const lastDate = new Date(now);
  lastDate.setDate(now.getDate() + 14);
  const minDate = localDate(now);
  const maxDate = localDate(lastDate);
  const initialSlot = availableTrainingSlots(trainings, exceptions, initial.kind)
    .find((slot) => slot.id === initial.sessionId && slot.date === initial.date);
  const [f, setF] = useState({
    name: initial.name ?? "",
    phone: initial.phone ?? "",
    email: "",
    experience: "",
    kind: (initial.kind === "Пробное" ? "Пробное" : "Обычное") as "Пробное" | "Обычное",
    participant: initial.participant ?? "self",
    childName: initial.childName ?? "",
    childAge: initial.childAge ?? "",
    discipline: initialSlot?.discipline ?? initial.discipline ?? "Направление уточняется",
    gym: initialSlot?.gym ?? initial.gym ?? "",
    coach: initialSlot?.coach ?? "",
    sessionId: initialSlot?.id ?? "",
    date: initialSlot?.date ?? (initial.date && calendarDate(initial.date) ? initial.date : ""),
    time: initialSlot?.time ?? "По согласованию",
  });
  const [done, setDone] = useState<number>();
  const [saving, setSaving] = useState(false);
  const submitting = useRef(false);
  const [requestKey] = useState(() => crypto.randomUUID?.());
  const [findTime, setFindTime] = useState(false);
  const [invalidDateInput, setInvalidDateInput] = useState(false);
  const dateErrorId = useId();
  const [error, setError] = useState("");
  const [pdConsent, setPdConsent] = useState(false);
  const [acceptedStatementVersion, setAcceptedStatementVersion] = useState("");
  const [agreementOpen, setAgreementOpen] = useState(false);
  const designBooking = IS_SPARTA && inline && !staff;
  const agreement = agreements?.[f.participant === "child" ? "minor" : "adult"];
  const statementConsent = !!agreement && acceptedStatementVersion === agreement.version;
  const dateError = invalidDateInput || (f.date && (f.date < minDate || f.date > maxDate)) ?
    `Укажите дату с ${fmtDate(minDate)} по ${fmtDate(maxDate)}.` : "";
  const options = availableTrainingSlots(trainings, exceptions, f.kind)
    .filter((slot) => slot.gym === f.gym)
    .sort((a, b) => `${a.date}T${a.time}`.localeCompare(`${b.date}T${b.time}`));
  const available = dateError ? [] : options.filter((slot) => slot.date === f.date);
  const nextSlot = options.find((slot) => slot.date > f.date) ?? options.at(-1);
  const { date, gym, sessionId, coach, time, discipline, kind } = f;
  useEffect(() => {
    onSelectionChange?.({ date: dateError ? "" : date, gym, sessionId, coach, time: sessionId ? time : "", discipline, kind });
  }, [date, gym, sessionId, coach, time, discipline, kind, dateError, onSelectionChange]);
  const chooseSlot = (slot: (typeof options)[number]) => setF((current) => ({
    ...current, sessionId: slot.id, date: slot.date, time: slot.time, coach: slot.coach, gym: slot.gym, discipline: slot.discipline,
  }));
  const emptyDate = designBooking && !!f.gym && !!f.date && !dateError && !findTime && !available.length;
  const resetSelection = (gym: string, date: string) => setF((current) => ({
    ...current, gym, date, sessionId: "", coach: "", time: "По согласованию",
    discipline: initial.discipline ?? "Направление уточняется",
  }));
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setF({ ...f, [k]: e.target.value });
  const bookingTitle = f.kind === "Пробное" ? "Запись на пробную тренировку" : "Запись на тренировку";
  if (done)
    return (
      <Modal centered={centered} inline={inline} workspaceScreen={workspaceScreen} screenBackLabel="← К списку" className={IS_SPARTA ? "sparta-booking-modal" : ""} label="Заявка принята" onClose={onClose}>
        <div className="booking-success-icon" aria-hidden="true">✓</div>
        {inline || workspaceScreen ? <h1 className="m-title">Заявка принята</h1> : <h2 className="m-title">Заявка принята</h2>}
        <BookingSuccess id={done} name={f.participant === "child" ? f.childName.trim() : f.name.trim()}
          activity={[f.kind === "Пробное" ? "Пробная тренировка" : "Групповая тренировка", f.discipline !== "Направление уточняется" && f.discipline].filter(Boolean).join(" · ")}
          gym={f.gym} date={f.sessionId ? f.date : undefined} time={f.sessionId ? f.time : undefined} staffClose={staff ? onClose : undefined} />
      </Modal>
    );
  return (
    <Modal centered={centered} inline={inline} workspaceScreen={workspaceScreen} screenBackLabel="← К списку" className={IS_SPARTA ? "sparta-booking-modal" : ""} label={agreementOpen && agreement ? agreement.title : "Запись на тренировку"} onClose={onClose}>
      {emptyDate && !agreementOpen && <FlowState eyebrow="Запись на тренировку" title="Нет свободных занятий" icon="calendar" heading="Выберите другой день">
        <p>На эту дату в выбранном зале нет свободных тренировок. Попробуйте поменять дату или зал.</p>
        <button type="button" className="btn btn-red" onClick={() => resetSelection(f.gym, "")}>Вернуться к выбору даты</button>
        {allowTimeRequests && <button type="button" className="link" onClick={() => { setFindTime(true); resetSelection(f.gym, ""); }}>Подобрать время <Arrow /></button>}
      </FlowState>}
      {agreementOpen && agreement ? designBooking ? <FlowState eyebrow="Запись на тренировку" title="Согласие на посещение" icon="file" heading={agreement.title}>
        <p>Ознакомьтесь с актуальным текстом согласия клуба, прежде чем отправить заявку.</p>
        <div className="booking-agreement-text">
          {agreement.text.split(/\r?\n\s*\r?\n/).map((paragraph, index) => <p key={index}>{paragraph}</p>)}
        </div>
        <button type="button" className="btn btn-red" onClick={() => setAgreementOpen(false)}>Вернуться к заявке</button>
      </FlowState> : <>
        <h2 className="m-title">{agreement.title}</h2>
        <div className="booking-agreement-text">
          {agreement.text.split(/\r?\n\s*\r?\n/).map((paragraph, index) => <p key={index}>{paragraph}</p>)}
        </div>
        <button type="button" className="btn btn-black" onClick={() => setAgreementOpen(false)}>Вернуться к заявке</button>
      </> : null}
      <div hidden={(agreementOpen && !!agreement) || emptyDate} className={designBooking ? "sparta-booking-page" : undefined}>
      {designBooking && <><a className="sparta-checkout-back" href={`${APP_BASE_PATH}/schedule`}>← К расписанию</a>
        <p className="sparta-flow-kicker">{f.kind === "Пробное" ? "Бесплатное первое занятие" : "Разовое занятие"}</p>
      </>}
      {!IS_SPARTA && <p className="tag booking-eyebrow">Первый шаг на татами</p>}
      {inline || workspaceScreen ? <h1 className={designBooking ? "sparta-flow-title" : "m-title"}>{designBooking ? bookingTitle : f.kind === "Пробное" ? "Пробная тренировка" : "Запись на тренировку"}</h1>
        : <h2 className="m-title">{f.kind === "Пробное" ? "Пробная тренировка" : "Запись на тренировку"}</h2>}
      {initial.plan && <p className="m-text">{initial.plan.name} · {rub(initial.plan.price)}</p>}
      {!IS_SPARTA && <p className="booking-intro">Выберите занятие и оставьте контакт для подтверждения. Можно записать себя или ребёнка.</p>}
      <div className={designBooking ? "sparta-booking-layout" : undefined}>
      <form
        className="form sport-booking-form"
        onSubmit={async (e) => {
          e.preventDefault();
          const fields = new FormData(e.currentTarget);
          const fullName = (prefix: string) => ["last", "first", "middle"].map((part) =>
            String(fields.get(`${prefix}_${part}`) ?? "").trim()).filter(Boolean).join(" ");
          const name = IS_SPARTA && !staff ? fullName("contact") : f.name.trim();
          const childName = f.participant === "child" ? IS_SPARTA && !staff ? fullName("child") : f.childName.trim() : "";
          if (submitting.current || (!findTime && (dateError || !f.sessionId)) || !f.gym) return;
          if (f.participant === "child" && (!childName || !f.childAge.trim())) return;
          if (!name || ((IS_SPARTA || agreement) && !statementConsent)) return;
          submitting.current = true;
          setSaving(true);
          setError("");
          try {
            if (IS_SPARTA && !staff && [name, ...(f.participant === "child" ? [childName] : [])].some((value) => value.split(/\s+/).length < 2 || value.length > 100)) {
              setError("Проверьте фамилию, имя и отчество. ФИО должно быть не длиннее 100 символов.");
              return;
            }
            const id = await onSubmit({ ...f, requestKey, participantId: f.participant === initial.participant ? initial.participantId : undefined, plan: initial.plan, name, childName, phone: f.phone.trim(), email: f.email.trim(), pdConsent, statementConsent, statementVersion: agreement?.version });
            setF((previous) => ({ ...previous, name, childName }));
            if (workspaceScreen && onComplete) { onComplete(id); return; }
            setDone(id);
          } catch (submitError) {
            setError(submitError instanceof Error ? submitError.message : "Не удалось отправить заявку. Попробуйте ещё раз.");
          } finally {
            submitting.current = false;
            setSaving(false);
          }
        }}
      >
        {designBooking && <>
          <h2 className="sparta-booking-section"><FlowIcon name="calendar" />Когда и где</h2>
          <label>Зал<select aria-label="Зал" value={f.gym} onChange={(event) => resetSelection(event.target.value, "")}>
            <option value="">Выберите зал</option>
            {gyms.map(gym => <option value={gym.address} key={gym.id}>{gym.name || gym.address}</option>)}
          </select></label>
          {!findTime && <>
            <label>Дата<input type="date" min={minDate} max={maxDate} disabled={!f.gym} value={f.date}
              aria-invalid={!!dateError} aria-describedby={dateError ? dateErrorId : undefined}
              onChange={event => { setInvalidDateInput(event.target.validity.badInput); resetSelection(f.gym, event.target.value); }} /></label>
            {dateError && <p id={dateErrorId} className="booking-error full" role="alert">{dateError}</p>}
            <label className="full">Время и тренер<select aria-label="Время и тренер" value={f.sessionId} disabled={!available.length} onChange={event => {
              const slot = available.find(item => item.id === event.target.value);
              if (slot) chooseSlot(slot); else resetSelection(f.gym, f.date);
            }}>
              <option value="">{available.length ? "Выберите занятие" : "Сначала выберите зал и дату"}</option>
              {available.map(slot => <option value={slot.id} key={slot.id}>{slot.time}–{slot.end} · {slot.discipline} · {shortCoach(slot.coach)}</option>)}
            </select></label>
          </>}
          {allowTimeRequests && <button type="button" className="link full" aria-pressed={findTime} onClick={() => { setFindTime(!findTime); setInvalidDateInput(false); resetSelection(f.gym, ""); }}>
            {findTime ? "Выбрать занятие из расписания" : "Подобрать время"}
          </button>}
          <h2 className="sparta-booking-section"><FlowIcon name="person" />Кого записываем</h2>
        </>}
        {IS_SPARTA && !staff ? <label>Тип занятия
          <select value={f.kind} onChange={(event) => {
            const value = event.target.value;
            if (value.startsWith("plan:")) {
              const params = new URLSearchParams({ tariff: value.slice(5) });
              if (initial.participantId) params.set("participant", String(initial.participantId));
              location.assign(`${APP_BASE_PATH}/buy?${params}`);
              return;
            }
            setF((previous) => ({ ...previous, kind: value === "Обычное" ? "Обычное" : "Пробное", sessionId: "", time: "", coach: "" }));
          }}>
            <option value="Пробное">Пробное занятие · бесплатно</option>
            <option value="Обычное">Разовое посещение · 500 ₽</option>
            {!!purchasePlans.length && <optgroup label="Абонементы">{purchasePlans.map((plan) =>
              <option key={plan.id} value={`plan:${plan.id}`}>{plan.name} · {priceRub(plan.price)}</option>)}</optgroup>}
          </select>
        </label> : <label>
          Тип занятия
          <select value={f.kind} onChange={set("kind")} disabled={!!initial.kind || !!initial.plan}>
            <option>Пробное</option><option>Обычное</option>
          </select>
        </label>}
        <label>
          Участник
          <select value={f.participant} disabled={!!initial.participantId} onChange={(event) => { setAcceptedStatementVersion(""); set("participant")(event); }}>
            <option value="self">Я сам(а)</option><option value="child">Мой ребёнок</option>
          </select>
        </label>
        {IS_SPARTA && !staff ? <BookingNameFields prefix="contact" title={f.participant === "child" ? "ФИО родителя или представителя" : "Ваше ФИО"} initial={f.name} /> : <label>
          {f.participant === "child" ? "ФИО родителя" : "Ваше ФИО"}
          <input required autoComplete="name" placeholder="Фамилия, имя, отчество (при наличии)" value={f.name} onChange={set("name")} />
        </label>}
        {f.participant === "child" && <>
          {IS_SPARTA && !staff ? <BookingNameFields prefix="child" title="ФИО ребёнка" initial={f.childName} />
            : <label>ФИО ребёнка<input required placeholder="Фамилия, имя, отчество (при наличии)" value={f.childName} onChange={set("childName")} /></label>}
          <label>Возраст ребёнка<input required type="number" min="5" max="17" value={f.childAge} onChange={set("childAge")} /></label>
        </>}
        <label>
          Телефон
          <PhoneInput required value={f.phone} readOnly={!!initial.participantId} onValueChange={phone => setF(current => ({ ...current, phone }))} />
        </label>
        <details className="booking-extra"><summary>Добавить почту и опыт занятий <span aria-hidden="true">+</span></summary><div>
          <label>Почта · необязательно<input type="email" autoComplete="email" placeholder="name@example.ru" value={f.email} onChange={set("email")} /></label>
          <label>Опыт занятий · необязательно<select value={f.experience} onChange={set("experience")}><option value="">Не указывать</option><option>Нет, начинаю с нуля</option><option>Да, раньше занимался(лась)</option><option>Да, занимаюсь сейчас</option></select></label>
        </div></details>
        {!designBooking && <><fieldset className="booking-choice full"><legend>Зал</legend>
          <div className="booking-chips">{gyms.map((gym) => <button type="button" key={gym.id}
            className="booking-chip" aria-pressed={f.gym === gym.address}
            onClick={() => { if (gym.address !== f.gym) resetSelection(gym.address, f.date); }}>{gym.name || gym.address}<small>{gym.address}</small></button>)}</div>
        </fieldset>
        {allowTimeRequests && <button type="button" className="link full" aria-pressed={findTime} onClick={() => { setFindTime(!findTime); setInvalidDateInput(false); resetSelection(f.gym, ""); }}>
          {findTime ? "Выбрать занятие из расписания" : "Подобрать время"}
        </button>}
        {!findTime && <><label className="full">Дата тренировки
          <input type="date" min={minDate} max={maxDate} value={f.date}
            disabled={!f.gym} aria-invalid={!!dateError} aria-describedby={dateError ? dateErrorId : undefined}
            onChange={(e) => { setInvalidDateInput(e.target.validity.badInput); resetSelection(f.gym, e.target.value); }} />
        </label>
        {dateError && <p id={dateErrorId} className="booking-error full" role="alert">{dateError}</p>}
        <fieldset className="booking-choice full"><legend>Время и тренер</legend>
          {dateError ? null : !f.gym || !f.date ? <p className="booking-choice-note">Сначала выберите зал и дату</p>
            : available.length === 0 ? <div>
              <p className="booking-choice-note" role="status">В этом зале на выбранную дату нет доступных занятий.</p>
              {nextSlot ? <button className="booking-chip" type="button" onClick={() => chooseSlot(nextSlot)}>
                Ближайшее занятие · {fmtDate(nextSlot.date)} · {nextSlot.time}
              </button> : <p className="booking-choice-note">Выберите другой день или зал.</p>}
            </div>
              : <div className="booking-chips">{available.map((slot) => <button type="button" key={slot.id}
                className="booking-chip booking-chip-session" aria-pressed={f.sessionId === slot.id}
                onClick={() => chooseSlot(slot)}>
                <strong>{slot.time}–{slot.end}</strong><span>{shortCoach(slot.coach)}</span><small>{slot.discipline}</small>
              </button>)}</div>}
        </fieldset>
        </>}
        </>}
        {!designBooking && f.sessionId && <div className="booking-selected"><b>{fmtDate(f.date)} · {f.time}</b><span>{shortCoach(f.coach)}</span><span>{f.gym}</span><span>{f.discipline}</span></div>}
        {agreement && <div className="booking-legal-agreement full" key={agreement.version}>
          <label className="booking-consent">
            <input type="checkbox" required checked={statementConsent} onChange={(event) => setAcceptedStatementVersion(event.target.checked ? agreement.version : "")} />
            <span>Подтверждаю, что прочитал(а) текст и даю согласие на посещение тренировок.</span>
          </label>
          <button type="button" className="booking-agreement-open" onClick={() => setAgreementOpen(true)}>
            Ознакомиться: {agreement.title}
          </button>
        </div>}
        <label className="booking-consent">
          <input type="checkbox" required checked={pdConsent} onChange={(event) => setPdConsent(event.target.checked)} />
          <span>Я даю согласие на обработку персональных данных на условиях <a href="/sport/legal/consent" target="_blank" rel="noopener noreferrer">Согласия</a>.</span>
        </label>
        {error && <p className="booking-error" role="alert">{error}</p>}
        {IS_SPARTA && !agreement && <p className="booking-error" role="status">Текст согласия недоступен. Обновите страницу, чтобы продолжить запись.</p>}
        <button className="btn btn-red wide" disabled={(!findTime && (!!dateError || !f.sessionId)) || !f.gym || saving || (IS_SPARTA && !agreement)}>
          {saving ? "Отправляем…" : "Отправить заявку"} <Arrow />
        </button>
        <p className="m-note">{IS_SPARTA ? "Заявка сохранится в базе клуба. Запись подтвердит администратор." : "Заявка сохранится в базе Руми. Запись подтвердит администратор клуба."}</p>
      </form>
      {designBooking && <aside className="sparta-flow-panel sparta-booking-summary">
        <p className="sparta-flow-kicker">{f.kind === "Пробное" ? "Первое занятие" : "Разовое посещение"}</p>
        <h2>{f.kind === "Пробное" ? "Пробная тренировка" : "Разовая тренировка"}</h2>
        <p>{f.kind === "Пробное" ? "Познакомьтесь с тренером и группой." : "Запишитесь на одно занятие в клубе."}</p>
        <dl className="sparta-flow-details"><dt>Стоимость</dt><dd>{priceRub(f.kind === "Пробное" ? 0 : 500)}</dd></dl>
      </aside>}
      </div>
      </div>
    </Modal>
  );
}

/* ---------------- admin ---------------- */

const STATUS: Record<BookingStatus, string> = {
  new: "Связаться",
  confirmed: "Подтвердил приход",
  came: "Пришёл",
  no_show: "Не пришёл",
  cancelled: "Отменена",
};

function ManualMembershipTerms({ slug, plan, person, month }: { slug: string; plan: Plan; person: number; month: string }) {
  const assigned = plan.checkout_settings?.assignment ?? (IS_SPARTA && plan.id !== "unlimited");
  const variants = plan.checkout_settings?.variants ?? (IS_SPARTA && plan.id === "base" ? [3, 6, 8, 12] : []);
  const [choices, setChoices] = useState<Assignment[]>([]);
  const [choicesPlan, setChoicesPlan] = useState("");
  const [choicesLoading, setChoicesLoading] = useState(false);
  const [selection, setSelection] = useState({ coach: 0, venue: 0 });
  const [count, setCount] = useState(variants.at(-1) || 0);
  const [code, setCode] = useState("");
  const [preview, setPreview] = useState<{ key: string; quote: MembershipQuote }>();
  const [error, setError] = useState("");
  const coach = selection.coach;
  const venues = choices.filter(row => row.coachId === coach);
  const venue = venues.length === 1 ? venues[0].venueId : selection.venue;
  const availableCoaches = [...new Map(choices.map(row => [row.coachId, row])).values()];
  const choicesReady = !assigned || choicesPlan === plan.id;
  const params = new URLSearchParams({ participant_id: String(person), month: month + "-01", promo_code: code });
  if (assigned) { params.set("coach_id", String(coach)); params.set("venue_id", String(venue)); }
  if (count) params.set("lessons", String(count));
  const key = params.toString();
  useEffect(() => {
    if (!assigned) { setChoices([]); setChoicesPlan(plan.id); setChoicesLoading(false); return; }
    const controller = new AbortController();
    setChoicesLoading(true);
    setChoicesPlan("");
    sportRequest<Assignment[]>(slug, `/membership-assignments?plan_code=${encodeURIComponent(plan.id)}`, { signal: controller.signal })
      .then(rows => {
        if (controller.signal.aborted) return;
        setChoices(rows);
        setSelection(current => {
          const coachIds = [...new Set(rows.map(row => row.coachId))];
          const nextCoach = coachIds.includes(current.coach) ? current.coach : coachIds.length === 1 ? coachIds[0] : 0;
          const coachVenues = rows.filter(row => row.coachId === nextCoach);
          const nextVenue = coachVenues.some(row => row.venueId === current.venue) ? current.venue
            : coachVenues.length === 1 ? coachVenues[0].venueId : 0;
          return { coach: nextCoach, venue: nextVenue };
        });
        setCount(current => variants.includes(current) ? current : variants.at(-1) || 0);
        setChoicesPlan(plan.id);
        setError("");
      }).catch(e => { if (!controller.signal.aborted) setError(e.message); })
      .finally(() => { if (!controller.signal.aborted) setChoicesLoading(false); });
    return () => controller.abort();
  }, [plan.id, slug, assigned]);
  useEffect(() => {
    if (!month || assigned && (!choicesReady || choicesLoading || !venue)) return;
    const controller = new AbortController();
    setError("");
    sportRequest<MembershipQuote>(slug, `/manage/membership-quote/${encodeURIComponent(plan.id)}?${key}`, { signal: controller.signal })
      .then(quote => { if (!controller.signal.aborted) setPreview({ key, quote }); })
      .catch(e => { if (!controller.signal.aborted) setError(e.message); });
    return () => controller.abort();
  }, [slug, plan.id, key, choicesReady, choicesLoading, assigned, venue]);
  const quote = preview?.key === key ? preview.quote : undefined;
  return <><div className="admin-editor-grid admin-editor-wide">
    {assigned && <>
      <PaymentFormSelect label="Тренер" name="coach_id" value={String(coach || "")} required disabled={!choicesReady || choicesLoading}
        options={[{ value: "", label: choicesLoading ? "Загружаем варианты" : "Выберите тренера" }, ...availableCoaches.map(row => ({ value: String(row.coachId), label: row.coach }))]}
        onChange={value => setSelection(current => ({ coach: Number(value) || 0, venue: 0 }))}/>
      <PaymentFormSelect label="Зал" name="venue_id" value={String(venue || "")} required disabled={!choicesReady || choicesLoading || !coach}
        options={[{ value: "", label: !coach ? "Сначала выберите тренера" : choicesLoading ? "Загружаем варианты" : "Выберите зал" }, ...venues.map(row => ({ value: String(row.venueId), label: row.gym }))]}
        onChange={value => setSelection(current => ({ ...current, venue: Number(value) || 0 }))}/>
    </>}
    {!!variants.length && <PaymentFormSelect label="Занятий" name="lessons" value={String(count)} required
      options={variants.map(n => ({ value: String(n), label: String(n) }))} onChange={value => setCount(Number(value))}/>}
    <label>Промокод<input name="promo_code" maxLength={64} value={code} onChange={e => setCode(e.target.value)}/></label>
    </div>{assigned && !choicesLoading && choicesReady && !choices.length && <p className="admin-editor-wide" role="status">Для этого тарифа не найдено активных сочетаний тренера и зала. Проверьте расписание клуба и ограничения тарифа.</p>}
    {assigned && choices.length > 0 && !coach && <p className="admin-editor-wide" role="status">Выберите тренера, чтобы показать доступные залы.</p>}
    {quote && <><input type="hidden" name="expected_amount" value={quote.amount}/><p>К оплате: <b>{priceRub(Number(quote.amount))}</b>{quote.parts[0]?.promotion && " · " + quote.parts[0].promotion.name}</p></>}
    {error && <p role="alert">{error}</p>}</>;
}

function Admin({
  bookings,
  setBookings,
  bookingCounts,
  attention,
  trainings,
  setTrainings: setTrainingsState,
  exceptions,
  setExceptions: setExceptionsState,
  gyms,
  coaches,
  setCoaches,
  disciplines,
  plans,
  role,
  viewerName,
  viewerId,
  newTrialCount,
  permissions,
  canAssignPermissions,
  slug,
  team,
  setTeam,
  organization,
  clubLogo,
  onProfileSaved,
  siteCatalog,
  onSiteSaved,
  agreements,
  onAgreementsSaved,
  current,
  onExit,
}: {
  bookings: Booking[];
  setBookings: React.Dispatch<React.SetStateAction<Booking[]>>;
  bookingCounts: { new: number; needsTime: number };
  attention: { unmarked: number; unconverted: number; renewals: number };
  trainings: Training[];
  setTrainings: React.Dispatch<React.SetStateAction<Training[]>>;
  exceptions: Record<string, boolean>;
  setExceptions: React.Dispatch<React.SetStateAction<Record<string, boolean>>>;
  gyms: Gym[];
  coaches: Coach[];
  setCoaches: React.Dispatch<React.SetStateAction<Coach[]>>;
  disciplines: Discipline[];
  plans: Plan[];
  role: string;
  viewerName: string;
  viewerId?: number;
  newTrialCount: number;
  permissions: SportPermissions;
  canAssignPermissions: boolean;
  slug: string;
  team: StaffMember[];
  setTeam: React.Dispatch<React.SetStateAction<StaffMember[]>>;
  organization: ClubProfile;
  onProfileSaved: (profile: ClubProfile) => void;
  clubLogo: string;
  siteCatalog: SiteCatalog;
  agreements: TrainingAgreements | null;
  onAgreementsSaved: (value: { agreements: TrainingAgreements; documents: ClubDocument[] }) => void;
  onSiteSaved: (catalog: SiteCatalog) => void;
  current: string;
  onExit: () => void;
}) {
  const trainer = role === "trainer";
  const canManagePayments = permissions.view_finances === true;
  const canConfirmPayments = permissions.confirm_payments === true;
  const canIssueMemberships = permissions.issue_memberships === true;
  const [confirmingPayment, setConfirmingPayment] = useState<Payment>();
  const [confirmationMethod, setConfirmationMethod] = useState("");
  const [assigningPayment, setAssigningPayment] = useState<Payment>();
  const [savingPaymentAssignment, setSavingPaymentAssignment] = useState(false);
  const [paymentAssignmentError, setPaymentAssignmentError] = useState("");
  const [confirmationBusy, setConfirmationBusy] = useState(false);
  const [confirmationError, setConfirmationError] = useState("");
  const [confirmationPaidOn, setConfirmationPaidOn] = useState(current);
  const [paymentClient, setPaymentClient] = useState<SportClientSelection>();
  const canManageBookings = permissions.manage_bookings === true;
  const trackAttendance = organization.track_attendance !== false;
  const canManageTeam = canAssignPermissions || permissions.manage_coaches || permissions.manage_admins || permissions.manage_managers || permissions.manage_owners;
  const canManageSchedule = permissions.manage_schedule === true;
  const canSeePayroll = permissions.manage_payroll === true || trainer;
  const canManagePanelPreferences = permissions.edit_site === true || permissions.manage_panel_preferences === true;
  const panelMenuOnly = permissions.edit_site !== true && permissions.manage_panel_preferences === true;
  const access = {
    overview: !trainer,
    bookings: canManageBookings || trainer,
    schedule: canManageSchedule || trainer,
    individual: canManageSchedule || trainer,
    payments: canManagePayments,
    team: canManageTeam || canManageSchedule || canSeePayroll,
    clients: canManageBookings,
    settings: permissions.edit_site || canAssignPermissions,
    visits: ADMIN_WORKSPACE && trackAttendance && canManageBookings && slug === "sparta",
    promotions: slug === "sparta" && permissions.manage_promotions,
    panel: canManagePanelPreferences,
    reports: canManageBookings || canManagePayments,
    reviews: permissions.manage_reviews,
  };
  type WorkspaceTab = keyof typeof access;
  type AdminTab = WorkspaceTab | "documents";
  const fixedMenuTabs = ["overview", "bookings", "schedule", "settings", "panel"];
  const defaults: PanelOptions = { order: [], hidden: [], trials: "new", payments: "review", clients: "active" };
  const prefs = organization.panel_settings || defaults;
  const savedClientCohort = organization.panel_settings?.clients;
  const initialClientCohort = savedClientCohort === "active" || savedClientCohort === "trial" ? savedClientCohort : undefined;
  const legacyQuery = ["date", "training", "booking"];
  const defaultTab = trainer ? "schedule" : "overview";
  const readWorkspaceTab = (params: URLSearchParams): WorkspaceTab => {
    if (access.schedule && legacyQuery.some(key => params.has(key))) return "schedule";
    const requested = params.get("section") as WorkspaceTab | null;
    return requested && Object.hasOwn(access, requested) && access[requested]
      && (fixedMenuTabs.includes(requested) || !prefs.hidden.includes(requested)) ? requested : defaultTab;
  };
  const workspaceMonth = (value: string | null) => value && /^[1-9]\d{3}-(0[1-9]|1[0-2])$/.test(value) && value !== "9999-12" ? value : undefined;
  const workspacePayment = (params: URLSearchParams) => {
    const value = params.get("payment");
    return readWorkspaceTab(params) === "payments" && value && /^[1-9]\d{0,14}$/.test(value) ? value : undefined;
  };
  // Keep the popstate subscription stable while reading current permissions and menu preferences.
  const workspaceRouteReaders = useRef({ readWorkspaceTab, workspacePayment });
  workspaceRouteReaders.current = { readWorkspaceTab, workspacePayment };
  const panelSections = [
    { id: "general", label: "Общие" },
    { id: "overview", label: "Сводка" },
    ...(slug === "sparta" && role === "owner" ? [
      { id: "payments", label: "Оплаты" }, { id: "clients", label: "Клиенты" },
    ] : []),
    ...(permissions.edit_site ? [{ id: "visits", label: "Посещения" }] : []),
  ];
  const [selectedPanelSection, setPanelSection] = useState("general");
  const panelSection = panelSections.find(section => section.id === selectedPanelSection) ?? panelSections[0];
  const [panelDraft, setPanelDraft] = useState<PanelOptions>(prefs);
  const [menuDrag, setMenuDrag] = useState<{ key: string; target?: string; after?: boolean }>();
  const [menuDragAnnouncement, setMenuDragAnnouncement] = useState("");
  const pointerMenuDrag = useRef<{ pointerId: number; key: string; startX: number; startY: number; active: boolean; original: string[]; lastDrop?: string }>();
  const keyboardMenuDrag = useRef<{ key: string; original: string[] }>();
  const initialParams = new URLSearchParams(location.search);
  const [tab, setTab] = useState<AdminTab>(() => ADMIN_WORKSPACE
    ? readWorkspaceTab(initialParams) : trainer || initialParams.has("booking") ? "schedule" : "overview");
  const [clientsVisited, setClientsVisited] = useState(false);
  useEffect(() => { if (tab === "clients") setClientsVisited(true); }, [tab]);
  const [selectedPaymentId, setSelectedPaymentId] = useState(() => ADMIN_WORKSPACE ? workspacePayment(initialParams) : undefined);
  const [paymentLinkMonth, setPaymentLinkMonth] = useState(() => selectedPaymentId ? workspaceMonth(initialParams.get("month")) : undefined);
  const [directPayment, setDirectPayment] = useState<Payment>();
  const [detailError, setDetailError] = useState("");
  const [detailResolved, setDetailResolved] = useState(false);
  const [paymentEntryOpen, setPaymentEntryOpen] = useState(false);
  const detailTitle = useRef<HTMLHeadingElement>(null);
  const paymentTable = useRef<HTMLDivElement>(null);
  const paymentEntryTitle = useRef<HTMLHeadingElement>(null);
  const paymentListTitle = useRef<HTMLHeadingElement>(null);
  const returnToPaymentList = useRef<{ id: string; top: number; tableTop: number }>(undefined);
  const returnFromPaymentEntry = useRef<{ element: HTMLElement | null; top: number }>(undefined);
  const [settingsSection, setSettingsSection] = useState<"site" | "plans" | "payment" | "documents" | "partners">(permissions.edit_site ? "site" : "payment");
  const [panelSaving, setPanelSaving] = useState(false);
  const [panelMessage, setPanelMessage] = useState("");
  const [menuOpen, setMenuOpen] = useState(false);
  const tabLabels: Record<typeof tab, string> = {
    overview: "Сводка", bookings: "Записи", schedule: trainer ? "Моё расписание" : "Расписание",
    individual: "Индивидуальные", payments: "Оплаты", team: "Сотрудники", clients: "Клиенты", settings: "Настройки клуба", visits: "Посещения", panel: "Настройки панели", promotions: "Акции и промокоды",
    reports: "Аналитика", documents: "Документы", reviews: "Отзывы",
  };
  type BookingMemory = { page?: number; view?: "actions" | "all" | "archive"; status?: "all" | "archived" | BookingStatus; gym?: string; kind?: "all" | "trial" | "group" | "individual"; start?: string; end?: string; payment?: string; needsTime?: boolean; sort?: string; descending?: boolean };
  const bookingMemoryKey = ADMIN_WORKSPACE && slug === "sparta" && viewerId != null ? `sport:bookings:${slug}:${viewerId}` : undefined;
  const [savedBookingMemory] = useState<BookingMemory | undefined>(() => {
    try {
      const saved = bookingMemoryKey ? JSON.parse(sessionStorage.getItem(bookingMemoryKey) ?? "null") : null;
      return saved && typeof saved === "object" ? saved : undefined;
    } catch { return undefined; }
  });
  const [gym, setGym] = useState(savedBookingMemory?.gym && savedBookingMemory.gym.length < 201 ? savedBookingMemory.gym : "all");
  const [bookingKind, setBookingKind] = useState<"all" | "trial" | "group" | "individual">(savedBookingMemory?.kind ?? "all");
  const [status, setStatus] = useState<"all" | "archived" | BookingStatus>(savedBookingMemory?.status ?? "all");
  const [search, setSearch] = useState("");
  const [bookingStart, setBookingStart] = useState(savedBookingMemory?.start ?? "");
  const [bookingEnd, setBookingEnd] = useState(savedBookingMemory?.end ?? "");
  const [bookingCoach, setBookingCoach] = useState("");
  const [bookingPayment, setBookingPayment] = useState(savedBookingMemory?.payment ?? "all");
  const [reportKind, setReportKind] = useState<"payments" | "attendance" | "trials" | "memberships" | "trial-followups">();
  const overviewKey = viewerId == null ? undefined : `sport:overview:${slug}:${viewerId}`;
  const journalSessionKey = ADMIN_WORKSPACE && canManagePayments && overviewKey ? overviewKey + ":journal" : undefined;
  useEffect(() => {
    if (!journalSessionKey) return;
    try {
      const position = JSON.parse(sessionStorage.getItem(journalSessionKey + ":position") ?? "null");
      if (position && /^[1-9]\d{0,14}$/.test(position.id) && Number.isFinite(position.top) && Number.isFinite(position.tableTop)) {
        returnToPaymentList.current = position;
      }
    } catch { /* Хранилище браузера может быть недоступно. */ }
  }, [journalSessionKey]);
  const [savedJournal] = useState(() => {
    if (!journalSessionKey) return undefined;
    try {
      return JSON.parse(sessionStorage.getItem(journalSessionKey) ?? "null") as {
        filter?: string; month?: string; search?: string; method?: string; amount?: string;
        purchase?: string; gym?: string; sort?: string; descending?: boolean; page?: number;
      } | null;
    } catch { return undefined; }
  });
  const paymentFilters = ["all", "paid", "pending", "review", "outstanding", "received"] as const;
  type PaymentFilter = typeof paymentFilters[number];
  const savedChoice = <T extends string>(value: string | undefined, choices: readonly T[], fallback: T): T =>
    value && choices.includes(value as T) ? value as T : fallback;
  const savedText = (value: string | undefined, length: number) => typeof value === "string" ? value.slice(0, length) : "";
  const [payFilter, setPayFilter] = useState<PaymentFilter>(() => savedChoice(savedJournal?.filter, paymentFilters, slug === "sparta" ? prefs.payments : "all"));
  const [cardOrder, saveCardOrder] = useStoredList(overviewKey && overviewKey + ":order");
  const [bookHidden, saveBookHidden] = useStoredList(overviewKey && overviewKey + ":booking-columns");
  const [payHidden, savePayHidden] = useStoredList(overviewKey && overviewKey + ":payment-columns");
  const panelDraftKey = overviewKey && `${overviewKey}:attendance-draft`;
  const [attendanceDraft, setAttendanceDraft] = useState<boolean | undefined>(() => {
    try {
      const saved = panelDraftKey && sessionStorage.getItem(panelDraftKey);
      return saved === "true" ? true : saved === "false" ? false : undefined;
    } catch { return undefined; }
  });
  const [hiddenCards, setHiddenCards] = useState<string[]>(() => {
    try {
      const saved = overviewKey && JSON.parse(localStorage.getItem(overviewKey) ?? (slug === "sparta" ? '["unscheduled","attendance","unconverted"]' : "[]"));
      return Array.isArray(saved) ? saved.filter((value) => typeof value === "string") : [];
    } catch { return []; }
  });
  const toggleOverviewCard = (id: string) => {
    const next = hiddenCards.includes(id) ? hiddenCards.filter((item) => item !== id) : [...hiddenCards, id];
    setHiddenCards(next);
    try { if (overviewKey) localStorage.setItem(overviewKey, JSON.stringify(next)); } catch { /* Storage is optional. */ }
  };
  const [payMonth, setPayMonth] = useState(() => ADMIN_WORKSPACE && tab === "payments"
    ? workspaceMonth(initialParams.get("month")) ?? workspaceMonth(savedJournal?.month ?? null) ?? current.slice(0, 7)
    : workspaceMonth(savedJournal?.month ?? null) ?? current.slice(0, 7));
  const [payMethod, setPayMethod] = useState<string>(() => savedChoice(savedJournal?.method, ["all", "cash", "qr", "card", "link", "transfer"], "all"));
  const [paySearch, setPaySearch] = useState(() => savedText(savedJournal?.search, 100));
  const [payPurchase, setPayPurchase] = useState<string>(() => savedChoice(savedJournal?.purchase, ["all", "monthly", "single", "gift", "individual"], "all"));
  const [payGym, setPayGym] = useState(() => savedText(savedJournal?.gym, 200));
  const [paymentSettings, setPaymentSettings] = useState<ClubPaymentInstructions>();
  useEffect(() => {
    if (!canManagePayments) return;
    const controller = new AbortController();
    sportRequest<ClubPaymentInstructions>(slug, "/manage/payment-settings", { signal: controller.signal })
      .then(setPaymentSettings).catch(() => undefined);
    return () => controller.abort();
  }, [canManagePayments, slug, tab]);
  const allowedPaymentMethods = paymentSettings?.methods ?? (paymentSettings?.method === "qr" ? ["qr"] : paymentSettings?.method === "link" ? ["link"] : ["cash", "card"]);
  const paymentMethodLabels = PAYMENT_METHOD_LABELS;
  const purchaseLabels: Record<string, string> = { monthly: "Месячный абонемент", single: "Разовая покупка", gift: "Подарочный сертификат", individual: "Индивидуальная тренировка" };
  const shiftPaymentMonth = (offset: number) => {
    const [year, month] = (payMonth || current.slice(0, 7)).split("-").map(Number);
    const target = new Date(Date.UTC(year, month - 1 + offset, 1));
    putPaymentMonth(`${target.getUTCFullYear()}-${String(target.getUTCMonth() + 1).padStart(2, "0")}`);
    setPaymentPage(1);
  };
  const [manualPlanId, setManualPlanId] = useState(plans.find(plan => plan.id === "base")?.id || "");
  useEffect(() => {
    if (manualPlanId && plans.some(plan => plan.id === manualPlanId)) return;
    const fallback = plans.find(plan => plan.id === "base")?.id || plans[0]?.id || "";
    if (manualPlanId !== fallback) setManualPlanId(fallback);
  }, [manualPlanId, plans]);
  const manualPlan = plans.find(plan => plan.id === manualPlanId);
  const manualTerms = slug === "sparta" && manualPlan && planKind(manualPlan) === "group" && !/сертификат/i.test(manualPlan.name);
  const [newMember, setNewMember] = useState("");
  const [linkPayment, setLinkPayment] = useState<Payment>();
  const [paymentParticipant, setPaymentParticipant] = useState<Pick<Participant, "id" | "name"> & { phone: string }>();
  const [paymentCandidates, setPaymentCandidates] = useState<(Participant & { phone: string })[]>([]);
  const [paymentBusy, setPaymentBusy] = useState(false);
  const [paymentReceived, setPaymentReceived] = useState(false);
  const [paymentReceivedMethod, setPaymentReceivedMethod] = useState("");
  const [paymentGroupCode, setPaymentGroupCode] = useState("");
  const activePaymentGroups = trainings.filter(item => item.active);
  useEffect(() => {
    if (paymentGroupCode && !activePaymentGroups.some(item => item.id === paymentGroupCode)) setPaymentGroupCode("");
  }, [paymentGroupCode, trainings]);
  const paymentRequest = useRef<{ details: string; key: string } | undefined>(undefined);
  useEffect(() => {
    if (tab !== "payments" || paymentParticipant || newMember.trim().length < 2) {
      setPaymentCandidates([]);
      return;
    }
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      const params = new URLSearchParams({ query: newMember.trim() });
      sportRequest<{ participants: (Participant & { phone: string })[] }>(slug, `/manage/participants?${params}`, { signal: controller.signal })
        .then((result) => { if (!controller.signal.aborted) setPaymentCandidates(result.participants); })
        .catch(() => { if (!controller.signal.aborted) setPaymentCandidates([]); });
    }, 200);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [newMember, paymentParticipant, slug, tab]);
  const [adding, setAdding] = useState(false);
  const [actionError, setActionError] = useState("");
  const openTab = (next: AdminTab, month = payMonth) => {
    if (next === "overview" && !ADMIN_WORKSPACE) setPayMonth(current.slice(0, 7));
    closeBookingDetailInPlace();
    setAdding(false); setAssigning(undefined); setCancelling(undefined);
    if (ADMIN_WORKSPACE) {
      const params = new URLSearchParams({ section: next });
      if (next === "payments" && workspaceMonth(month)) params.set("month", month);
      const query = "?" + params;
      if (location.search !== query) history.pushState(null, "", location.pathname + query);
      setSelectedPaymentId(undefined);
      setPaymentEntryOpen(false);
    }
    setActionError(""); setTab(next); setMenuOpen(false);
  };
  useEffect(() => {
    if (!ADMIN_WORKSPACE) return;
    const syncWorkspaceRoute = () => {
      const params = new URLSearchParams(location.search);
      const section = workspaceRouteReaders.current.readWorkspaceTab(params);
      const paymentId = workspaceRouteReaders.current.workspacePayment(params);
      setTab(section);
      setMenuOpen(false);
      setActionError("");
      setSelectedPaymentId(paymentId);
      bookingDetailFromList.current = Boolean(history.state?.sportBookingFromList && params.has("bookingDetail"));
      const requestedBookingView = params.get("bookingView");
      const routeBookingView = requestedBookingView === "archive" && canManageBookings ? "archive"
        : requestedBookingView === "all" ? "all" : undefined;
      if (section === "bookings" && routeBookingView) setBookingView(routeBookingView);
      const bookingDetail = section === "bookings" && !(requestedBookingView === "archive" && !canManageBookings)
        ? params.get("bookingDetail") : null;
      setSelectedBookingId(slug === "sparta" && bookingDetail && /^[1-9]\d{0,14}$/.test(bookingDetail) ? bookingDetail : undefined);
      setAdding(false); setAssigning(undefined); setCancelling(undefined);
      if (slug === "sparta" && section === "bookings" && requestedBookingView === "archive" && !canManageBookings) {
        params.delete("bookingView"); params.delete("bookingDetail");
        history.replaceState(null, "", location.pathname + "?" + params);
      }
      setPaymentLinkMonth(paymentId ? workspaceMonth(params.get("month")) : undefined);
      if (section === "payments" && !paymentId) {
        const month = workspaceMonth(params.get("month"));
        if (month) setPayMonth(month);
      }
      setPaymentEntryOpen(false);
    };
    window.addEventListener("popstate", syncWorkspaceRoute);
    return () => window.removeEventListener("popstate", syncWorkspaceRoute);
  }, [ADMIN_WORKSPACE, canManageBookings, slug]);
  const putPaymentMonth = (month: string) => {
    if (ADMIN_WORKSPACE && !workspaceMonth(month)) return;
    setPayMonth(month);
    if (!ADMIN_WORKSPACE || tab !== "payments") return;
    const params = new URLSearchParams({ section: "payments", month });
    history.replaceState(null, "", location.pathname + "?" + params);
    setSelectedPaymentId(undefined);
  };

  const send = async <T,>(path: string, method: string, body: URLSearchParams | Record<string, unknown>) => {
    const form = body instanceof URLSearchParams;
    return sportRequest<T>(slug, path, {
      method,
      headers: form ? { "Content-Type": "application/x-www-form-urlencoded" } : { "Content-Type": "application/json" },
      body: form ? body : JSON.stringify(body),
    });
  };
  const saveTraining = async (item: Training) => {
    await send("/manage/schedule", "PUT", { trainings: [item], exceptions: {} });
    const venue = gyms.find((candidate) => candidate.address === item.gym);
    const saved = { ...item, coachId: item.coachId ?? coaches.find((coach) => coach.name === item.coach)?.id,
      venueId: venue ? Number(venue.id) : null };
    setTrainingsState((previous) => previous.some((row) => row.id === saved.id)
      ? previous.map((row) => row.id === saved.id ? saved : row) : [...previous, saved]);
  };
  const saveException = async (key: string, enabled: boolean) => {
    await send("/manage/schedule", "PUT", { trainings: [], exceptions: { [key]: enabled } });
    setExceptionsState((previous) => ({ ...previous, [key]: enabled }));
    if (!enabled) {
      setBookings((previous) => previous.map((booking) =>
        (booking.status === "new" || booking.status === "confirmed") && `${booking.date}:${booking.sessionId}` === key
          ? { ...booking, status: "cancelled", cancelledBy: "club" } : booking));
    }
  };

  const [bookingPage, setBookingPage] = useState(() => Number.isSafeInteger(savedBookingMemory?.page) && (savedBookingMemory?.page ?? 0) > 0 ? savedBookingMemory!.page! : 1);
  const [bookingView, setBookingView] = useState<"actions" | "all" | "archive">(() => {
    const params = new URLSearchParams(location.search);
    if (slug === "sparta" && params.get("section") === "bookings") {
      if (params.get("bookingView") === "archive" && canManageBookings) return "archive";
      if (params.get("bookingView") === "all" || params.has("bookingDetail")) return "all";
    }
    return slug === "sparta" && !canManageBookings && savedBookingMemory?.view === "archive"
      ? "all" : savedBookingMemory?.view ?? "actions";
  });
  const [selectedBookingId, setSelectedBookingId] = useState(() => {
    const params = new URLSearchParams(location.search);
    const value = slug === "sparta" && params.get("section") === "bookings"
      && !(params.get("bookingView") === "archive" && !canManageBookings) ? params.get("bookingDetail") : null;
    return value && /^\d{1,15}$/.test(value) ? value : undefined;
  });
  const [directBooking, setDirectBooking] = useState<Booking>();
  const [directBookingError, setDirectBookingError] = useState("");
  const bookingDetailReturn = useRef<{ element: HTMLElement; top: number } | undefined>(undefined);
  const bookingDetailFromList = useRef(false);
  const bookingDetailPanel = useRef<HTMLElement | null>(null);
  const bookingListTitle = useRef<HTMLHeadingElement | null>(null);
  const [bookingMobileScreen, setBookingMobileScreen] = useState(() => window.matchMedia("(max-width: 700px)").matches);
  const closeBookingDetailInPlace = () => {
    bookingDetailFromList.current = false;
    if (!ADMIN_WORKSPACE || slug !== "sparta") return;
    const params = new URLSearchParams(location.search);
    if (!params.has("bookingDetail")) return;
    params.delete("bookingDetail");
    history.replaceState(null, "", location.pathname + (params.size ? "?" + params : ""));
  };
  const closeBookingDetail = () => {
    if (ADMIN_WORKSPACE && slug === "sparta" && bookingDetailFromList.current
      && new URLSearchParams(location.search).get("section") === "bookings") {
      history.back();
      return;
    }
    closeBookingDetailInPlace();
    setSelectedBookingId(undefined);
  };
  const changeBookingView = (view: "actions" | "all" | "archive") => {
    closeBookingDetailInPlace();
    setSelectedBookingId(undefined); setAdding(false); setAssigning(undefined); setCancelling(undefined);
    setBookingView(view); setStatus("all"); setBookingPage(1);
    if (ADMIN_WORKSPACE && slug === "sparta") {
      const params = new URLSearchParams(location.search);
      params.set("section", "bookings");
      if (view === "archive") params.set("bookingView", "archive");
      else if (view === "all") params.set("bookingView", "all");
      else params.delete("bookingView");
      history.replaceState(null, "", location.pathname + "?" + params);
    }
  };
  const [bookingResults, setBookingResults] = useState<{ bookings: Booking[]; total: number }>();
  const [bookingListError, setBookingListError] = useState("");
  const [needsTime, setNeedsTime] = useState(savedBookingMemory?.needsTime === true);
  const [bookingRevision, setBookingRevision] = useState(0);
  useEffect(() => {
    if (!ADMIN_WORKSPACE || slug !== "sparta" || canManageBookings) return;
    const params = new URLSearchParams(location.search);
    if (params.get("section") !== "bookings" || params.get("bookingView") !== "archive") return;
    params.delete("bookingView"); params.delete("bookingDetail");
    history.replaceState(null, "", location.pathname + "?" + params);
    setBookingView("all"); setSelectedBookingId(undefined);
  }, [ADMIN_WORKSPACE, slug, canManageBookings]);
  const [bookSort, setBookSort] = useState(() => {
    const savedSort = savedBookingMemory?.sort ?? "";
    const legacySorts = ["default", "name", "phone", "gym", "coach", "date", "status"];
    const sort = ADMIN_WORKSPACE && slug === "sparta" && savedSort === "phone"
      ? "default"
      : legacySorts.includes(savedSort) ? savedSort : "default";
    return { sort, descending: savedBookingMemory?.descending === true };
  });
  const [paySort, setPaySort] = useState(() => ({
    sort: savedChoice<string>(savedJournal?.sort, ["default", "name", "month", "amount", "status", "method", "purchase", "gym"], "default"),
    descending: savedJournal?.descending === true,
  }));
  const [payAmount, setPayAmount] = useState(() => {
    const value = savedJournal?.amount;
    return value && /^\d{1,12}(\.\d{1,2})?$/.test(value) ? value : "";
  });
  const headingSort = (journal: boolean, key: string, label: string) => {
    const active = journal ? paySort : bookSort;
    return <button type="button" className="admin-sort" aria-label={`Сортировать: ${label}`} onClick={() => {
      const next = { sort: key, descending: active.sort === key && !active.descending };
      if (journal) { setPaySort(next); setPaymentPage(1); } else { setBookSort(next); setBookingPage(1); }
    }}>{label} {active.sort === key ? active.descending ? "↓" : "↑" : "↕"}</button>;
  };
  const bookingExport = new URLSearchParams({ query: search, gym: gym === "all" || gym === "unassigned" ? "" : gym,
    kind: bookingKind, status: slug === "sparta" && bookingView === "actions" ? "new" : status === "archived" ? "all" : status,
    archived: String(slug === "sparta" && bookingView === "archive" || status === "archived"),
    needs_time: String(slug === "sparta" && bookingView === "actions" ? false : needsTime), no_gym: String(gym === "unassigned"), coach_name: bookingCoach });
  bookingExport.set("sort", bookSort.sort); bookingExport.set("descending", String(bookSort.descending));
  if (canManagePayments) bookingExport.set("payment_status", bookingPayment);
  if (bookingStart) bookingExport.set("date_from", bookingStart);
  if (bookingEnd) bookingExport.set("date_to", bookingEnd);
  useEffect(() => {
    if (tab !== "bookings") return;
    const controller = new AbortController();
    const params = new URLSearchParams(bookingExport);
    params.set("page", String(bookingPage));
    setBookingResults(undefined);
    setBookingListError("");
    let loading = false;
    const refresh = () => {
      if (loading || document.visibilityState !== "visible") return;
      loading = true;
      sportRequest<{ bookings: Booking[]; total: number }>(slug, `/manage/bookings?${params}`, { signal: controller.signal })
        .then((result) => { if (!controller.signal.aborted) setBookingResults(result); })
        .catch((error) => { if (!controller.signal.aborted) setBookingListError(error.message); })
        .finally(() => { loading = false; });
    };
    const debounce = window.setTimeout(refresh, 180);
    const timer = window.setInterval(refresh, 20000);
    document.addEventListener("visibilitychange", refresh);
    return () => { clearTimeout(debounce); clearInterval(timer); document.removeEventListener("visibilitychange", refresh); controller.abort(); };
  }, [bookSort, bookingPage, bookingRevision, bookingStart, bookingEnd, bookingCoach, bookingKind, bookingPayment, bookingView, canManagePayments, gym, needsTime, search, slug, status, tab]);
  useEffect(() => {
    if (!selectedBookingId || bookingResults?.bookings.some((row) => row.id === selectedBookingId)) {
      setDirectBooking(undefined);
      setDirectBookingError("");
      return;
    }
    const controller = new AbortController();
    setDirectBooking(undefined);
    setDirectBookingError("");
    const loadDirectBooking = async () => {
      try {
        const pageSize = 100;
        const params = new URLSearchParams({ client_booking: selectedBookingId, archived: String(bookingView === "archive"), page: "1", per_page: String(pageSize) });
        let result = await sportRequest<{ bookings: Booking[]; total: number }>(slug, `/manage/bookings?${params}`, { signal: controller.signal });
        let booking = result.bookings.find((row) => row.id === selectedBookingId);
        const pages = Math.ceil(result.total / pageSize);
        for (let page = 2; !booking && page <= pages && !controller.signal.aborted; page += 1) {
          params.set("page", String(page));
          result = await sportRequest<{ bookings: Booking[]; total: number }>(slug, `/manage/bookings?${params}`, { signal: controller.signal });
          booking = result.bookings.find((row) => row.id === selectedBookingId);
        }
        if (controller.signal.aborted) return;
        if (booking) setDirectBooking(booking);
        else setDirectBookingError("Не удалось найти эту запись среди записей выбранного спортсмена.");
      } catch (error) {
        if (!controller.signal.aborted) setDirectBookingError(error instanceof Error ? error.message : "Не удалось загрузить запись.");
      }
    };
    void loadDirectBooking();
    return () => controller.abort();
  }, [selectedBookingId, bookingResults, bookingView, slug]);
  useEffect(() => {
    if (!bookingMemoryKey) return;
    try { sessionStorage.setItem(bookingMemoryKey, JSON.stringify({
      page: bookingPage, view: bookingView, status, gym, kind: bookingKind, start: bookingStart, end: bookingEnd,
      payment: bookingPayment, needsTime, sort: bookSort.sort, descending: bookSort.descending,
    } satisfies BookingMemory)); } catch { /* Память браузера может быть недоступна. */ }
  }, [bookingMemoryKey, bookingPage, bookingView, status, gym, bookingKind, bookingStart, bookingEnd, bookingPayment, needsTime, bookSort]);
  useEffect(() => {
    if (selectedBookingId) return;
    const saved = bookingDetailReturn.current;
    bookingDetailReturn.current = undefined;
    requestAnimationFrame(() => {
      if (saved?.element.isConnected) {
        saved.element.focus({ preventScroll: true });
        window.scrollTo({ top: saved.top });
      } else bookingListTitle.current?.focus({ preventScroll: true });
    });
  }, [selectedBookingId]);
  useEffect(() => {
    const media = window.matchMedia("(max-width: 700px)");
    const update = () => setBookingMobileScreen(media.matches);
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  const newCount = bookingCounts.new;
  const [paymentPage, setPaymentPage] = useState(() => {
    const page = savedJournal?.page;
    const urlMonth = workspaceMonth(initialParams.get("month"));
    return page && Number.isSafeInteger(page) && page > 0 && (!urlMonth || urlMonth === savedJournal?.month) ? page : 1;
  });
  useEffect(() => {
    if (!journalSessionKey || tab !== "payments") return;
    try {
      sessionStorage.setItem(journalSessionKey, JSON.stringify({
        filter: payFilter, month: payMonth, search: paySearch, method: payMethod, amount: payAmount,
        purchase: payPurchase, gym: payGym, sort: paySort.sort, descending: paySort.descending, page: paymentPage,
      }));
    } catch { /* Хранилище браузера может быть недоступно. */ }
  }, [journalSessionKey, tab, payFilter, payMonth, paySearch, payMethod, payAmount, payPurchase, payGym, paySort, paymentPage]);
  const [deletingPayment, setDeletingPayment] = useState<string>();
  const [paymentRevision, refreshPayments] = useState(0);
  const [adjustingPayment, setAdjustingPayment] = useState<Payment>();
  const [adjustmentDueDate, setAdjustmentDueDate] = useState("");
  useEffect(() => {
    if (adjustingPayment) setAdjustmentDueDate(adjustingPayment.overdue ? current : adjustingPayment.dueDate || "");
  }, [adjustingPayment, current]);
  const [adjustmentBusy, setAdjustmentBusy] = useState(false);
  const [adjustmentError, setAdjustmentError] = useState("");
  const [adjustmentConflict, setAdjustmentConflict] = useState(false);
  const [journal, setJournal] = useState<{ payments: Payment[]; total: number; summary: {
    received: number; paidForMonth: number; pending: number; reviewCount: number; monthCount: number;
  } }>();
  const [journalMonth, setJournalMonth] = useState("");
  const [journalError, setJournalError] = useState("");
  const journalQueryMonth = ADMIN_WORKSPACE && tab === "overview" ? current.slice(0, 7) : payMonth;
  useEffect(() => {
    if (!canManagePayments || !journalQueryMonth) return;
    const controller = new AbortController();
    setJournal(undefined);
    setJournalError("");
    const params = new URLSearchParams({ month: `${journalQueryMonth}-01`, status: payFilter, method: payMethod,
      search: paySearch.trim(), purchase: payPurchase, gym: payGym, sort: paySort.sort, descending: String(paySort.descending), ...(payAmount ? { amount: payAmount } : {}), page: String(paymentPage) });
    function load() {
      if (document.visibilityState !== "visible") return;
      sportRequest<NonNullable<typeof journal>>(slug, `/manage/payment-journal?${params}`, { signal: controller.signal })
        .then((data) => {
          if (controller.signal.aborted) return;
          const lastPage = Math.max(1, Math.ceil(data.total / 30));
          if (paymentPage > lastPage) { setPaymentPage(lastPage); return; }
          setJournal(data); setJournalMonth(journalQueryMonth); setJournalError("");
        })
        .catch((error) => { if (!controller.signal.aborted) setJournalError(error.message); });
    }
    load();
    const timer = window.setInterval(load, 20000);
    return () => { clearInterval(timer); controller.abort(); };
  }, [paySort, payAmount, canManagePayments, journalQueryMonth, payFilter, payMethod, paySearch, payPurchase, payGym, paymentPage, paymentRevision, slug]);
  const visiblePayment = journal?.payments.find(payment => String(payment.id) === selectedPaymentId);
  const paymentInInspector = visiblePayment ?? (String(directPayment?.id) === selectedPaymentId ? directPayment : undefined);
  const openedFromList = history.state?.sportPaymentFromList === true;
  useEffect(() => {
    setDirectPayment(undefined);
    setDetailError("");
    setDetailResolved(false);
    if (!ADMIN_WORKSPACE || tab !== "payments" || !canManagePayments || !selectedPaymentId || !journal || visiblePayment || openedFromList) return;
    const controller = new AbortController();
    const month = paymentLinkMonth ?? payMonth;
    if (!month) return;
    // The existing journal remains the only source of records and enforces the club scope.
    async function findPayment() {
      for (let page = 1; !controller.signal.aborted; page += 1) {
        const params = new URLSearchParams({ month: month + "-01", status: "all", page: String(page) });
        const result = await sportRequest<NonNullable<typeof journal>>(slug, `/manage/payment-journal?${params}`, { signal: controller.signal });
        if (controller.signal.aborted) return;
        const match = result.payments.find(payment => String(payment.id) === selectedPaymentId);
        if (match) { setDirectPayment(match); return; }
        if (page * 30 >= result.total || Number(result.payments.at(-1)?.id) < Number(selectedPaymentId)) return;
      }
    }
    void findPayment().catch(error => {
      if (!controller.signal.aborted) setDetailError(error instanceof Error ? error.message : "Не удалось открыть счёт");
    }).finally(() => { if (!controller.signal.aborted) setDetailResolved(true); });
    return () => controller.abort();
  }, [tab, slug, canManagePayments, selectedPaymentId, paymentLinkMonth, payMonth, Boolean(journal), Boolean(visiblePayment), openedFromList, paymentRevision]);

  const keepPaymentRowFocus = useRef(false);
  const openPayment = (payment: Payment, pointer: boolean) => {
    const id = String(payment.id);
    if (!/^[1-9]\d{0,14}$/.test(id)) return;
    if (id === selectedPaymentId) {
      if (!pointer) detailTitle.current?.focus({ preventScroll: true });
      return;
    }
    const narrow = matchMedia("(max-width: 1050px)").matches;
    keepPaymentRowFocus.current = pointer && !narrow;
    if (keepPaymentRowFocus.current) document.getElementById("sport-payment-" + id)?.focus({ preventScroll: true });
    if (!selectedPaymentId || !narrow) {
      returnToPaymentList.current = { id, top: window.scrollY, tableTop: paymentTable.current?.scrollTop ?? 0 };
      try {
        if (journalSessionKey) sessionStorage.setItem(journalSessionKey + ":position", JSON.stringify(returnToPaymentList.current));
      } catch { /* Хранилище браузера может быть недоступно. */ }
    }
    const month = workspaceMonth(payment.month ?? null) ?? payMonth;
    const params = new URLSearchParams({ section: "payments", month, payment: id });
    const wasOpenedFromList = !selectedPaymentId || openedFromList;
    const update = selectedPaymentId ? history.replaceState.bind(history) : history.pushState.bind(history);
    update({ sportPaymentFromList: wasOpenedFromList }, "", location.pathname + "?" + params);
    setPaymentLinkMonth(month);
    setSelectedPaymentId(id);
    setActionError("");
  };
  const closePayment = () => {
    setActionError("");
    if (openedFromList) { history.back(); return; }
    const params = new URLSearchParams({ section: "payments", month: payMonth });
    history.replaceState(null, "", location.pathname + "?" + params);
    setSelectedPaymentId(undefined);
  };
  const beginPaymentEntry = (trigger: HTMLElement | null, payment?: Payment) => {
    returnFromPaymentEntry.current = { element: trigger, top: window.scrollY };
    setActionError("");
    setLinkPayment(payment);
    setPaymentParticipant(undefined);
    setNewMember(payment?.name ?? "");
    setPaymentReceived(false);
    setPaymentReceivedMethod("");
    setPaymentEntryOpen(true);
  };
  const finishPaymentEntry = () => {
    setPaymentEntryOpen(false);
    setLinkPayment(undefined);
    setNewMember("");
    setPaymentParticipant(undefined);
    setPaymentReceived(false);
    setPaymentReceivedMethod("");
    setActionError("");
  };
  const lastPaymentView = useRef("");
  const paymentView = tab !== "payments" ? "" : paymentEntryOpen ? "entry" : selectedPaymentId ? "detail:" + selectedPaymentId : "list";
  useEffect(() => {
    if (!ADMIN_WORKSPACE || lastPaymentView.current === paymentView) return;
    const previous = lastPaymentView.current;
    lastPaymentView.current = paymentView;
    if (paymentEntryOpen) {
      paymentEntryTitle.current?.focus();
    } else if (selectedPaymentId && tab === "payments") {
      const restore = previous === "entry" ? returnFromPaymentEntry.current : undefined;
      if (restore?.element?.isConnected) {
        restore.element.focus({ preventScroll: true });
        window.scrollTo(0, restore.top);
      } else {
        if (matchMedia("(max-width: 1050px)").matches) window.scrollTo(0, 0);
        if (!keepPaymentRowFocus.current) detailTitle.current?.focus({ preventScroll: true });
        keepPaymentRowFocus.current = false;
      }
    } else if (paymentView === "list") {
      const entry = previous === "entry" ? returnFromPaymentEntry.current : undefined;
      const list = returnToPaymentList.current;
      if (previous === "entry" || previous.startsWith("detail:")) {
        const row = list && document.getElementById("sport-payment-" + list.id);
        (entry?.element?.isConnected ? entry.element : row || paymentListTitle.current)?.focus({ preventScroll: true });
        if (paymentTable.current && list) paymentTable.current.scrollTop = list.tableTop;
        window.scrollTo(0, entry?.top ?? list?.top ?? 0);
      }
    }
  }, [paymentView, selectedPaymentId, paymentEntryOpen, tab]);

  const paidSum = journal?.summary.received ?? 0;
  const pendingSum = journal?.summary.pending ?? 0;
  const [assigning, setAssigning] = useState<Booking>();
  const [cancelling, setCancelling] = useState<Booking>();
  const [cancellationReasonDraft, setCancellationReasonDraft] = useState("");
  const [cancellationBusy, setCancellationBusy] = useState(false);
  const [assignmentSlot, setAssignmentSlot] = useState("");
  const [assignmentBusy, setAssignmentBusy] = useState(false);
  const [assignmentError, setAssignmentError] = useState("");
  useEffect(() => {
    if (!selectedBookingId || slug !== "sparta" || !bookingMobileScreen || assigning || adding || cancelling) return;
    const panel = bookingDetailPanel.current;
    if (!panel) return;
    const focusable = () => Array.from(panel.querySelectorAll<HTMLElement>('button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex="0"]')).filter((item) => item.getClientRects().length > 0);
    requestAnimationFrame(() => (focusable()[0] ?? panel).focus({ preventScroll: true }));
    const trap = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        closeBookingDetail();
        return;
      }
      if (event.key !== "Tab") return;
      const items = focusable();
      if (!items.length) { event.preventDefault(); panel.focus(); return; }
      if (event.shiftKey && (document.activeElement === items[0] || !panel.contains(document.activeElement))) { event.preventDefault(); items.at(-1)?.focus(); }
      else if (!event.shiftKey && (document.activeElement === items.at(-1) || !panel.contains(document.activeElement))) { event.preventDefault(); items[0].focus(); }
    };
    window.addEventListener("keydown", trap);
    return () => window.removeEventListener("keydown", trap);
  }, [selectedBookingId, slug, bookingMobileScreen, assigning, adding, cancelling]);
  const todayBookings = bookings.filter((booking) => booking.date === current && booking.status !== "cancelled");
  const [overviewClosures, setOverviewClosures] = useState<Closure[]>();
  const [overviewClosuresError, setOverviewClosuresError] = useState(false);
  useEffect(() => {
    if (tab !== "overview" || !canManageSchedule || !canManageBookings) return;
    const controller = new AbortController();
    setOverviewClosures(undefined);
    setOverviewClosuresError(false);
    sportRequest<Closure[]>(slug, "/closures", { signal: controller.signal })
      .then((closures) => { if (!controller.signal.aborted) setOverviewClosures(closures); })
      .catch(() => { if (!controller.signal.aborted) setOverviewClosuresError(true); });
    return () => controller.abort();
  }, [tab, slug, current, canManageSchedule, canManageBookings]);
  const todayTrainings = tab === "overview" && overviewClosures
    ? trainings.filter((training) => training.active && training.days.includes(new Date(`${current}T12:00:00`).getDay())
      && exceptions[`${current}:${training.id}`] !== false && !isTrainingClosed(training, current, coaches, overviewClosures))
    : undefined;
  const resetBookingFilters = () => {
    setNeedsTime(false);
    setBookingPage(1);
    setGym("all");
    setSearch("");
    setBookingStart(""); setBookingEnd(""); setBookingCoach("");
    setBookingPayment("all");
    setBookingKind("all");
    setStatus("all");
  };
  const openNewBookings = (withoutTime = false, trialOnly = false) => {
    resetBookingFilters();
    if (slug === "sparta") setBookingView("all");
    setNeedsTime(withoutTime);
    setBookingKind(trialOnly ? "trial" : "all");
    setStatus("new");
    openTab("bookings");
  };
  const openTodayBookings = (venue = "all", visitsOnly = false) => {
    openNewBookings();
    setGym(venue);
    setStatus(visitsOnly ? "came" : "all");
    setBookingStart(current);
    setBookingEnd(current);
  };

  const setB = async (id: string, nextStatus: BookingStatus, reason = ""): Promise<boolean> => {
    try {
      const saved = await send<{ date: string; time: string }>(`/bookings/${encodeURIComponent(id)}/status`, "POST", new URLSearchParams({ status: nextStatus === "new" ? "pending" : nextStatus, reason }));
      setBookings((list) => list.map((booking) => booking.id === id
        ? { ...booking, status: nextStatus, date: saved.date || booking.date, time: saved.time || booking.time } : booking));
      setBookingRevision((value) => value + 1);
      setActionError("");
      return true;
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "Не удалось обновить заявку");
      return false;
    }
  };
  const openBookingAssignment = (booking: Booking) => {
    setAssignmentSlot(""); setAssignmentError("");
    if (slug === "sparta") {
      setSelectedBookingId(booking.id);
      if (ADMIN_WORKSPACE) {
        const params = new URLSearchParams(location.search);
        params.set("section", "bookings"); params.set("bookingDetail", booking.id);
        if (bookingView === "archive") params.set("bookingView", "archive");
        else params.delete("bookingView");
        if (new URLSearchParams(location.search).has("bookingDetail")) {
          bookingDetailFromList.current = Boolean(history.state?.sportBookingFromList);
          history.replaceState(history.state, "", location.pathname + "?" + params);
        } else {
          bookingDetailFromList.current = true;
          history.pushState({ sportBookingFromList: true }, "", location.pathname + "?" + params);
        }
      }
    }
    setAssigning(booking);
  };
  const markPaid = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!confirmingPayment || confirmationBusy) return;
    const fields = new FormData(event.currentTarget);
    setConfirmationBusy(true);
    setConfirmationError("");
    try {
      await send<{ payment: Payment }>(`/payments/${encodeURIComponent(confirmingPayment.id)}/status`, "POST", new URLSearchParams({
        status: "paid", method: String(fields.get("method")), paid_on: String(fields.get("paid_on")),
        expected_amount: confirmingPayment.amount.toFixed(2),
      }));
      refreshPayments((value) => value + 1);
      setConfirmingPayment(undefined);
    } catch (error) {
      setConfirmationError(error instanceof Error ? error.message : "Не удалось отметить оплату");
    } finally { setConfirmationBusy(false); }
  };
  const undoPaid = async (id: string) => {
    if (!window.confirm("Вы точно хотите отменить отметку об оплате?")) return;
    try {
      await send<{ payment: Payment }>(`/payments/${encodeURIComponent(id)}/status`, "POST", new URLSearchParams({ status: "pending" }));
      refreshPayments((value) => value + 1);
      setActionError("");
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "Не удалось отменить отметку оплаты");
    }
  };
  const deletePayment = async (payment: Payment) => {
    if (deletingPayment || !window.confirm(`Удалить заявку на оплату «${payment.plan}» на имя «${payment.name}»? Счёт и связанный неоплаченный абонемент будут удалены.`)) return;
    setDeletingPayment(payment.id);
    setActionError("");
    try {
      await sportRequest(slug, `/payments/${encodeURIComponent(payment.id)}`, { method: "DELETE" });
      if (paymentPage > 1 && journal?.payments.length === 1) {
        setPaymentPage((page) => page === paymentPage ? page - 1 : page);
      }
      refreshPayments((value) => value + 1);
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "Не удалось удалить заявку на оплату");
    } finally {
      setDeletingPayment(undefined);
    }
  };
  const addPayment = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (paymentBusy) return;
    const fields = new FormData(event.currentTarget);
    const params = new URLSearchParams({
      member_name: newMember, plan_code: String(fields.get("plan_code") ?? ""), month: payMonth,
    });
    if (paymentParticipant) params.set("participant_id", String(paymentParticipant.id));
    if (paymentParticipant && fields.get("group_code")) params.set("group_code", String(fields.get("group_code")));
    if (!linkPayment) {
      if (manualTerms && !fields.get("expected_amount")) { setActionError("Выберите спортсмена и дождитесь расчёта стоимости"); return; }
      for (const key of ["coach_id", "venue_id", "lessons", "promo_code", "expected_amount"]) {
        if (fields.get(key)) params.set(key, String(fields.get(key)));
      }
      if (paymentReceived && paymentParticipant && canConfirmPayments) {
        params.set("paid_on", String(fields.get("paid_on")));
        params.set("method", String(fields.get("method")));
      }
      const details = params.toString();
      if (paymentRequest.current?.details !== details) paymentRequest.current = { details, key: crypto.randomUUID() };
      params.set("request_key", paymentRequest.current.key);
    }
    setPaymentBusy(true);
    try {
      if (linkPayment && !paymentParticipant) return;
      linkPayment
        ? await send<{ payment: Payment }>(`/payments/${linkPayment.id}/participant`, "PUT", params)
        : await send<{ payment: Payment }>("/payments", "POST", params);
      refreshPayments((value) => value + 1);
      if (ADMIN_WORKSPACE) setPaymentEntryOpen(false);
      setLinkPayment(undefined);
      setNewMember("");
      setPaymentParticipant(undefined);
      setPaymentReceived(false);
      setPaymentReceivedMethod("");
      paymentRequest.current = undefined;
      setActionError("");
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "Не удалось добавить оплату");
    } finally {
      setPaymentBusy(false);
    }
  };
  const saveStaff = (member: StaffMember) => {
    setTeam((current) => current.some((item) => item.role === member.role && item.id === member.id)
      ? current.map((item) => item.role === member.role && item.id === member.id ? member : item)
      : [...current, member]);
    if (member.role === "trainer") {
      const coach = { id: member.id, name: member.name, role: member.title ?? "Тренер", tags: member.tags ?? "",
        exp: member.experience ?? "", about: member.about, photo: member.photo };
      setCoaches((current) => current.some((item) => item.id === member.id)
        ? current.map((item) => item.id === member.id ? coach : item) : [...current, coach]);
      setTrainingsState((current) => current.map((item) => item.coachId === member.id ? { ...item, coach: member.name } : item));
    }
  };
  const removeStaff = (member: StaffMember) => {
    setTeam((current) => current.filter((item) => item.role !== member.role || item.id !== member.id));
    if (member.role === "trainer") setCoaches((current) => current.filter((item) => item.id !== member.id));
  };

  const reorderCoaches = (ids: number[]) => {
    const positions = new Map(ids.map((id, index) => [id, index]));
    const position = (id: number) => positions.get(id) ?? ids.length;
    setCoaches((current) => [...current].sort((a, b) => position(a.id) - position(b.id)));
    setTeam((current) => [...current].sort((a, b) =>
      (a.role === "trainer" ? position(a.id) : ids.length) - (b.role === "trainer" ? position(b.id) : ids.length)));
  };

  const openOverviewPayments = (filter: "all" | "outstanding" | "received" | "review", month = current.slice(0, 7)) => {
    setPayMonth(month);
    setPayMethod("all");
    setPaySearch("");
    setPayPurchase("all"); setPayGym(""); setPayAmount("");
    setPaymentPage(1);
    setPayFilter(filter);
    openTab("payments", month);
  };
  const openClientInvoice = (client: SportClientSelection) => {
    if (!client.participantId) return;
    setPaymentParticipant({ id: client.participantId, name: client.name, phone: client.phone || "" });
    setNewMember(client.name);
    setLinkPayment(undefined); setPaymentReceived(false);
    setPaymentReceivedMethod("");
    openOverviewPayments("all");
    if (ADMIN_WORKSPACE) setPaymentEntryOpen(true);
  };
  const openIndividualPayment = async (booking: { id: string; date: string }) => {
    try {
      const { payment } = await send<{ payment: Payment }>(`/bookings/${encodeURIComponent(booking.id)}/payment`, "POST", new URLSearchParams());
      openOverviewPayments("all", payment.month || booking.date.slice(0, 7) || current.slice(0, 7));
      setPayPurchase("individual");
      refreshPayments((value) => value + 1);
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "Не удалось выставить счёт за занятие");
    }
  };
  const overviewCards = [
    ...(canManageBookings ? [
      { id: "trials", title: "Новые пробные", caption: "Нужно связаться", value: newTrialCount, open: () => openNewBookings(false, true) },
      { id: "unscheduled", title: slug === "sparta" ? "Пробные без назначенного времени" : "Заявки без времени", value: bookingCounts.needsTime, open: () => openNewBookings(true, slug === "sparta") },
      ...(trackAttendance ? [{ id: "attendance", title: "Занятия с неотмеченной посещаемостью", value: attention.unmarked, open: () => { setReportKind("attendance"); openTab("reports"); } }] : []),
    ] : []),
    ...(canManagePayments ? [
      slug === "sparta" ? { id: "review", title: "Оплаты на проверке", caption: "Требуют подтверждения", value: journal?.summary.reviewCount ?? "—", open: () => openOverviewPayments("review") } : { id: "outstanding", title: "Ждут оплаты за месяц", value: journal && journalMonth === current.slice(0, 7) ? rub(pendingSum) : "—", open: () => openOverviewPayments("outstanding") },
      { id: "received", title: "Поступило за месяц", caption: new Date(`${current}T12:00:00`).toLocaleDateString("ru-RU", { month: "long", year: "numeric" }), value: journal && journalMonth === current.slice(0, 7) ? rub(paidSum) : "—", open: () => openOverviewPayments("received") },
      { id: "renewals", title: "Абонементы заканчиваются", caption: "В ближайшие 7 дней", value: attention.renewals, open: () => { setReportKind("memberships"); openTab("reports"); } },
      ...(canManageBookings && trackAttendance ? [{ id: "unconverted", title: "Пробные без покупки за 30 дней", value: attention.unconverted, open: () => { setReportKind("trial-followups"); openTab("reports"); } }] : []),
    ] : []),
  ].sort((a, b) => {
    const rank = (id: string) => cardOrder.includes(id) ? cardOrder.indexOf(id) : cardOrder.length;
    return rank(a.id) - rank(b.id);
  });
  const cardOptions = overviewCards.map((card, index) => {
    function move(delta: number) {
      const next = overviewCards.map(c => c.id);
      [next[index], next[index + delta]] = [next[index + delta], next[index]];
      saveCardOrder(next);
    }
    return <div key={card.id} className="admin-form-actions"><label>
      <input type="checkbox" checked={!hiddenCards.includes(card.id)} onChange={() => toggleOverviewCard(card.id)} />{card.title}</label>
      <button type="button" disabled={!index} onClick={() => move(-1)}>Выше</button>
      <button type="button" disabled={index === overviewCards.length - 1} onClick={() => move(1)}>Ниже</button></div>;
  });

  const menu: Record<string, React.ReactNode> = {
    overview: access.overview && <button key="overview" className={tab === "overview" ? "on" : ""} onClick={() => openTab("overview")}>
            Сводка
          </button>,
    bookings: access.bookings && <button key="bookings" className={tab === "bookings" ? "on" : ""} onClick={() => { resetBookingFilters(); openTab("bookings"); }}>
            Записи {newCount > 0 && <i>{newCount}</i>}
          </button>,
    payments: access.payments && <button key="payments" className={tab === "payments" ? "on" : ""} aria-current={tab === "payments" ? "page" : undefined} onClick={() => openTab("payments")}>
            Оплаты {!!journal?.summary.reviewCount && <i aria-label="Ожидают проверки">{journal.summary.reviewCount}</i>}
          </button>,
    promotions: access.promotions && <button key="promotions" className={tab === "promotions" ? "on" : ""} onClick={() => openTab("promotions")}>Акции и промокоды</button>,
    clients: access.clients && <button key="clients" className={tab === "clients" ? "on" : ""} onClick={() => { setPaymentClient(undefined); openTab("clients"); }}>Клиенты</button>,
    visits: access.visits && <button key="visits" className={tab === "visits" ? "on" : ""} onClick={() => openTab("visits")}>Посещения</button>,
    schedule: access.schedule && <button key="schedule" className={tab === "schedule" ? "on" : ""} onClick={() => openTab("schedule")}>{trainer ? "Моё расписание" : "Расписание"}</button>,
    individual: access.individual && <button key="individual" className={tab === "individual" ? "on" : ""} onClick={() => openTab("individual")}>Индивидуальные тренировки</button>,
    team: access.team && <button key="team" className={tab === "team" ? "on" : ""} onClick={() => openTab("team")}>Сотрудники</button>,
    settings: access.settings && <button key="settings" className={tab === "settings" ? "on" : ""} onClick={() => openTab("settings")}>Настройки клуба</button>,
    panel: access.panel && <button key="panel" className={tab === "panel" ? "on" : ""} onClick={() => openTab("panel")}>Настройки панели</button>,
    reports: access.reports && <button key="reports" className={tab === "reports" ? "on" : ""} onClick={() => { setReportKind(undefined); openTab("reports"); }}>Аналитика</button>,
    reviews: access.reviews && <button key="reviews" className={tab === "reviews" ? "on" : ""} onClick={() => openTab("reviews")}>Отзывы</button>,
  };
  const allKeys = Object.keys(menu).filter(key => Boolean(menu[key]));
  const ordered = (order: string[]) => [...new Set([...order, ...allKeys])].filter(key => Boolean(menu[key]));
  const visibleMenu = ordered(prefs.order).filter(key => fixedMenuTabs.includes(key) || !prefs.hidden.includes(key));
  const workspaceGroups: [string, string[]][] = [
    ["Работа клуба", ["overview", "bookings", "schedule", "individual", "visits"]],
    ["Люди", ["clients", "team"]],
    ["Финансы", ["payments", "promotions"]],
    ["Управление", ["reports", "settings", "reviews", "panel"]],
  ];
  const draftOrder = ordered(panelDraft.order);
  function mergeVisibleMenuOrder(original: string[], nextVisible: string[]) {
    const visible = new Set(allKeys);
    const source = [...new Set(original)];
    let cursor = 0;
    const merged = source.map(key => visible.has(key) ? nextVisible[cursor++] ?? key : key);
    const included = new Set(merged.filter(key => visible.has(key)));
    for (const key of nextVisible) if (!included.has(key)) merged.push(key);
    return merged;
  }
  function setVisibleMenuOrder(nextVisible: string[]) {
    setPanelDraft(current => ({ ...current, order: mergeVisibleMenuOrder(current.order, nextVisible) }));
  }
  function resetMenuDraft() {
    setPanelDraft(current => panelMenuOnly ? {
      ...current,
      order: current.order.filter(key => !allKeys.includes(key)),
      hidden: current.hidden.filter(key => !allKeys.includes(key)),
    } : { ...current, order: [], hidden: [] });
  }
  function moveMenu(key: string, delta: number) {
    const next = [...draftOrder];
    const index = next.indexOf(key);
    if (index < 0 || index + delta < 0 || index + delta >= next.length) return;
    [next[index], next[index + delta]] = [next[index + delta], next[index]];
    setVisibleMenuOrder(next);
  }
  function moveMenuTo(key: string, target: string, after: boolean) {
    const next = [...draftOrder];
    const from = next.indexOf(key);
    const targetIndex = next.indexOf(target);
    if (from < 0 || targetIndex < 0 || from === targetIndex) return;
    next.splice(from, 1);
    let insertAt = targetIndex + (after ? 1 : 0);
    if (from < targetIndex) insertAt -= 1;
    next.splice(insertAt, 0, key);
    setVisibleMenuOrder(next);
  }
  function announceMenuPosition(key: string, order: string[]) {
    const position = order.indexOf(key) + 1;
    setMenuDragAnnouncement(`${tabLabels[key as keyof typeof tabLabels]} — позиция ${position} из ${order.length}. Изменения сохраните кнопкой «Сохранить».`);
  }
  function startPointerMenuDrag(event: React.PointerEvent<HTMLButtonElement>, key: string) {
    if (panelSaving || event.button !== 0) return;
    event.currentTarget.focus();
    event.currentTarget.setPointerCapture(event.pointerId);
    pointerMenuDrag.current = {
      pointerId: event.pointerId, key, startX: event.clientX, startY: event.clientY,
      active: false, original: [...panelDraft.order],
    };
  }
  function movePointerMenuDrag(event: React.PointerEvent<HTMLFieldSetElement>) {
    const drag = pointerMenuDrag.current;
    if (!drag || drag.pointerId !== event.pointerId || panelSaving) return;
    if (!drag.active && Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY) < 6) return;
    if (!drag.active) {
      drag.active = true;
      setMenuDrag({ key: drag.key });
    }
    const hovered = document.elementFromPoint(event.clientX, event.clientY)?.closest<HTMLElement>("[data-menu-key]");
    const target = hovered?.dataset.menuKey;
    if (!target || target === drag.key) { setMenuDrag({ key: drag.key }); return; }
    const bounds = hovered!.getBoundingClientRect();
    const after = event.clientY >= bounds.top + bounds.height / 2;
    const signature = `${target}:${after}`;
    setMenuDrag({ key: drag.key, target, after });
    if (drag.lastDrop === signature) return;
    drag.lastDrop = signature;
    moveMenuTo(drag.key, target, after);
    const next = [...draftOrder];
    const from = next.indexOf(drag.key);
    const targetIndex = next.indexOf(target);
    if (from >= 0 && targetIndex >= 0) {
      next.splice(from, 1);
      next.splice(targetIndex + (after ? 1 : 0) - (from < targetIndex ? 1 : 0), 0, drag.key);
      announceMenuPosition(drag.key, next);
    }
  }
  function finishPointerMenuDrag(event: React.PointerEvent<HTMLFieldSetElement>, cancelled = false) {
    const drag = pointerMenuDrag.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    if (cancelled && drag.active) {
      setPanelDraft(current => ({ ...current, order: drag.original }));
      setMenuDragAnnouncement("Перемещение отменено.");
    }
    pointerMenuDrag.current = undefined;
    setMenuDrag(undefined);
  }
  function handleMenuDragKey(event: React.KeyboardEvent<HTMLFieldSetElement>) {
    const handle = (event.target as HTMLElement).closest<HTMLElement>(".sport-panel-drag-handle");
    const key = handle?.closest<HTMLElement>("[data-menu-key]")?.dataset.menuKey;
    const activeDrag = keyboardMenuDrag.current;
    if (event.key === " " || event.key === "Spacebar") {
      if (!key || panelSaving) return;
      event.preventDefault();
      if (activeDrag?.key === key) {
        keyboardMenuDrag.current = undefined;
        setMenuDrag(undefined);
        announceMenuPosition(key, draftOrder);
      } else if (!activeDrag) {
        keyboardMenuDrag.current = { key, original: [...panelDraft.order] };
        setMenuDrag({ key });
        setMenuDragAnnouncement(`${tabLabels[key as keyof typeof tabLabels]} выбрано для перемещения. Используйте стрелки вверх и вниз, пробел — завершить, Escape — отменить.`);
      }
      return;
    }
    const drag = keyboardMenuDrag.current;
    const pointerDrag = pointerMenuDrag.current;
    if (event.key === "Escape") {
      event.preventDefault();
      if (drag) {
        setPanelDraft(current => ({ ...current, order: drag.original }));
        keyboardMenuDrag.current = undefined;
      } else if (pointerDrag?.active) {
        setPanelDraft(current => ({ ...current, order: pointerDrag.original }));
        pointerMenuDrag.current = undefined;
      } else return;
      setMenuDrag(undefined);
      setMenuDragAnnouncement("Перемещение отменено.");
      return;
    } else if (event.key === "ArrowUp" || event.key === "ArrowDown") {
      if (!drag) return;
      event.preventDefault();
      moveMenu(drag.key, event.key === "ArrowUp" ? -1 : 1);
      const currentIndex = draftOrder.indexOf(drag.key);
      const next = [...draftOrder];
      const nextIndex = currentIndex + (event.key === "ArrowUp" ? -1 : 1);
      if (currentIndex >= 0 && nextIndex >= 0 && nextIndex < next.length) {
        [next[currentIndex], next[nextIndex]] = [next[nextIndex], next[currentIndex]];
        announceMenuPosition(drag.key, next);
      }
    }
  }
  const accountPerson = <div className="adm-account-person">
    <span className="adm-account-avatar" aria-hidden="true">{viewerName.trim().split(/\s+/).slice(0, 2).map((part) => part[0]).join("").toUpperCase()}</span>
    <span><strong><a href="/sport/profile">{viewerName}</a></strong><small>{({ owner: "Владелец", manager: "Управляющий", admin: "Администратор", trainer: "Тренер" } as Record<string, string>)[role] || "Сотрудник клуба"}</small></span>
  </div>;
  const spartaPaymentsWorkspace = ADMIN_WORKSPACE && slug === "sparta";
  const setPaymentFilterMonth = (month: string) => { setPaymentPage(1); putPaymentMonth(month); };
  const paymentMonthPicker = spartaPaymentsWorkspace ? <PaymentMonthPicker label={payFilter === "received" ? "Месяц поступления" : "Месяц абонемента"} value={payMonth} onChange={setPaymentFilterMonth}/> : <div className="payment-month-nav" aria-label="Месяц журнала оплат">
    <button type="button" className="admin-secondary" aria-label="Предыдущий месяц" onClick={() => shiftPaymentMonth(-1)}>‹</button>
    <label>{payFilter === "received" ? "Месяц поступления" : "Месяц абонемента"}<input type="month" value={payMonth} onChange={(e) => { setPaymentPage(1); putPaymentMonth(e.target.value); }} /></label>
    <button type="button" className="admin-secondary" aria-label="Следующий месяц" onClick={() => shiftPaymentMonth(1)}>›</button>
  </div>;
  const paymentSearchField = <label>Поиск по ФИО или телефону<input type="search" maxLength={100} value={paySearch} onChange={(event) => { setPaySearch(event.target.value); setPaymentPage(1); }} /></label>;
  const paymentExtraFilters = <details className="admin-extra-filters">
    <summary>Дополнительные фильтры{(payMethod !== "all" || payAmount || payPurchase !== "all" || payGym) && " · применены"}</summary>
    <div className="admin-filter-fields">
      {spartaPaymentsWorkspace ? <BookingFilterSelect label="Способ оплаты" value={payMethod} options={[{ value: "all", label: "Все способы" }, ...Object.entries(paymentMethodLabels).map(([value, label]) => ({ value, label }))]} onChange={value => { setPayMethod(value); setPaymentPage(1); }}/>
        : <label>Способ оплаты<select value={payMethod} onChange={event => { setPayMethod(event.target.value); setPaymentPage(1); }}><option value="all">Все способы</option>{Object.entries(paymentMethodLabels).map(([code, label]) => <option key={code} value={code}>{label}</option>)}</select></label>}
      <label>Сумма, ₽<input type="number" min="0" step=".01" value={payAmount} onChange={event => { setPayAmount(event.target.value); setPaymentPage(1); }} /></label>
      {spartaPaymentsWorkspace ? <BookingFilterSelect label="Тип покупки" value={payPurchase} options={[{ value: "all", label: "Все покупки" }, ...Object.entries(purchaseLabels).map(([value, label]) => ({ value, label }))]} onChange={value => { setPayPurchase(value); setPaymentPage(1); }}/>
        : <label>Тип покупки<select value={payPurchase} onChange={event => { setPayPurchase(event.target.value); setPaymentPage(1); }}><option value="all">Все покупки</option>{Object.entries(purchaseLabels).map(([code, label]) => <option key={code} value={code}>{label}</option>)}</select></label>}
      {spartaPaymentsWorkspace ? <BookingFilterSelect label="Зал" value={payGym} options={[{ value: "", label: "Любой зал" }, { value: "without-venue", label: "Без привязки к залу" }, { value: "all-club-venues", label: "Общие тарифы клуба" }, ...gyms.map(gym => ({ value: gym.address, label: gym.address }))]} onChange={value => { setPayGym(value); setPaymentPage(1); }}/>
        : <label>Зал<select value={payGym} onChange={event => { setPayGym(event.target.value); setPaymentPage(1); }}><option value="">Любой зал</option><option value="without-venue">Без привязки к залу</option><option value="all-club-venues">Общие тарифы клуба</option>{gyms.map(gym => <option key={gym.id} value={gym.address}>{gym.address}</option>)}</select></label>}
    </div>
  </details>;
  const paidMemberships = <p>Оплачено за абонементы месяца · {rub(journal?.summary.paidForMonth ?? 0)}</p>;
  const paymentReport = payMonth && <ReportLinks slug={slug} path="/manage/payment-journal" filters={new URLSearchParams({
    month: payMonth + "-01", status: payFilter, method: payMethod, search: paySearch.trim(), purchase: payPurchase, gym: payGym, sort: paySort.sort, descending: String(paySort.descending), ...(payAmount ? { amount: payAmount } : {}),
  })} />;
  const paymentColumns = <ColumnOptions options={{ purchase: "Месяц и покупка", amount: "Сумма и способ" }} hidden={payHidden} save={savePayHidden} workspace={spartaPaymentsWorkspace}/>;
  const paymentSummary = <div className="kpis kpis-3">
      <div className="kpi">
        <span>Поступило за период</span>
        <b>{rub(paidSum)}</b>
        {ADMIN_WORKSPACE && <small>Оплачено за абонементы месяца · {rub(journal?.summary.paidForMonth ?? 0)}</small>}
      </div>
      <div className="kpi kpi-red">
        <span>Ожидается</span>
        <b>{rub(pendingSum)}</b>
      </div>
      <div className="kpi">
        <span>{ADMIN_WORKSPACE ? "На проверке" : "Платежей"}</span>
        <b>{(ADMIN_WORKSPACE ? journal?.summary.reviewCount : journal?.summary.monthCount) ?? 0}</b>
        {ADMIN_WORKSPACE && <small>Платежей за месяц · {journal?.summary.monthCount ?? 0}</small>}
      </div>
    </div>;
  const paymentEntryForm = (canIssueMemberships || linkPayment) && <form className="admin-editor payment-entry" onSubmit={addPayment}>
      <fieldset disabled={paymentBusy} className="admin-editor-grid">
        {linkPayment && <p>Привязка записи об оплате: {linkPayment.name} · {linkPayment.plan} · {linkPayment.month}</p>}
          <label>Участник<input aria-label="Имя участника" placeholder="Введите имя или телефон для поиска" maxLength={100} value={newMember} onChange={(event) => {
            setNewMember(event.target.value); setPaymentParticipant(undefined);
          }} required /></label>
          {!linkPayment && (spartaPaymentsWorkspace ? <PaymentFormSelect label="Тариф" name="plan_code" required value={manualPlanId}
            options={[{ value: "", label: "Выберите тариф" }, ...plans.map(plan => ({ value: plan.id, label: `${plan.name} · ${rub(plan.price)}` }))]}
            onChange={setManualPlanId}/>
            : <label>Тариф<select name="plan_code" required value={manualPlanId} onChange={event => setManualPlanId(event.target.value)}>
              <option value="">Выберите тариф</option>
              {plans.map((plan) => <option key={plan.id} value={plan.id}>{plan.name} · {rub(plan.price)}</option>)}
            </select></label>)}
          {!paymentParticipant && paymentCandidates.length > 0 && <ul className="admin-editor-wide">
            {paymentCandidates.map((item) => <li key={item.id}><button type="button" className="admin-secondary" onClick={() => {
              setPaymentParticipant(item); setNewMember(item.name);
            }}>{item.name} · {item.phone} {item.kind === "child" ? "· ребёнок" : ""}</button></li>)}
          </ul>}
          {paymentParticipant && <>
            <p>Выбран участник: {paymentParticipant.name} · {paymentParticipant.phone}</p>
            {!linkPayment && manualTerms && manualPlan && <ManualMembershipTerms slug={slug} plan={manualPlan} person={paymentParticipant.id} month={payMonth}/>}
            {!linkPayment && !manualTerms && (spartaPaymentsWorkspace ? <PaymentFormSelect label="Постоянная группа" name="group_code" value={paymentGroupCode}
              options={[{ value: "", label: "Без группы" }, ...activePaymentGroups.map(item => ({ value: item.id, label: `${item.discipline} · ${item.gym} · ${item.coach} · ${item.time}` }))]}
              onChange={setPaymentGroupCode}/>
              : <label>Постоянная группа<select name="group_code"><option value="">Без группы</option>
                {trainings.filter((item) => item.active).map((item) => <option key={item.id} value={item.id}>{item.discipline} · {item.gym} · {item.coach} · {item.time}</option>)}
              </select></label>)}
            {!linkPayment && canConfirmPayments && <>
              <label><input type="checkbox" checked={paymentReceived} onChange={(event) => {
                const checked = event.target.checked;
                setPaymentReceived(checked);
                if (!checked) setPaymentReceivedMethod("");
              }} /> Оплата уже поступила</label>
              {paymentReceived && <>
                <label>Дата поступления<input type="date" name="paid_on" required max={current} defaultValue={current} /></label>
                {spartaPaymentsWorkspace ? <PaymentFormSelect label="Способ оплаты" name="method" value={paymentReceivedMethod} required
                  options={[{ value: "", label: "Выберите способ" }, ...PAYMENT_METHOD_OPTIONS.map(option => ({ value: option.label, label: option.label }))]}
                  onChange={setPaymentReceivedMethod}/>
                  : <label>Способ оплаты<select name="method" required defaultValue=""><option value="">Выберите способ</option>
                    {allowedPaymentMethods.map((code) => <option key={code} value={paymentMethodLabels[code]}>{paymentMethodLabels[code]}</option>)}
                  </select></label>}
              </>}
            </>}
          </>}
        <button className="btn btn-black payment-entry-submit" disabled={!!linkPayment && !paymentParticipant}>{linkPayment ? "Привязать оплату" : paymentParticipant ? paymentReceived ? "Внести оплату" : "Выставить счёт" : "Добавить в журнал по ФИО"}</button>
        {linkPayment && !ADMIN_WORKSPACE && <button type="button" className="admin-secondary" onClick={() => {
          setLinkPayment(undefined); setNewMember(""); setPaymentParticipant(undefined);
        }}>Отмена</button>}
      </fieldset>
    </form>;
  const paymentStatus = (p: Payment) => p.status === "paid" ? "Оплачено" : p.reviewRequestedAt ? "Ожидает проверки" : p.overdue ? "Срок оплаты прошёл" : "Ожидает";
  const paymentStatusBadge = (p: Payment) =>
    <i className={p.status === "paid" ? "st st-came" : "st st-new"}>{paymentStatus(p)}</i>;
  const paymentDue = (p: Payment) => p.dueDate && <small>Оплатить до {fmtDueDate(p.dueDate)} включительно</small>;
  const paymentFacts = (p: Payment, inspector = false) => <>
    <span>
      {canManageBookings && (p.participantId || p.bookingId) ? <button className="admin-text-button" onClick={() => {
        const id = p.participantId ?? p.bookingId;
        if (!id) return;
        setPaymentClient({ id, participantId: p.participantId ?? undefined, name: p.participantName || p.name, phone: p.phone ?? undefined });
        openTab("clients");
      }}>{inspector ? "Открыть карточку клиента" : p.participantName || p.name}</button> : !inspector && <b>{p.participantName || p.name}</b>}
      {p.representative && p.representative !== p.name && <small>Представитель: {p.representative}</small>}
      {p.phone && <small><a href={`tel:${p.phone}`}>{p.phone}</a></small>}
      {!inspector && p.orderNumber && <small>Заказ {p.orderNumber}</small>}
      {p.buyerName && <><small>Покупатель: {p.buyerName} · {p.buyerPhone}</small>
        <small>От: {p.giverName}{p.anonymous ? " · анонимно для получателя" : ""}</small></>}
      {p.reviewRequestedAt && <small>На проверке с {new Date(p.reviewRequestedAt).toLocaleString("ru-RU", { timeZone: CLUB_CLOCK.resolvedOptions().timeZone })}</small>}
      <small>Выставлено: {fmtDate(p.date)}</small>
    </span>
    <span><small>{p.planType ? purchaseLabels[p.planType] : "Покупка"}</small><b>{p.plan}</b>{p.parts?.[0]?.promotion && <small>{p.parts[0].promotion.name} · скидка {priceRub(p.parts.reduce((sum, part) => sum + Number(part.discount || 0), 0))}</small>}
      <small>{new Date(`${p.month ?? p.date.slice(0, 7)}-01`).toLocaleDateString("ru-RU", { month: "long", year: "numeric" })}</small>
      {p.planType !== "gift" && <>
        <small>Зал: {p.allGyms ? "Все залы клуба" : p.gym || "Не указан"}</small>
        <small>Тренер: {p.coach || (p.allGyms ? "Любой тренер клуба" : "Не указан")}</small>
      </>}
    </span>
    <span>
      {!inspector && <b>{priceRub(p.amount)}</b>}
      {p.parts?.some((part) => part.manualAdjustment) && <small>Сумма скорректирована клубом</small>}
      {p.parts?.map((part) => <small key={part.month}>{paymentPartLabel(part)} · {rub(Number(part.amount))}</small>)}
    </span>
    <span>
      {!inspector && <>{paymentStatusBadge(p)}{paymentDue(p)}</>}
      {p.validUntil && <small>Действует {p.startsOn && `с ${fmtDate(p.startsOn)} `}до {fmtDate(p.validUntil)} включительно</small>}
      {p.method && <small>{p.method}</small>}
      {p.status === "paid" && <small>Дата поступления: {p.paidAt ? fmtDate(p.paidAt) : "не указана"}</small>}
    </span>
  </>;
  const paymentActions = (p: Payment) => {
    const deleteAction = <button type="button" className="ghost" disabled={!!deletingPayment} onClick={() => void deletePayment(p)}>
      {deletingPayment === p.id ? "Удаляем…" : "Удалить заявку"}
    </button>;
    const Actions = ADMIN_WORKSPACE ? "div" : "span";
    const adjust = p.canAdjustAmount && <button type="button" data-primary={ADMIN_WORKSPACE || undefined} onClick={() => {
      setAdjustmentError(""); setAdjustmentConflict(false); setAdjustingPayment(p);
    }}>Скорректировать сумму</button>;
    const confirm = <button type="button" data-primary={ADMIN_WORKSPACE && !p.canAdjustAmount || undefined}
      onClick={() => { setConfirmationError(""); setConfirmationMethod(""); setConfirmationPaidOn(current); setConfirmingPayment(p); }}>Подтвердить оплату</button>;
    const pending = canConfirmPayments && p.status === "pending";
    return <Actions className="acts">
      {ADMIN_WORKSPACE && !adjust && pending ? confirm : adjust}
      {canConfirmPayments && !p.bookingId && p.planType !== "gift" && <button type="button" onClick={() => {
        setPaymentAssignmentError(""); setAssigningPayment(p);
      }}>{p.gym && p.coach ? "Изменить зал и тренера" : "Указать зал и тренера"}</button>}
      {canConfirmPayments && !p.membershipId && !p.bookingId && p.planType !== "gift" && <button type="button" onClick={(event) => {
        if (ADMIN_WORKSPACE) { beginPaymentEntry(event.currentTarget, p); return; }
        setLinkPayment(p); setNewMember(p.name); setPaymentParticipant(undefined);
      }}>Привязать к участнику</button>}
      {pending && (
        <>
          {(!ADMIN_WORKSPACE || adjust) && confirm}
          {p.reviewRequestedAt && <button onClick={() => undoPaid(p.id)}>Перевод не найден</button>}
          {ADMIN_WORKSPACE ? <details key={p.id} className="sport-payment-more">
            <summary>Ещё</summary>
            {deleteAction}
          </details> : deleteAction}
        </>
      )}
      {canConfirmPayments && p.status === "paid" && <button className="ghost" onClick={() => undoPaid(p.id)}>Отменить отметку</button>}
    </Actions>;
  };
  const hasBookingSlot = (booking: Booking) => Boolean(booking.date && booking.time && booking.time !== "По согласованию");
  const queueNeedsTime = (bookingResults?.bookings ?? []).filter((booking) => booking.status === "new" && booking.kind !== "individual" && !hasBookingSlot(booking));
  const queueNeedsConfirmation = (bookingResults?.bookings ?? []).filter((booking) => booking.status === "new" && hasBookingSlot(booking));
  const queueIndividual = (bookingResults?.bookings ?? []).filter((booking) => booking.status === "new" && booking.kind === "individual" && !hasBookingSlot(booking));
  const actionQueue = [...queueNeedsTime, ...queueNeedsConfirmation, ...queueIndividual];
  return (
    <div className={`adm${slug === "sparta" ? " adm-sparta" : ""}${ADMIN_WORKSPACE ? " adm-workspace" : ""}`}
      data-payment-screen={ADMIN_WORKSPACE && tab === "payments" && (paymentEntryOpen || selectedPaymentId) ? "true" : undefined}>
      <aside className={`adm-side${menuOpen ? " adm-side-open" : ""}`}>
        <div className="adm-side-heading"><div className="adm-logo">
          {clubLogo && <img src={clubLogo} alt="" />}
          <div>
            {organization.name}<small>{trainer ? "Кабинет тренера" : "Кабинет клуба"}</small>
          </div>
        </div>
        <button type="button" className="adm-menu-toggle" aria-label={menuOpen ? "Закрыть меню" : "Открыть меню"} aria-expanded={menuOpen} aria-controls="club-navigation" onClick={() => setMenuOpen((open) => !open)}><span aria-hidden="true">{menuOpen ? "×" : "☰"}</span></button></div>
        {slug === "sparta" && <div className="adm-sparta-profile">{accountPerson}</div>}
        <nav id="club-navigation" aria-label="Разделы кабинета">
          {ADMIN_WORKSPACE ? workspaceGroups.map(([label, keys]) => {
            const items = visibleMenu.filter(key => keys.includes(key));
            return items.length > 0 && <section key={label} className="sport-workspace-nav-group" aria-label={label}>
              <h2>{label}</h2>
              {items.map(key => menu[key])}
            </section>;
          }) : visibleMenu.map(key => menu[key])}
        </nav>
        <div className={slug === "sparta" ? "adm-account adm-sparta-actions" : "adm-account"}>
          {slug !== "sparta" && accountPerson}
          <button type="button" className="adm-site-link" onClick={onExit}>Открыть сайт клуба ↗</button>
          <a className={slug === "sparta" ? "adm-site-link adm-sparta-logout" : "adm-site-link"} href="/sport/logout">Выйти</a>
        </div>
      </aside>

      <main inert={slug === "sparta" && ADMIN_WORKSPACE && Boolean(assigning || adding)} className={`adm-main ${tab === "overview" ? "club-overview-panel" : tab === "payments" ? "adm-payments" : tab === "bookings" ? "adm-bookings-page" : ""} ${tab === "bookings" && selectedBookingId ? "adm-booking-inspector-open" : ""}`}>
        <p className="admin-context">Кабинет клуба / {tabLabels[tab]}</p>
        {actionError && (!ADMIN_WORKSPACE || tab !== "payments" || !selectedPaymentId || paymentEntryOpen) && <p className="sport-admin-alert" role="alert">{actionError}</p>}
        {tab === "overview" && (
          slug === "sparta" && ADMIN_WORKSPACE ? <>
            <header className="adm-top overview-header">
              <div>
                <h1 className="adm-h">Сводка</h1>
                <p className="admin-hint">Очереди клуба, занятия на сегодня и итоги месяца.</p>
              </div>
              {canManageBookings && <button type="button" className="btn btn-black" onClick={() => setAdding(true)}>+ Новая запись</button>}
            </header>

            <section className="sport-overview-section sport-overview-attention" aria-labelledby="sport-overview-attention-title">
              <div className="sport-overview-section-heading">
                <div><h2 id="sport-overview-attention-title">Требует внимания</h2><p>Только текущие очереди и контрольные счётчики.</p></div>
                {!!overviewCards.length && <button type="button" className="admin-secondary" onClick={() => {
                  const settings = document.getElementById("sport-overview-card-settings") as HTMLDetailsElement | null;
                  if (settings) { settings.open = true; settings.scrollIntoView({ block: "nearest" }); }
                }}>Настроить карточки</button>}
              </div>
              <div className="sport-overview-cards">
                {overviewCards.filter((card) => card.id !== "received" && !hiddenCards.includes(card.id)).map((card) => {
                  const available = card.id !== "review" || Boolean(journal && journalMonth === current.slice(0, 7));
                  const failed = card.id === "review" && Boolean(journalError) && !available;
                  const value = card.id === "review" && !available ? failed ? "Недоступно" : "Загрузка…" : card.value;
                  return <button key={card.id} type="button" className={`sport-overview-card${card.id === "review" ? " sport-overview-card-priority" : ""}`} onClick={card.open} aria-describedby={"caption" in card && card.caption ? `sport-overview-caption-${card.id}` : undefined}>
                    <span className="sport-overview-card-title">{card.title}</span><b aria-live={card.id === "review" && !available ? "polite" : undefined}>{value}</b>
                    {"caption" in card && card.caption && <em id={`sport-overview-caption-${card.id}`}>{card.caption}</em>}
                    {failed && <span className="sport-overview-card-note" role="status">Не удалось загрузить счётчик. Журнал можно открыть.</span>}
                  </button>;
                })}
                {!overviewCards.some((card) => card.id !== "received" && !hiddenCards.includes(card.id)) && <p className="sport-overview-empty">{overviewCards.some((card) => card.id !== "received") ? "Карточки скрыты в настройках." : "Нет доступных показателей."}</p>}
              </div>
            </section>

            {canManageBookings && <section className="overview-venue-panel sport-overview-section" aria-labelledby="club-venues-today">
              <header className="adm-top">
                <div><h2 className="adm-sub" id="club-venues-today">Сегодня по залам</h2><p className="sport-overview-section-caption">Записи и посещения за {new Date(`${current}T12:00:00`).toLocaleDateString("ru-RU", { day: "numeric", month: "long" })}.</p></div>
                {canManageSchedule && <button className="admin-secondary" type="button" onClick={() => openTab("schedule")}>Открыть расписание</button>}
              </header>
              <table className="overview-venues" aria-labelledby="club-venues-today">
                <thead><tr><th scope="col">Зал</th>{canManageSchedule && <th scope="col">Занятий</th>}<th scope="col">Записано</th>{trackAttendance && <th scope="col">Посещений</th>}</tr></thead>
                <tbody>
                  {!gyms.length && <tr><td colSpan={2 + Number(canManageSchedule) + Number(trackAttendance)}>Залы пока не добавлены</td></tr>}
                  {gyms.map((venue) => {
                    const venueBookings = todayBookings.filter((booking) => booking.gym === venue.address);
                    const venueTrainings = todayTrainings?.filter((training) => training.venueId == null ? training.gym === venue.address : String(training.venueId) === venue.id);
                    return <tr key={venue.id}>
                      <th scope="row"><button className="admin-text-button" type="button" onClick={() => openTodayBookings(venue.address)}>{venue.address}</button></th>
                      {canManageSchedule && <td>{venueTrainings?.length ?? <span role={overviewClosuresError ? "status" : undefined}>{overviewClosuresError ? "Недоступно" : "Загрузка…"}</span>}</td>}
                      <td><button className="admin-text-button" type="button" onClick={() => openTodayBookings(venue.address)}>{venueBookings.length}</button></td>
                      {trackAttendance && <td><button className="admin-text-button" type="button" onClick={() => openTodayBookings(venue.address, true)}>{venueBookings.filter((booking) => booking.status === "came").length}</button></td>}
                    </tr>;
                  })}
                </tbody>
              </table>
            </section>}

            {canManagePayments && <section className="sport-overview-section sport-overview-month" aria-labelledby="sport-overview-month-title">
              <div className="sport-overview-section-heading">
                <div><h2 id="sport-overview-month-title">Итоги месяца</h2><p>{new Date(`${current}T12:00:00`).toLocaleDateString("ru-RU", { month: "long", year: "numeric" })}</p></div>
                <button type="button" className="admin-secondary" onClick={() => openOverviewPayments("all")}>Открыть оплаты</button>
              </div>
              <div className="sport-overview-cards sport-overview-month-cards">
                {overviewCards.filter((card) => card.id === "received" && !hiddenCards.includes(card.id)).map((card) => {
                  const available = Boolean(journal && journalMonth === current.slice(0, 7));
                  return <button key={card.id} type="button" className="sport-overview-card" onClick={card.open}>
                    <span className="sport-overview-card-title">{card.title}</span><b aria-live={!available && !journalError ? "polite" : undefined}>{available ? card.value : journalError ? "Недоступно" : "Загрузка…"}</b>
                    {"caption" in card && card.caption && <em>{card.caption}</em>}
                  </button>;
                })}
                <div className="sport-overview-card sport-overview-card-static"><span className="sport-overview-card-title">Оплачено за абонементы месяца</span><b aria-live={!journal || journalMonth !== current.slice(0, 7) ? "polite" : undefined}>{journal && journalMonth === current.slice(0, 7) ? rub(journal.summary.paidForMonth) : journalError ? "Недоступно" : "Загрузка…"}</b><em>Период абонемента</em></div>
              </div>
            </section>}

            {(canManageBookings || canManageSchedule) && <ul className="overview-counts sport-overview-links">
              {canManageBookings && <>
                <li><button type="button" className="admin-text-button" onClick={() => openNewBookings()}>Новые заявки</button></li>
                <li><button type="button" className="admin-text-button" onClick={() => openTodayBookings()}>Записи на сегодня</button></li>
                {trackAttendance && <li><button type="button" className="admin-text-button" onClick={() => openTodayBookings("all", true)}>Отмеченные посещения сегодня</button></li>}
              </>}
              {canManageSchedule && <li>Активные шаблоны тренировок: {trainings.filter((item) => item.active).length}</li>}
            </ul>}
            {!!overviewCards.length && <details id="sport-overview-card-settings" className="admin-disclosure sport-overview-settings">
              <summary>Настроить карточки сводки</summary>
              {cardOptions}
            </details>}
          </> : <>
            <header className="adm-top overview-header">
              <div>
                <h1 className="adm-h">Сводка</h1>
                <p className="admin-hint">Что требует внимания сегодня и что происходит в клубе.</p>
              </div>
              {canManageBookings && <button type="button" className="btn btn-black" onClick={() => setAdding(true)}>+ Новая запись</button>}
            </header>
            <div className="kpis">
              {overviewCards.filter((card) => !hiddenCards.includes(card.id)).map((card) =>
                <button key={card.id} type="button" className={`kpi${card.id === "outstanding" ? " kpi-red" : ""}`} onClick={card.open}>
                  <span>{card.title}</span><b>{card.value}</b>
                  {"caption" in card && card.caption && <em>{card.caption}</em>}
                </button>)}
            </div>
            {canManageBookings && <section className="overview-venue-panel" aria-labelledby="club-venues-today">
              <header className="adm-top">
                <h2 className="adm-sub" id="club-venues-today">Сегодня по залам</h2>
                {canManageSchedule && <button type="button" className="admin-secondary" onClick={() => openTab("schedule")}>Открыть расписание</button>}
              </header>
              <table className="overview-venues" aria-labelledby="club-venues-today">
                <thead><tr><th scope="col">Зал</th>{canManageSchedule && <th scope="col">Занятий</th>}<th scope="col">Записано</th>{trackAttendance && <th scope="col">Посещений</th>}</tr></thead>
                <tbody>
                  {!gyms.length && <tr><td colSpan={2 + Number(canManageSchedule) + Number(trackAttendance)}>Залы пока не добавлены</td></tr>}
                  {gyms.map((venue) => {
                    const venueBookings = todayBookings.filter((booking) => booking.gym === venue.address);
                    const venueTrainings = todayTrainings?.filter((training) => training.venueId == null ? training.gym === venue.address : String(training.venueId) === venue.id);
                    return <tr key={venue.id}>
                      <th scope="row"><button className="admin-text-button" onClick={() => openTodayBookings(venue.address)}>{venue.address}</button></th>
                      {canManageSchedule && <td>{venueTrainings?.length ?? "—"}</td>}
                      <td>{venueBookings.length}</td>
                      {trackAttendance && <td><button className="admin-text-button" onClick={() => openTodayBookings(venue.address, true)}>{venueBookings.filter((booking) => booking.status === "came").length}</button></td>}
                    </tr>;
                  })}
                </tbody>
              </table>
            </section>}
            {(canManageBookings || canManageSchedule || canManagePayments) && <ul className="overview-counts">
              {canManageBookings && <>
                <li><button type="button" className="admin-text-button" onClick={() => openNewBookings()}>Перейти к заявкам</button></li>
                <li><button type="button" className="admin-text-button" onClick={() => openTodayBookings()}>Записи на сегодня</button></li>
                {trackAttendance && <li><button type="button" className="admin-text-button" onClick={() => openTodayBookings("all", true)}>Отмеченные посещения сегодня</button></li>}
              </>}
              {canManageSchedule && <li>Активные шаблоны тренировок: {trainings.filter((item) => item.active).length}</li>}
              {canManagePayments && <li>Оплачено за абонементы месяца: {rub(journal?.summary.paidForMonth ?? 0)}</li>}
            </ul>}
            {!!overviewCards.length && <details className="admin-disclosure">
              <summary>Настроить карточки сводки</summary>
              {cardOptions}
            </details>}
          </>
        )}
        {tab === "team" && (canManageTeam || canManageSchedule) && <AdminStaff slug={slug} team={canManageTeam ? team : []} permissions={permissions} canAssignPermissions={canAssignPermissions} onSaved={saveStaff} onRemoved={removeStaff} onCoachOrder={reorderCoaches}
          onClient={canManageBookings ? (client) => { setPaymentClient(client); openTab("clients"); } : undefined}>
          {canManageSchedule && <AdminVacation slug={slug} current={current} coaches={coaches} onChanged={(cancelled) => {
            if (!cancelled?.length) return;
            const ids = new Set(cancelled.map(String));
            setBookings((previous) => previous.map((booking) => ids.has(booking.id)
              ? { ...booking, status: "cancelled", cancelledBy: "club", cancellationReason: "Отпуск" } : booking));
            setBookingRevision((value) => value + 1);
          }} />}
        </AdminStaff>}
        {tab === "team" && canSeePayroll && <CoachPayroll slug={slug} coaches={coaches} canEdit={permissions.manage_payroll === true} />}
        {tab === "settings" && ADMIN_WORKSPACE && slug === "sparta" && (permissions.edit_site || canAssignPermissions) && <section className="club-settings-workspace">
          <header className="club-settings-heading">
            <div><p className="club-settings-eyebrow">Кабинет клуба</p><h1 className="adm-h">Настройки клуба</h1></div>
            <p className="club-settings-summary">Сайт, услуги и рабочие документы клуба</p>
          </header>
          <div className="club-settings-layout">
            <nav className="admin-settings-nav club-settings-nav" aria-label="Разделы настроек клуба">
              {permissions.edit_site && <button type="button" className="admin-secondary" aria-current={settingsSection === "site" ? "page" : undefined} aria-pressed={settingsSection === "site"} onClick={() => setSettingsSection("site")}>Сайт клуба</button>}
              {permissions.edit_site && <button type="button" className="admin-secondary" aria-current={settingsSection === "plans" ? "page" : undefined} aria-pressed={settingsSection === "plans"} onClick={() => setSettingsSection("plans")}>Абонементы и услуги</button>}
              {canAssignPermissions && <button type="button" className="admin-secondary" aria-current={settingsSection === "payment" ? "page" : undefined} aria-pressed={settingsSection === "payment"} onClick={() => setSettingsSection("payment")}>Способы оплаты</button>}
              {canAssignPermissions && <button type="button" className="admin-secondary" aria-current={settingsSection === "documents" ? "page" : undefined} aria-pressed={settingsSection === "documents"} onClick={() => setSettingsSection("documents")}>Документы</button>}
              {slug === "sparta" && permissions.edit_site && <button type="button" className="admin-secondary" aria-current={settingsSection === "partners" ? "page" : undefined} aria-pressed={settingsSection === "partners"} onClick={() => setSettingsSection("partners")}>Партнёры</button>}
            </nav>
            <div className="club-settings-content" key={settingsSection}>
              <h2 className="club-settings-section-title">{{ site: "Сайт клуба", plans: "Абонементы и услуги", payment: "Способы оплаты", documents: "Документы", partners: "Партнёры" }[settingsSection]}</h2>
              {settingsSection === "site" && permissions.edit_site && <ClubSettings slug={slug} profile={organization} catalog={siteCatalog} onSaved={onProfileSaved} onCatalogSaved={onSiteSaved} />}
              {settingsSection === "plans" && permissions.edit_site && <SiteCatalogEditor slug={slug} catalog={siteCatalog} onSaved={onSiteSaved} sections={["plans"]} />}
              {settingsSection === "payment" && canAssignPermissions && <ClubPaymentSettings slug={slug} />}
              {settingsSection === "documents" && canAssignPermissions && <AdminDocuments slug={slug} onSaved={onAgreementsSaved} showHeading={false} />}
              {settingsSection === "partners" && slug === "sparta" && permissions.edit_site && <ClubPartners slug={slug} partners={organization.partners ?? []} onSaved={onProfileSaved} />}
            </div>
          </div>
        </section>}
        {tab === "settings" && !(ADMIN_WORKSPACE && slug === "sparta") && (permissions.edit_site || canAssignPermissions) && <>
          <h1 className="adm-h">{{ site: "Сайт клуба", plans: "Абонементы и услуги", payment: "Настройки оплаты", documents: "Документы", partners: "Партнёры" }[settingsSection]}</h1>
          <nav className="admin-settings-nav" aria-label="Разделы настроек клуба">
            {permissions.edit_site && <button type="button" className="admin-secondary" aria-pressed={settingsSection === "site"} onClick={() => setSettingsSection("site")}>Сайт клуба</button>}
            {permissions.edit_site && <button type="button" className="admin-secondary" aria-pressed={settingsSection === "plans"} onClick={() => setSettingsSection("plans")}>Абонементы и услуги</button>}
            {canAssignPermissions && <button type="button" className="admin-secondary" aria-pressed={settingsSection === "payment"} onClick={() => setSettingsSection("payment")}>Оплата</button>}
            {canAssignPermissions && <button type="button" className="admin-secondary" aria-pressed={settingsSection === "documents"} onClick={() => setSettingsSection("documents")}>Документы</button>}
            {slug === "sparta" && permissions.edit_site && <button type="button" className="admin-secondary" aria-pressed={settingsSection === "partners"} onClick={() => setSettingsSection("partners")}>Партнёры</button>}
          </nav>
          {settingsSection === "site" && permissions.edit_site && <ClubSettings slug={slug} profile={organization} catalog={siteCatalog} onSaved={onProfileSaved} onCatalogSaved={onSiteSaved} />}
          {settingsSection === "plans" && permissions.edit_site && <SiteCatalogEditor slug={slug} catalog={siteCatalog} onSaved={onSiteSaved} sections={["plans"]} />}
          {settingsSection === "payment" && canAssignPermissions && <ClubPaymentSettings slug={slug} />}
          {settingsSection === "documents" && canAssignPermissions && <AdminDocuments slug={slug} onSaved={onAgreementsSaved} showHeading={false} />}
          {settingsSection === "partners" && slug === "sparta" && permissions.edit_site && <ClubPartners slug={slug} partners={organization.partners ?? []} onSaved={onProfileSaved} />}
        </>}
          {tab === "panel" && canManagePanelPreferences && <section className={`sport-panel-settings${ADMIN_WORKSPACE && slug === "sparta" ? " is-workspace" : ""}`} aria-labelledby="sport-panel-title">
          {ADMIN_WORKSPACE && slug === "sparta" ? <header className="sport-panel-heading">
            <div><h1 className="adm-h" id="sport-panel-title">Настройки панели</h1><p className="admin-hint">Меню, сводка и рабочие параметры клуба.</p></div>
            <span className="sport-panel-save-note">{panelSection.id === "overview" ? "Вид карточек хранится отдельно для каждого пользователя и устройства." : "Изменения применяются после сохранения."}</span>
          </header> : <h1 className="adm-h" id="sport-panel-title">{panelSection.label}</h1>}
          <nav className={`admin-settings-nav${ADMIN_WORKSPACE && slug === "sparta" ? " sport-panel-tabs" : ""}`} aria-label="Разделы настроек панели">
            {panelSections.map(section => <button key={section.id} type="button" className="admin-secondary"
              aria-pressed={section.id === panelSection.id} onClick={() => { setPanelSection(section.id); setPanelMessage(""); }}>
              {section.label}
            </button>)}
          </nav>
          {ADMIN_WORKSPACE && slug === "sparta" && <h2 className="sport-panel-section-title">{panelSection.label}</h2>}
          <form className={`admin-editor${ADMIN_WORKSPACE && slug === "sparta" ? " sport-panel-form" : ""}`} onSubmit={async (event) => {
            event.preventDefault();
            setPanelSaving(true);
            setPanelMessage("");
            try {
              if (panelMenuOnly) {
                const result = await send<{ menu: { order: string[]; hidden: string[] } }>("/manage/panel-menu", "POST", {
                  order: panelDraft.order, hidden: panelDraft.hidden,
                });
                onProfileSaved({
                  ...organization,
                  panel_settings: {
                ...(organization.panel_settings ?? {}),
                    order: result.menu.order, hidden: result.menu.hidden,
                  },
                });
                setPanelMessage("Меню панели сохранено.");
                return;
              }
              const result = await send<{ organization: ClubProfile }>("/manage/profile", "POST", { track_attendance: attendanceDraft ?? trackAttendance, panel_settings: panelDraft });
              onProfileSaved(result.organization);
              setAttendanceDraft(undefined);
              try { if (panelDraftKey) sessionStorage.removeItem(panelDraftKey); } catch { /* Storage is optional. */ }
              setPanelMessage("Настройки панели сохранены.");
            } catch (error) {
              setPanelMessage(error instanceof Error ? error.message : "Не удалось сохранить настройки.");
            } finally { setPanelSaving(false); }
          }}>
            {panelSection.id === "overview" && <fieldset className="sport-panel-card"><legend>Карточки сводки</legend>{ADMIN_WORKSPACE && slug === "sparta" && <p className="admin-hint">Доступные карточки зависят от ваших прав.</p>}{cardOptions}</fieldset>}
            {panelSection.id === "general" && <fieldset className="sport-panel-card sport-panel-menu-list" disabled={panelSaving}
              aria-describedby="sport-panel-menu-help" onKeyDown={handleMenuDragKey} onPointerMove={movePointerMenuDrag}
              onPointerUp={event => finishPointerMenuDrag(event)} onPointerCancel={event => finishPointerMenuDrag(event, true)}>
              <legend>Порядок и видимость разделов меню</legend>
              {ADMIN_WORKSPACE && slug === "sparta" && <p className="admin-hint">Порядок и видимость пунктов сохраняются для кабинета клуба.</p>}
              <p id="sport-panel-menu-help" className="sport-panel-menu-help">Перетаскивайте за ручку. С клавиатуры: пробел, стрелки вверх и вниз, пробел для завершения или Escape для отмены. Флажок меняет только видимость.</p>
              {draftOrder.map((key) => <div key={key} data-menu-key={key} className={`admin-form-actions sport-panel-menu-row${menuDrag?.key === key ? " is-dragging" : ""}${menuDrag?.target === key && !menuDrag.after ? " drop-before" : ""}${menuDrag?.target === key && menuDrag.after ? " drop-after" : ""}`}>
                <button type="button" className="sport-panel-drag-handle" aria-label={`Переместить «${tabLabels[key as keyof typeof tabLabels]}»`}
                  aria-keyshortcuts="Space ArrowUp ArrowDown Escape" onPointerDown={event => startPointerMenuDrag(event, key)}
                  data-drag-key={key}><span aria-hidden="true">⠿</span></button>
                <strong>{tabLabels[key as keyof typeof tabLabels]}</strong>
                {!fixedMenuTabs.includes(key) && <label><input type="checkbox" checked={!panelDraft.hidden.includes(key)}
                  onChange={e => setPanelDraft({ ...panelDraft, hidden: e.target.checked ? panelDraft.hidden.filter(k => k !== key) : [...panelDraft.hidden, key] })}/>В меню</label>}
              </div>)}
              <p className="sport-panel-drag-status" role="status" aria-live="polite">{menuDragAnnouncement}</p>
              <button type="button" className={ADMIN_WORKSPACE && slug === "sparta" ? "admin-secondary sport-panel-reset" : undefined} onClick={resetMenuDraft}>Вернуть все вкладки и порядок по умолчанию</button>
            </fieldset>}
            {["payments", "clients"].includes(panelSection.id) && <fieldset className={`admin-editor-grid sport-panel-card${ADMIN_WORKSPACE && slug === "sparta" ? " sport-panel-choice" : ""}`} disabled={panelSaving}>
              {panelSection.id === "payments" && <label>Какие оплаты показывать при открытии<select value={panelDraft.payments} onChange={e => setPanelDraft({ ...panelDraft, payments: e.target.value as PanelOptions["payments"] })}>
                {Object.entries({ review: "На проверке", all: "Все", paid: "Оплачено", pending: "Ожидают оплаты", outstanding: "Все неоплаченные", received: "Поступления" }).map(([key,label]) => <option key={key} value={key}>{label}</option>)}</select></label>}
              {panelSection.id === "clients" && <label>Какой список клиентов открывать<select value={panelDraft.clients} onChange={e => setPanelDraft({ ...panelDraft, clients: e.target.value as PanelOptions["clients"] })}>
                <option value="active">Активные абонементы</option><option value="trial">Посетили пробное</option></select></label>}</fieldset>}
            {panelSection.id === "visits" && <fieldset className="sport-panel-card" disabled={panelSaving}>
              <label><input type="checkbox" name="track_attendance" checked={attendanceDraft ?? trackAttendance} onChange={(event) => {
                const checked = event.target.checked;
                setAttendanceDraft(checked);
                try { if (panelDraftKey) sessionStorage.setItem(panelDraftKey, String(checked)); } catch { /* Storage is optional. */ }
              }} /> Вести общий журнал посещений</label>
            </fieldset>}
            {panelSection.id !== "overview" && <button className="btn btn-black sport-panel-save" disabled={panelSaving} type="submit">{panelSaving ? "Сохранение…" : "Сохранить"}</button>}
            {panelMessage && <p className="sport-panel-message" role="status">{panelMessage}</p>}
          </form></section>}
        {tab === "reports" && (canManageBookings || canManagePayments) && <AdminReports key={reportKind ?? "default"} slug={slug} gyms={gyms} coaches={coaches} disciplines={disciplines} current={current} initialKind={reportKind} finances={canManagePayments} attendance={canManageBookings} workspace={ADMIN_WORKSPACE && slug === "sparta"}
          onClient={canManageBookings ? (client) => { setPaymentClient(client); openTab("clients"); } : undefined} />}
        {tab === "documents" && canAssignPermissions && <AdminDocuments slug={slug} onSaved={onAgreementsSaved} />}
        {tab === "reviews" && permissions.manage_reviews && (ADMIN_WORKSPACE && slug === "sparta"
          ? <AdminWorkspaceReviews slug={slug} />
          : <ClubReviews slug={slug} />)}

        {tab === "promotions" && permissions.manage_promotions && <AdminPromotions slug={slug} current={current}
          plans={plans.filter(plan => planKind(plan) === "group" && !/сертификат/i.test(plan.name))} workspace={ADMIN_WORKSPACE} />}
        {tab === "visits" && ADMIN_WORKSPACE && slug === "sparta" && trackAttendance && canManageBookings && <AdminVisits slug={slug} current={current} gyms={gyms} />}
        {canManageBookings && (tab === "clients" || ADMIN_WORKSPACE && slug === "sparta" && clientsVisited) && <div hidden={slug === "sparta" && tab !== "clients"}>
          <AdminClients trackAttendance={trackAttendance} workspace={ADMIN_WORKSPACE} isActive={tab === "clients"} initialCohort={slug === "sparta" ? initialClientCohort : undefined} key={paymentClient?.id ?? "directory"} slug={slug} current={current} gyms={gyms} initialClient={paymentClient}
            onPayment={canIssueMemberships && canManagePayments ? openClientInvoice : undefined}
            onBookingPayment={canIssueMemberships && canManagePayments ? openIndividualPayment : undefined} />
        </div>}

        {tab === "individual" && (canManageSchedule || trainer) && <AdminIndividual slug={slug} coaches={coaches} canCreate={permissions.manage_coaches === true} trainer={trainer}
          workspace={ADMIN_WORKSPACE && slug === "sparta"} canManageSchedule={canManageSchedule} canManageBookings={canManageBookings}
          trackAttendance={trackAttendance} viewerName={viewerName} current={current} onStatus={setB} />}
        {tab === "schedule" && (canManageSchedule || trainer) && <AdminSchedule slug={slug} current={current} role={role} workspace={ADMIN_WORKSPACE} gyms={gyms} coaches={coaches}
          disciplines={disciplines} bookings={bookings} trainings={trainings} exceptions={exceptions}
          onTraining={saveTraining} onException={saveException} onAttendance={setB} trackAttendance={trackAttendance} />}

        {tab === "bookings" && (canManageBookings || trainer) && (
          <>
            <section className="admin-booking-list-context" inert={slug === "sparta" && Boolean(selectedBookingId && bookingMobileScreen)}>
            <div className="adm-top">
              <div><h1 className="adm-h">Записи</h1><p className="admin-hint">Заявки и посещения от первого обращения до прихода.</p></div>
              {canManageBookings && <button className="btn btn-black" onClick={() => setAdding(true)}>
                + Новая запись
              </button>}
            </div>
            {slug === "sparta" && <nav className="seg adm-booking-views" aria-label="Списки записей">
              <button type="button" className={bookingView === "actions" ? "on" : ""} aria-pressed={bookingView === "actions"} onClick={() => changeBookingView("actions")}>Требуют действий</button>
              <button type="button" className={bookingView === "all" ? "on" : ""} aria-pressed={bookingView === "all"} onClick={() => changeBookingView("all")}>Все записи</button>
              {canManageBookings && <button type="button" className={bookingView === "archive" ? "on" : ""} aria-pressed={bookingView === "archive"} onClick={() => { resetBookingFilters(); changeBookingView("archive"); }}>Архив</button>}
            </nav>}
            {(slug !== "sparta" || bookingView === "all") && <div className="seg adm-booking-statuses" role="group" aria-label="Статус записи">
              {(["all", "new", "confirmed", "came", "no_show", "cancelled"] as const).map((s) => (
                <button key={s} className={status === s ? "on" : ""} aria-pressed={status === s} onClick={() => { setBookingPage(1); setStatus(s); }}>
                  {s === "all" ? "Все статусы" : STATUS[s]}
                </button>
              ))}
              {slug !== "sparta" && canManageBookings && <button type="button" aria-pressed={status === "archived"} onClick={() => { resetBookingFilters(); setStatus("archived"); }}>Архив</button>}
            </div>}
            <div className="filters adm-booking-filters">
              <label>Поиск <input className="record-search" aria-label="Поиск записи" placeholder="Имя, ребёнок или телефон" value={search} maxLength={120} onChange={(e) => { setBookingPage(1); setSearch(e.target.value); }} /></label>
              {ADMIN_WORKSPACE && slug === "sparta" ? <BookingFilterSelect label="Тип записи" value={bookingKind} options={[
                { value: "all", label: "Все типы" }, { value: "trial", label: "Пробные" }, { value: "group", label: "Групповые" }, { value: "individual", label: "Индивидуальные" },
              ]} onChange={value => { setBookingPage(1); setBookingKind(value as typeof bookingKind); }} /> : <label>Тип записи <select value={bookingKind} onChange={(e) => { setBookingPage(1); setBookingKind(e.target.value as typeof bookingKind); }}>
                <option value="all">Все типы</option><option value="trial">Пробные</option><option value="group">Групповые</option><option value="individual">Индивидуальные</option>
              </select></label>}
              {ADMIN_WORKSPACE && slug === "sparta" ? <BookingFilterSelect label="Зал" value={gym} options={[
                { value: "all", label: "Все залы" }, { value: "unassigned", label: "Без зала" }, ...gyms.map(g => ({ value: g.address, label: g.address })),
              ]} onChange={value => { setBookingPage(1); setGym(value); }} /> : <label>Зал <select value={gym} onChange={(e) => { setBookingPage(1); setGym(e.target.value); }}>
                <option value="all">Все залы</option>
                <option value="unassigned">Без зала</option>
                {gyms.map((g) => (
                  <option key={g.id} value={g.address}>
                    {g.address}
                  </option>
                ))}
              </select></label>}
              <button type="button" className="admin-secondary" onClick={resetBookingFilters}>Сбросить фильтры</button>
              <details className="admin-extra-filters">
                <summary>Дополнительные фильтры{(bookingStart || bookingEnd || bookingCoach || (bookingView !== "actions" && needsTime) || (canManagePayments && bookingPayment !== "all")) && " · применены"}</summary>
                <div className="admin-filter-fields">
                  <label className="admin-booking-date-filter"><span>С</span><RumiDatePicker label="С" value={bookingStart} onChange={(date) => { setBookingPage(1); setBookingStart(date); }} /></label>
                  <label className="admin-booking-date-filter"><span>По</span><RumiDatePicker label="По" value={bookingEnd} onChange={(date) => { setBookingPage(1); setBookingEnd(date); }} /></label>
                  <label>Тренер <input type="search" value={bookingCoach} maxLength={120} onChange={(e) => { setBookingPage(1); setBookingCoach(e.target.value); }} /></label>
                  {bookingView !== "actions" && <label><input type="checkbox" checked={needsTime} onChange={(e) => { setBookingPage(1); setNeedsTime(e.target.checked); }} /> Нужно согласовать время</label>}
                  {canManagePayments && (ADMIN_WORKSPACE && slug === "sparta" ? <BookingFilterSelect label="Оплата" value={bookingPayment} options={[
                    { value: "all", label: "Все статусы оплаты" }, { value: "paid", label: "Подтверждена" }, { value: "pending", label: "Ожидает" }, { value: "none", label: "Счёт не выставлен" },
                  ]} onChange={value => { setBookingPage(1); setBookingPayment(value); }} /> : <label>Оплата <select value={bookingPayment} onChange={(e) => { setBookingPage(1); setBookingPayment(e.target.value); }}>
                    <option value="all">Все статусы оплаты</option><option value="paid">Подтверждена</option><option value="pending">Ожидает</option><option value="none">Счёт не выставлен</option>
                  </select></label>)}
                </div>
              </details>
            </div>
            <ReportLinks slug={slug} path="/manage/bookings" filters={bookingExport} />
            <ColumnOptions options={{ gym: "Направление и зал", date: "Дата и тренер" }} hidden={bookHidden} save={saveBookHidden} workspace={ADMIN_WORKSPACE && slug === "sparta"}/>
            {bookingView === "actions" && (ADMIN_WORKSPACE && slug === "sparta"
              ? <p className="admin-hint admin-booking-queue-hint">Новые заявки на этой странице сгруппированы по следующему действию.</p>
              : <p className="admin-hint">Новые заявки. Группы и разбивка показывают только текущую страницу очереди; используйте переход по страницам, чтобы просмотреть все заявки.</p>)}
            <div className="tbl admin-records admin-bookings" data-hide-second={bookHidden.includes("gym")} data-hide-third={bookHidden.includes("date")}>
              <div className="tr th">
                <span>{headingSort(false, "name", "ФИО")}{!(ADMIN_WORKSPACE && slug === "sparta") && headingSort(false, "phone", "Телефон")}</span>
                <span>{headingSort(false, "gym", "Зал")}</span>
                <span>{headingSort(false, "date", "Дата и время")}{headingSort(false, "coach", "Тренер")}</span>
                <span>{headingSort(false, "status", "Статус")}</span>
                <span>Действия</span>
              </div>
              {bookingListError && <p role="alert">{bookingListError}</p>}
              {!bookingResults && !bookingListError && <p role="status">Загружаем записи…</p>}
              {bookingResults?.total === 0 && <div className="empty">Нет записей по фильтру</div>}
              {(bookingView === "actions" ? actionQueue : bookingResults?.bookings ?? []).map((b, index) => (
                <Fragment key={b.id}>
                {bookingView === "actions" && index === 0 && queueNeedsTime.length > 0 && <div className="admin-booking-group-title">Назначить время <small>нет назначенного слота · текущая страница</small></div>}
                {bookingView === "actions" && index === queueNeedsTime.length && queueNeedsConfirmation.length > 0 && <div className="admin-booking-group-title">Подтвердить заявку <small>дата и время назначены · текущая страница</small></div>}
                {bookingView === "actions" && index === queueNeedsTime.length + queueNeedsConfirmation.length && queueIndividual.length > 0 && <div className="admin-booking-group-title">Индивидуально согласовать <small>для этих записей сохранён отдельный сценарий</small></div>}
                <div className="tr">
                  <span>
                    <b>{b.participant === "child" ? b.childName : b.name}</b>
                    {b.participant === "child" && <small>Заявка на ребёнка</small>}
                    {slug !== "sparta" && <><small>{b.participant === "child" ? `Родитель: ${b.name} · ` : ""}<a href={`tel:${b.phone.replace(/[^\d+]/g, "")}`}>{b.phone}</a></small>{b.childAge && <small>Возраст ребёнка: {b.childAge}</small>}{b.email && <small><a href={`mailto:${b.email}`}>{b.email}</a></small>}{b.experience && <small>{b.experience}</small>}</>}
                    {slug === "sparta" && <button type="button" className="admin-secondary admin-booking-detail-trigger" onClick={(event) => {
                      bookingDetailReturn.current = { element: event.currentTarget, top: window.scrollY };
                      bookingDetailFromList.current = true;
                      setSelectedBookingId(b.id);
                      if (ADMIN_WORKSPACE) {
                        const params = new URLSearchParams(location.search);
                        params.set("section", "bookings"); params.set("bookingDetail", b.id);
                        if (bookingView === "archive") params.set("bookingView", "archive");
                        else params.delete("bookingView");
                        history.pushState({ sportBookingFromList: true }, "", location.pathname + "?" + params);
                      }
                    }}>Открыть карточку</button>}
                  </span>
                  <span>
                    {b.kind ? `${b.plan?.id === "single-visit" ? "Разовое посещение" : b.kind} · ${b.discipline}` : b.discipline}{b.plan && <small>{b.plan.name} · {rub(b.plan.price)}</small>}
                    <small>{b.gym}</small>
                  </span>
                  <span>
                    {b.date ? fmtDate(b.date) : "Дата по согласованию"}
                    <small>{b.time && b.time !== "По согласованию" ? b.time : "Нужно согласовать время"}</small>
                    {b.coach && <small>{b.coach}</small>}
                  </span>
                  <span>
                    <i className={`st st-${b.status}`}>{b.status === "new" ? "Заявка отправлена" : b.status === "confirmed" ? "Подтверждена" : b.kind === "Пробное" && b.status === "came" ? "Посетил пробное" : STATUS[b.status]}</i>
                    {b.paymentStatus && <small>{b.paymentStatus === "paid" ? "Оплата подтверждена" : b.paymentStatus === "pending" ? "Оплата ожидается" : "Счёт не выставлен"}</small>}
                    {b.cancellationReason && <small>{b.cancellationReason}</small>}
                  </span>
                  <span className="acts">{bookingView !== "archive" && status !== "archived" && <>
                    {slug === "sparta" && canManageBookings && b.kind !== "individual" && (b.status === "new" || b.status === "confirmed") && !(b.date && b.time && b.time !== "По согласованию") && <button onClick={() => openBookingAssignment(b)}>Назначить время</button>}
                    {slug !== "sparta" && canManageBookings && b.kind !== "individual" && (b.status === "new" || b.status === "confirmed") && <button onClick={() => openBookingAssignment(b)}>{b.date && b.time && b.time !== "По согласованию" ? "Перенести" : "Назначить время"}</button>}
                    {b.date && b.time && b.time !== "По согласованию" && b.status === "new" && <button onClick={() => setB(b.id, "confirmed")}>Подтвердить заявку</button>}
                    {(trackAttendance || b.kind === "Пробное") && b.status === "confirmed" && <button onClick={() => setB(b.id, "came")}>{b.kind === "Пробное" ? "Посетил пробное" : "Пришёл"}</button>}
                    {b.status === "new" && (slug !== "sparta" || b.kind === "individual") && <button className="ghost" onClick={() => navigator.clipboard.writeText(b.date && b.time
                      ? `Здравствуйте! Вы записаны на ${b.kind?.toLowerCase() ?? ""} занятие клуба «${organization.name}» ${fmtDate(b.date)} в ${b.time}, зал: ${b.gym}. Подтвердите, пожалуйста, что сможете прийти.`
                      : `Здравствуйте! Мы получили вашу заявку на тренировку в клубе «${organization.name}». Давайте согласуем время занятия.`)}>Скопировать сообщение</button>}
                    {slug !== "sparta" && !b.hadVisit && b.status !== "came" && <>
                      {b.paymentStatus === "paid" && canConfirmPayments && <button className="ghost" onClick={async () => {
                        if (!window.confirm("Снять отметку об оплате? Деньги останутся у клуба.")) return;
                        try { await send(`/payments/${b.paymentId}/status`, "POST", new URLSearchParams({ status: "pending" })); setBookingRevision((value) => value + 1); refreshPayments((value) => value + 1); }
                        catch (error) { setActionError(error instanceof Error ? error.message : "Не удалось изменить оплату"); }
                      }}>Снять отметку об оплате</button>}
                      {canManageBookings && !b.paymentId && b.paymentStatus !== "paid" && <button className="ghost" onClick={async () => {
                        if (!window.confirm(`Переместить заявку в архив: ${b.childName || b.name}, ${b.discipline}?`)) return;
                        try { await sportRequest(slug, `/bookings/${b.id}`, { method: "DELETE" }); setBookings((rows) => rows.filter((row) => row.id !== b.id)); setBookingRevision((value) => value + 1); }
                        catch (error) { setActionError(error instanceof Error ? error.message : "Не удалось архивировать заявку"); }
                      }}>В архив</button>}
                    </>}
                    {slug !== "sparta" && (b.status === "new" || b.status === "confirmed") && <button className="ghost" onClick={() => {
                      const reason = window.prompt("Причина отмены (необязательно)");
                      if (reason !== null) void setB(b.id, "cancelled", reason.trim().slice(0, 255));
                    }}>Отменить</button>}
                  </>}</span>
                </div>
                </Fragment>
              ))}
            </div>
            {bookingResults && <AdminPagination page={bookingPage} total={bookingResults.total} onChange={setBookingPage} />}
            </section>
            {slug === "sparta" && selectedBookingId && (() => {
              const b = bookingResults?.bookings.find((row) => row.id === selectedBookingId) ?? directBooking;
              const hasAssignedSlot = Boolean(b?.date && b.time && b.time !== "По согласованию");
              const shouldAssignTime = Boolean(b && canManageBookings && b.kind !== "individual"
                && (b.status === "new" || b.status === "confirmed") && !hasAssignedSlot);
              const canConfirmBooking = Boolean(b && hasAssignedSlot && b.status === "new");
              const canMarkAttendance = Boolean(b && b.status === "confirmed" && (trackAttendance || b.kind === "Пробное"));
              const canCancelBooking = Boolean(b && (b.status === "new" || b.status === "confirmed"));
              const canArchiveBooking = Boolean(b && canManageBookings && !b.hadVisit && b.status !== "came"
                && !b.paymentId && b.paymentStatus !== "paid");
              const canRevertPayment = Boolean(b && !b.hadVisit && b.status !== "came"
                && b.paymentStatus === "paid" && canConfirmPayments);
              return <aside ref={bookingDetailPanel} tabIndex={-1} role={bookingMobileScreen ? "dialog" : "region"} aria-modal={bookingMobileScreen ? "true" : undefined} className="admin-booking-detail" aria-label="Карточка записи">
                <button type="button" className="admin-secondary" onClick={closeBookingDetail}>← К списку</button>
                {!b ? directBookingError ? <p role="alert">{directBookingError}</p> : <p role="status">Загружаем карточку…</p> : ADMIN_WORKSPACE ? <>
                  <h2>{b.participant === "child" ? b.childName : b.name}</h2>
                  <section className="admin-booking-detail-section"><h3>Контакты</h3>
                    <p><a href={`tel:${b.phone.replace(/[^\d+]/g, "")}`}>{b.phone}</a>{b.email && <> · <a href={`mailto:${b.email}`}>{b.email}</a></>}</p>
                    {b.participant === "child" && <p>Родитель: {b.name}{b.childAge ? ` · ${b.childAge} лет` : ""}</p>}
                  </section>
                  <section className="admin-booking-detail-section"><h3>Занятие</h3>
                    <p>{b.discipline} · {b.kind ?? "Запись"}{b.plan ? ` · ${b.plan.name} · ${rub(b.plan.price)}` : ""}</p>
                  </section>
                  <section className="admin-booking-detail-section"><h3>Дата и место</h3>
                    <p>{b.date ? fmtDate(b.date) : "Дата по согласованию"} · {b.time || "Время по согласованию"}</p><p>{b.gym || "Зал не выбран"}</p>
                  </section>
                  <section className="admin-booking-detail-section"><h3>Тренер</h3>
                    <p>{b.coach || "Тренер не назначен"}{b.experience ? ` · Опыт: ${b.experience}` : ""}</p>
                  </section>
                  {b.cancellationReason && <p className="admin-booking-cancellation-note"><strong>Причина отмены</strong><br/>{b.cancellationReason}</p>}
                  {bookingView !== "archive" && <div className="admin-booking-detail-actions">
                    {shouldAssignTime && <button type="button" className="btn btn-black booking-action-primary" onClick={() => openBookingAssignment(b)}>Назначить время</button>}
                    {!shouldAssignTime && canConfirmBooking && <button type="button" className="btn btn-black booking-action-primary" onClick={() => setB(b.id, "confirmed")}>Подтвердить заявку</button>}
                    {!shouldAssignTime && !canConfirmBooking && canMarkAttendance && <button type="button" className="btn btn-black booking-action-primary" onClick={() => setB(b.id, "came")}>{b.kind === "Пробное" ? "Посетил пробное" : "Пришёл"}</button>}
                    {(shouldAssignTime && canMarkAttendance
                      || canManageBookings && b.kind !== "individual" && (b.status === "new" || b.status === "confirmed") && hasAssignedSlot
                      || b.status === "new") && <div className="admin-booking-secondary-actions">
                      {shouldAssignTime && canMarkAttendance && <button type="button" className="admin-secondary" onClick={() => setB(b.id, "came")}>{b.kind === "Пробное" ? "Посетил пробное" : "Пришёл"}</button>}
                      {canManageBookings && b.kind !== "individual" && (b.status === "new" || b.status === "confirmed") && hasAssignedSlot && <button type="button" className="admin-secondary" onClick={() => openBookingAssignment(b)}>Перенести</button>}
                      {b.status === "new" && <button type="button" className="admin-secondary" onClick={() => navigator.clipboard.writeText(b.date && b.time ? `Здравствуйте! Вы записаны на ${b.kind?.toLowerCase() ?? ""} занятие клуба «${organization.name}» ${fmtDate(b.date)} в ${b.time}, зал: ${b.gym}. Подтвердите, пожалуйста, что сможете прийти.` : `Здравствуйте! Мы получили вашу заявку на тренировку в клубе «${organization.name}». Давайте согласуем время занятия.`)}>Скопировать сообщение</button>}
                    </div>}
                    {(canCancelBooking || canArchiveBooking || canRevertPayment) && <div className="admin-booking-danger-actions"><strong>Другие действия</strong>
                      {canCancelBooking && <button type="button" className="admin-secondary" onClick={() => { setCancellationReasonDraft(""); setCancelling(b); }}>Отменить заявку</button>}
                      {canArchiveBooking && <button type="button" className="admin-secondary" onClick={async () => {
                        if (!window.confirm(`Переместить заявку в архив: ${b.childName || b.name}, ${b.discipline}?`)) return;
                        try {
                          await sportRequest(slug, `/bookings/${b.id}`, { method: "DELETE" });
                          setSelectedBookingId(undefined); setBookingView("archive"); setBookingRevision((value) => value + 1);
                          const params = new URLSearchParams(location.search);
                          params.set("section", "bookings"); params.set("bookingView", "archive"); params.delete("bookingDetail");
                          history.replaceState(null, "", location.pathname + "?" + params);
                          bookingDetailFromList.current = false;
                        } catch (error) { setActionError(error instanceof Error ? error.message : "Не удалось архивировать заявку"); }
                      }}>В архив</button>}
                      {canRevertPayment && <button type="button" className="admin-secondary" onClick={async () => {
                        if (!window.confirm("Снять отметку об оплате? Деньги останутся у клуба.")) return;
                        try { await send(`/payments/${b.paymentId}/status`, "POST", new URLSearchParams({ status: "pending" })); setBookingRevision((value) => value + 1); refreshPayments((value) => value + 1); }
                        catch (error) { setActionError(error instanceof Error ? error.message : "Не удалось изменить оплату"); }
                      }}>Снять отметку об оплате</button>}
                    </div>}
                  </div>}
                </> : <>
                  <h2>{b.participant === "child" ? b.childName : b.name}</h2>
                  {b.participant === "child" && <p>Родитель: {b.name}{b.childAge ? ` · ${b.childAge} лет` : ""}</p>}
                  <p><a href={`tel:${b.phone.replace(/[^\d+]/g, "")}`}>{b.phone}</a>{b.email && <> · <a href={`mailto:${b.email}`}>{b.email}</a></>}</p>
                  <p>{b.discipline} · {b.kind ?? "Запись"}{b.plan ? ` · ${b.plan.name} · ${rub(b.plan.price)}` : ""}</p>
                  <p>{b.date ? fmtDate(b.date) : "Дата по согласованию"} · {b.time || "Время по согласованию"} · {b.gym || "Зал не выбран"}</p>
                  <p>{b.coach || "Тренер не назначен"}{b.experience ? ` · Опыт: ${b.experience}` : ""}</p>
                  {b.cancellationReason && <p>Причина отмены: {b.cancellationReason}</p>}
                  {bookingView !== "archive" && canManageBookings && b.kind !== "individual" && (b.status === "new" || b.status === "confirmed") && <button onClick={() => openBookingAssignment(b)}>{b.date && b.time && b.time !== "По согласованию" ? "Перенести" : "Назначить время"}</button>}
                  {bookingView !== "archive" && b.date && b.time && b.time !== "По согласованию" && b.status === "new" && <button onClick={() => setB(b.id, "confirmed")}>Подтвердить заявку</button>}
                  {bookingView !== "archive" && b.status === "confirmed" && (trackAttendance || (slug === "sparta" && b.kind === "Пробное")) && <button onClick={() => setB(b.id, "came")}>{b.kind === "Пробное" ? "Посетил пробное" : "Пришёл"}</button>}
                  {bookingView !== "archive" && b.status === "new" && <button className="ghost" onClick={() => navigator.clipboard.writeText(b.date && b.time ? `Здравствуйте! Вы записаны на ${b.kind?.toLowerCase() ?? ""} занятие клуба «${organization.name}» ${fmtDate(b.date)} в ${b.time}, зал: ${b.gym}. Подтвердите, пожалуйста, что сможете прийти.` : `Здравствуйте! Мы получили вашу заявку на тренировку в клубе «${organization.name}». Давайте согласуем время занятия.`)}>Скопировать сообщение</button>}
                  {bookingView !== "archive" && (b.status === "new" || b.status === "confirmed") && <button className="ghost" onClick={() => { setCancellationReasonDraft(""); setCancelling(b); }}>Отменить</button>}
                  {bookingView !== "archive" && !b.hadVisit && b.status !== "came" && b.paymentStatus === "paid" && canConfirmPayments && <button className="ghost" onClick={async () => {
                    if (!window.confirm("Снять отметку об оплате? Деньги останутся у клуба.")) return;
                    try { await send(`/payments/${b.paymentId}/status`, "POST", new URLSearchParams({ status: "pending" })); setBookingRevision((value) => value + 1); refreshPayments((value) => value + 1); }
                    catch (error) { setActionError(error instanceof Error ? error.message : "Не удалось изменить оплату"); }
                  }}>Снять отметку об оплате</button>}
                  {bookingView !== "archive" && canManageBookings && !b.hadVisit && b.status !== "came" && !b.paymentId && b.paymentStatus !== "paid" && <button className="ghost" onClick={async () => {
                    if (!window.confirm(`Переместить заявку в архив: ${b.childName || b.name}, ${b.discipline}?`)) return;
                    try {
                      await sportRequest(slug, `/bookings/${b.id}`, { method: "DELETE" });
                      setSelectedBookingId(undefined); setBookingView("archive"); setBookingRevision((value) => value + 1);
                      const params = new URLSearchParams(location.search);
                      params.set("section", "bookings"); params.set("bookingView", "archive"); params.delete("bookingDetail");
                      history.replaceState(null, "", location.pathname + "?" + params);
                      bookingDetailFromList.current = false;
                    } catch (error) { setActionError(error instanceof Error ? error.message : "Не удалось архивировать заявку"); }
                  }}>В архив</button>}
                </>}
              </aside>;
            })()}
          </>
        )}

        {tab === "payments" && canManagePayments && (
          <>
            {ADMIN_WORKSPACE && paymentEntryOpen && <header className="sport-payment-entry-header">
              <button type="button" className="admin-secondary" disabled={paymentBusy} onClick={finishPaymentEntry}>{selectedPaymentId ? "← К счёту" : "← К журналу"}</button>
              <h1 className="adm-h" ref={paymentEntryTitle} tabIndex={-1}>{linkPayment ? "Привязать к участнику" : "Выставить счёт"}</h1>
              {!linkPayment && (spartaPaymentsWorkspace ? <PaymentMonthPicker label="Месяц абонемента" value={payMonth} disabled={paymentBusy} onChange={setPaymentFilterMonth}/>
                : <label>Месяц абонемента<input type="month" value={payMonth} disabled={paymentBusy} onChange={(event) => {
                  const month = workspaceMonth(event.target.value);
                  if (month) { setPaymentPage(1); putPaymentMonth(month); }
                }} /></label>)}
            </header>}
            {ADMIN_WORKSPACE && paymentEntryOpen && paymentEntryForm}
            <div className="sport-payment-journal" hidden={ADMIN_WORKSPACE && paymentEntryOpen}
              data-inspector={ADMIN_WORKSPACE && Boolean(selectedPaymentId)}>
              <div className="sport-payment-summary">
                <header className="adm-top"><div><h1 className="adm-h" ref={paymentListTitle} tabIndex={-1}>Оплаты</h1>
                  {ADMIN_WORKSPACE && <p className="admin-hint">Счета и поступления клуба</p>}</div>
                  {ADMIN_WORKSPACE && canIssueMemberships && <button type="button" className="btn btn-black" onClick={event => beginPaymentEntry(event.currentTarget)}>Выставить счёт</button>}
                </header>
                {ADMIN_WORKSPACE && paymentSummary}
              </div>
              <section className="sport-payment-list" aria-label="Журнал оплат">
            {ADMIN_WORKSPACE ? <div className="sport-payment-primary-filters">
              {paymentMonthPicker}{paymentSearchField}
            </div> : paymentMonthPicker}
            {!ADMIN_WORKSPACE && paymentEntryForm}
                {!ADMIN_WORKSPACE && paymentSummary}
            <div className={ADMIN_WORKSPACE ? "sport-payment-status-filters" : "filters"}>
              <div className="seg">
                {(["all", "pending", "review", "paid", "outstanding", "received"] as const).map((s) => (
                  <button
                    key={s}
                    className={payFilter === s ? "on" : ""}
                    aria-pressed={payFilter === s}
                    onClick={() => { setPaymentPage(1); setPayFilter(s); }}
                  >
                    {{ all: "Все", paid: "Оплачено", review: `На проверке · ${journal?.summary.reviewCount ?? 0}`,
                      pending: "Ожидают оплаты", outstanding: "Все неоплаченные", received: "Поступления" }[s]}
                  </button>
                ))}
              </div>
              {!ADMIN_WORKSPACE && paymentSearchField}
              {ADMIN_WORKSPACE && <div className="sport-payment-mobile-sort">
                <label>Сортировка<select value={paySort.sort} onChange={(event) => {
                  setPaySort({ sort: event.target.value, descending: false }); setPaymentPage(1);
                }}>
                  {Object.entries({ default: "По умолчанию", name: "Клиент", month: "Месяц", purchase: "Покупка", gym: "Зал",
                    amount: "Сумма", method: "Способ", status: "Статус" }).map(([value, name]) =>
                    <option key={value} value={value}>{name}</option>)}
                </select></label>
                {paySort.sort !== "default" && <button type="button" className="admin-secondary"
                  onClick={() => { setPaySort({ ...paySort, descending: !paySort.descending }); setPaymentPage(1); }}>
                  {paySort.descending ? "По убыванию" : "По возрастанию"}
                </button>}
              </div>}
              {!ADMIN_WORKSPACE && paymentExtraFilters}
            </div>
            {payFilter === "review" && <p className="admin-hint">Показаны все необработанные оплаты, включая прошлые месяцы.</p>}
            {journalError && <p role="alert">{journalError}</p>}
            {!journal && !journalError && payMonth && <p role="status">Загружаем оплаты…</p>}
            {ADMIN_WORKSPACE ? <div className="sport-payment-tools">
              {paymentExtraFilters}{paymentReport}{paymentColumns}
            </div> : <>{paidMemberships}{paymentReport}{paymentColumns}</>}
            <div className="tbl admin-records admin-bookings" ref={paymentTable} data-hide-second={payHidden.includes("purchase")} data-hide-third={payHidden.includes("amount")}>
              <div className="tr th">
                <span>{headingSort(true, "name", "Клиент")}</span>
                <span>{headingSort(true, "month", "Месяц")}{headingSort(true, "purchase", "Покупка")}{headingSort(true, "gym", "Зал")}</span>
                <span>{headingSort(true, "amount", "Сумма")}{headingSort(true, "method", "Способ")}</span>
                <span>{headingSort(true, "status", "Статус")}</span>
                <span />
              </div>
              {journal?.payments.map((p) => ADMIN_WORKSPACE ? (
                <div className="tr sport-payment-row" key={p.id} data-selected={String(p.id) === selectedPaymentId} onClick={event => openPayment(p, event.detail > 0)}>
                  <span><button type="button" id={`sport-payment-${p.id}`} aria-pressed={String(p.id) === selectedPaymentId}
                    className="admin-text-button" onClick={(event) => { event.stopPropagation(); openPayment(p, event.detail > 0); }}>{p.participantName || p.name}</button>
                    <small>{p.orderNumber || p.plan}</small>
                  </span>
                  <span><b>{p.plan}</b><small>{p.month || p.date.slice(0, 7)}{p.gym && ` · ${p.gym}`}</small></span>
                  <span><b>{priceRub(p.amount)}</b>{p.method && <small>{p.method}</small>}</span>
                  <span><i className={p.status === "paid" ? "st st-came" : "st st-new"}>{paymentStatus(p)}</i></span>
                  <span aria-hidden="true">›</span>
                </div>
              ) : <div className="tr" key={p.id}>{paymentFacts(p)}{paymentActions(p)}</div>)}
              {journal?.total === 0 && <div className="empty">Нет оплат по выбранным фильтрам</div>}
            </div>
            {journal && <AdminPagination page={paymentPage} total={journal.total} onChange={setPaymentPage} />}
              </section>
              {ADMIN_WORKSPACE && selectedPaymentId && <aside className="sport-payment-inspector" aria-labelledby="sport-payment-inspector-title"
                onKeyDown={event => { if (event.key === "Escape") closePayment(); }}>
                <header>
                  <div><small>{paymentInInspector?.orderNumber ? `Заказ ${paymentInInspector.orderNumber}` : "Счёт"}</small>
                    <h2 id="sport-payment-inspector-title" ref={detailTitle} tabIndex={-1}>{paymentInInspector?.participantName || paymentInInspector?.name || "Карточка счёта"}</h2></div>
                  <button type="button" className="admin-secondary" onClick={closePayment}>← К журналу</button>
                </header>
                {actionError && <p role="alert">{actionError}</p>}
                {paymentInInspector ? <>
                  <div className="sport-payment-balance">
                    {paymentStatusBadge(paymentInInspector)}
                    <strong>{priceRub(paymentInInspector.amount)}</strong>
                    {paymentDue(paymentInInspector)}
                  </div>
                  <div className="sport-payment-facts">{paymentFacts(paymentInInspector, true)}</div>
                  {paymentActions(paymentInInspector)}
                </> : (detailError || journalError)
                  ? <p role="alert">{detailError || journalError}</p>
                  : <p role="status">{detailResolved || (openedFromList && journal) ? "Счёт не найден в журнале или недоступен." : "Загружаем счёт…"}</p>}
              </aside>}
            </div>
          </>
        )}
      </main>

      {assigningPayment && <AdminDialog title="Зал и тренер в оплате" busy={savingPaymentAssignment} onClose={() => setAssigningPayment(undefined)}>
        <p>{assigningPayment.name} · {assigningPayment.plan}</p>
        <p className="admin-hint">Привязка используется в журнале и отчётах. Сумма, статус оплаты и условия абонемента сохраняются.</p>
        <form className="admin-editor-grid" onSubmit={async (event) => {
          event.preventDefault();
          const fields = new FormData(event.currentTarget);
          setSavingPaymentAssignment(true);
          setPaymentAssignmentError("");
          try {
            await send(`/manage/payments/${encodeURIComponent(assigningPayment.id)}/assignment`, "PUT", {
              venue_id: Number(fields.get("venue_id")), coach_id: Number(fields.get("coach_id")),
            });
            refreshPayments((value) => value + 1);
            setAssigningPayment(undefined);
          } catch (error) {
            setPaymentAssignmentError(error instanceof Error ? error.message : "Не удалось сохранить привязку");
          } finally {
            setSavingPaymentAssignment(false);
          }
        }}>
          <label>Зал<select name="venue_id" required disabled={savingPaymentAssignment} defaultValue={assigningPayment.reportAssignment?.venueId ?? gyms.find((venue) => venue.address === assigningPayment.gym)?.id ?? ""}>
            <option value="">Выберите зал</option>{gyms.map((venue) => <option key={venue.id} value={venue.id}>{venue.address}</option>)}
          </select></label>
          <label>Тренер<select name="coach_id" required disabled={savingPaymentAssignment} defaultValue={assigningPayment.reportAssignment?.coachId ?? coaches.find((coach) => coach.name === assigningPayment.coach)?.id ?? ""}>
            <option value="">Выберите тренера</option>{coaches.map((coach) => <option key={coach.id} value={coach.id}>{coach.name}</option>)}
          </select></label>
          {paymentAssignmentError && <p className="admin-editor-wide" role="alert">{paymentAssignmentError}</p>}
          <button type="submit" className="btn btn-black" disabled={savingPaymentAssignment}>Сохранить</button>
        </form>
      </AdminDialog>}
      {adjustingPayment && <Modal centered className="payment-adjustment-modal" label="Скорректировать сумму" returnFocus={ADMIN_WORKSPACE ? detailTitle : undefined} onClose={() => {
        if (!adjustmentBusy) setAdjustingPayment(undefined);
      }}>
        <h2 className="m-title">Скорректировать сумму</h2>
        <p>{adjustingPayment.participantName || adjustingPayment.name} · {adjustingPayment.plan} · {adjustingPayment.month}</p>
        <p>Сейчас к оплате: <strong>{priceRub(adjustingPayment.amount)}</strong></p>
        <form className="form payment-adjustment-form" onSubmit={async (event) => {
          event.preventDefault();
          if (adjustmentBusy) return;
          const fields = new FormData(event.currentTarget);
          setAdjustmentBusy(true); setAdjustmentError("");
          try {
            await send(`/manage/payments/${encodeURIComponent(adjustingPayment.id)}/amount`, "PUT", {
              amount: String(fields.get("amount")), expected_amount: adjustingPayment.amount.toFixed(2),
              reason: String(fields.get("reason")).trim(), due_date: fields.get("due_date") || null,
            });
            refreshPayments((value) => value + 1);
            setAdjustingPayment(undefined);
          } catch (error) {
            setAdjustmentError(error instanceof Error ? error.message : "Не удалось изменить сумму");
            if (ADMIN_WORKSPACE && error instanceof SportRequestError && error.status === 409) {
              setAdjustmentConflict(true);
              refreshPayments(value => value + 1);
            }
          } finally { setAdjustmentBusy(false); }
        }}>
          <label>Новая сумма, ₽<input name="amount" type="number" step=".01" min=".01" max="999999999999.99"
            required defaultValue={adjustingPayment.amount} disabled={adjustmentBusy} /></label>
          <label>Причина (только для клуба)<input name="reason" maxLength={200} required disabled={adjustmentBusy}
            placeholder="Например, перерасчёт по договорённости" aria-describedby="payment-adjustment-reason-note" />
            <small id="payment-adjustment-reason-note">Не указывайте данные о здоровье.</small>
          </label>
          <PaymentDateField label="Оплатить до" name="due_date" value={adjustmentDueDate} onChange={setAdjustmentDueDate}
            min={current} max={adjustingPayment.validUntil || undefined} required={!!adjustingPayment.overdue} disabled={adjustmentBusy}/>
          <p>Родитель увидит новую сумму. Даты занятий и тариф не изменятся.</p>
          {adjustmentError && <p role="alert">{adjustmentError}</p>}
          {adjustmentConflict && <button type="button" className="admin-secondary wide" onClick={() => setAdjustingPayment(undefined)}>Вернуться к актуальному счёту</button>}
          <button type="submit" className="btn btn-red wide" disabled={adjustmentBusy || adjustmentConflict}>{adjustmentBusy ? "Сохраняем…" : "Сохранить сумму"}</button>
        </form>
      </Modal>}
      {confirmingPayment && <Modal centered className="payment-confirm-modal" label="Подтвердить оплату" returnFocus={ADMIN_WORKSPACE ? detailTitle : undefined} onClose={() => { if (!confirmationBusy) { setConfirmingPayment(undefined); setConfirmationMethod(""); } }}>
        <h2 className="m-title">Подтвердить оплату</h2>
        <p>{confirmingPayment.name} · {confirmingPayment.plan}</p>
        <p><strong>{rub(confirmingPayment.amount)}</strong>{confirmingPayment.orderNumber && ` · ${confirmingPayment.orderNumber}`}</p>
        <form className="form payment-confirm-form" onSubmit={markPaid}>
          <PaymentDateField label="Дата поступления" name="paid_on" value={confirmationPaidOn} onChange={setConfirmationPaidOn} required max={current} disabled={confirmationBusy}/>
          {spartaPaymentsWorkspace ? <PaymentFormSelect label="Способ оплаты" name="method" value={confirmationMethod} required disabled={confirmationBusy}
            options={[{ value: "", label: "Выберите способ" }, ...PAYMENT_METHOD_OPTIONS.map(option => ({ value: option.label, label: option.label }))]}
            onChange={setConfirmationMethod}/>
            : <label>Способ оплаты<select name="method" required defaultValue="" disabled={confirmationBusy}>
            <option value="">Выберите способ</option>
            {allowedPaymentMethods.map((code) => <option key={code} value={paymentMethodLabels[code]}>{paymentMethodLabels[code]}</option>)}
          </select></label>}
          {confirmationError && <p role="alert">{confirmationError}</p>}
          <button type="submit" className="btn btn-red wide" disabled={confirmationBusy}>{confirmationBusy ? "Подтверждаем…" : "Подтвердить поступление"}</button>
        </form>
      </Modal>}
      {assigning && <Modal centered workspaceScreen={slug === "sparta" && ADMIN_WORKSPACE} screenBackLabel="← К карточке" label="Назначить занятие" onClose={() => setAssigning(undefined)}>
        <h2 className="m-title">{slug === "sparta" && assigning.date && assigning.time && assigning.time !== "По согласованию" ? "Перенести запись" : slug === "sparta" ? "Назначить время" : "Назначить занятие"}</h2>
        <form className="form" onSubmit={async (event) => {
          event.preventDefault();
          if (!assignmentSlot || assignmentBusy) return;
          const [date, trainingId] = assignmentSlot.split("|");
          setAssignmentBusy(true);
          setAssignmentError("");
          try {
            await send(`/bookings/${assigning.id}/training`, "PUT", new URLSearchParams({
              booking_date: date, training_id: trainingId,
            }));
            setAssigning(undefined);
            if (slug === "sparta") setSelectedBookingId(assigning.id);
            setBookingRevision((value) => value + 1);
          } catch (error) {
            setAssignmentError(error instanceof Error ? error.message : "Не удалось назначить занятие");
          } finally {
            setAssignmentBusy(false);
          }
        }}>
          <label className="full">Занятие<select required value={assignmentSlot} onChange={(event) => setAssignmentSlot(event.target.value)}>
            <option value="">Выберите занятие</option>
            {slug === "sparta" && assigning.date && assigning.time && !assigning.sessionId && <optgroup label="Текущее время">
              <option value="" disabled>{fmtDate(assigning.date)} · {assigning.time} · {assigning.gym} · {assigning.coach} · слот не связан с расписанием</option>
            </optgroup>}
            {slug === "sparta" && assigning.date && assigning.sessionId && <optgroup label="Текущее время">
              <option value={`${assigning.date}|${assigning.sessionId}`}>{fmtDate(assigning.date)} · {assigning.time} · {assigning.gym} · {assigning.coach}</option>
            </optgroup>}
            {slug === "sparta" && Array.from(new Set(availableTrainingSlots(trainings, exceptions, assigning.kind).filter((item) => `${item.date}|${item.id}` !== `${assigning.date}|${assigning.sessionId}`).map((item) => item.date))).map((day) => <optgroup key={day} label={fmtDate(day)}>
              {availableTrainingSlots(trainings, exceptions, assigning.kind).filter((item) => item.date === day && `${item.date}|${item.id}` !== `${assigning.date}|${assigning.sessionId}`).map((item) =>
                <option key={`${item.date}|${item.id}`} value={`${item.date}|${item.id}`}>{item.time} · {item.gym} · {item.coach} · {item.discipline}</option>)}
            </optgroup>)}
            {slug !== "sparta" && upcomingSlots(trainings).filter((item) => exceptions[`${item.date}:${item.id}`] !== false).map((item) =>
              <option key={`${item.date}|${item.id}`} value={`${item.date}|${item.id}`}>{fmtDate(item.date)} · {item.time} · {item.discipline} · {item.gym} · {item.coach}</option>)}
          </select></label>
          {assignmentError && <p role="alert">{assignmentError}</p>}
          <button className="btn btn-black wide" disabled={assignmentBusy || !assignmentSlot}>{assignmentBusy ? "Сохраняем…" : slug === "sparta" ? "Сохранить" : "Назначить"}</button>
        </form>
      </Modal>}
      {cancelling && <Modal centered label="Отменить запись" onClose={() => { if (!cancellationBusy) setCancelling(undefined); }}>
        <h2 className="m-title">Отменить запись</h2>
        <p>{cancelling.participant === "child" ? cancelling.childName : cancelling.name} · {cancelling.discipline}</p>
        <form className="form" onSubmit={async (event) => {
          event.preventDefault();
          if (cancellationBusy) return;
          setCancellationBusy(true);
          const saved = await setB(cancelling.id, "cancelled", cancellationReasonDraft.trim().slice(0, 255));
          setCancellationBusy(false);
          if (saved) setCancelling(undefined);
        }}>
          <label>Причина отмены (необязательно)<textarea value={cancellationReasonDraft} maxLength={255} disabled={cancellationBusy} onChange={(event) => setCancellationReasonDraft(event.target.value)} /></label>
          {actionError && <p role="alert">{actionError}</p>}
          <button type="submit" className="btn btn-red wide" disabled={cancellationBusy}>{cancellationBusy ? "Отменяем…" : "Подтвердить отмену"}</button>
        </form>
      </Modal>}
      {adding && (
        <BookingModal
          initial={{}}
          staff
          agreements={agreements}
          centered
          workspaceScreen={slug === "sparta" && ADMIN_WORKSPACE}
          trainings={trainings}
          gyms={gyms}
          exceptions={exceptions}
          onClose={() => setAdding(false)}
          onComplete={(id) => {
            const nextView = bookingView === "archive" ? "actions" : bookingView;
            setBookingView(nextView);
            setSelectedBookingId(String(id));
            const params = new URLSearchParams(location.search);
            params.set("section", "bookings"); params.set("bookingDetail", String(id));
            if (nextView === "all") params.set("bookingView", "all");
            else params.delete("bookingView");
            if (ADMIN_WORKSPACE) {
              bookingDetailFromList.current = true;
              history.pushState({ sportBookingFromList: true }, "", location.pathname + "?" + params);
            }
            setAdding(false);
          }}
          onSubmit={async (b) => {
            const consentVersion = document.querySelector<HTMLMetaElement>('meta[name="consent-version"]')?.content ?? "";
            const result = await send<{ booking_id: number }>("/bookings", "POST", {
              name: b.name,
              phone: b.phone,
              email: b.email || null,
              experience: b.experience || null,
              kind: b.kind,
              request_key: b.requestKey,
              participant: b.participant,
              child_name: b.childName || null,
              child_age: b.participant === "child" ? Number(b.childAge) : null,
              training_id: b.sessionId || null,
              booking_date: b.date || null,
              gym: b.gym,
              discipline: b.discipline,
              pd_consent: b.pdConsent,
              consent_version: consentVersion,
              statement_consent: b.statementConsent,
              statement_version: b.statementVersion,
            });
            if (typeof result.booking_id !== "number") throw new Error("Сервер не подтвердил запись");
            setBookings((list) => [{ ...b, id: String(result.booking_id), status: "new" }, ...list]);
            setBookingRevision((value) => value + 1);
            return result.booking_id;
          }}
        />
      )}
    </div>
  );
}
