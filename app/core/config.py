# app/core/config.py
from pathlib import Path
from typing import List
from urllib.parse import quote

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Корень проекта (…/be) — чтобы пути к ключам и .env не зависели от cwd
BASE_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    PROJECT_NAME: str = "Beauty Platform"
    VERSION: str = "0.1.0"
    API_V1_STR: str = "/api/v1"

    # Окружение: development | production. Влияет на флаги cookie, HSTS и т.п.
    ENVIRONMENT: str = "development"

    # Часовой пояс продукта по умолчанию: запуск — Сибирь (решение Артёма
    # 19.07.2026). Дефолт для зоны новых салонов и всех сравнений «который
    # час»; контейнеры приложения живут в этой же зоне (TZ в compose).
    # Хост и Postgres остаются в UTC — timestamptz-метки от этого не зависят.
    DEFAULT_TIMEZONE: str = "Asia/Novosibirsk"

    # --- Мониторинг и логи (блок 05) ---
    # Трекинг ошибок: GlitchTip (self-host, Sentry-совместим) или Sentry.
    # DSN пуст → SDK не инициализируется (no-op, поведение не меняется).
    SENTRY_DSN: str = ""
    SENTRY_TRACES_SAMPLE_RATE: float = 0.0  # perf-трейсинг выключен по умолчанию
    # Формат логов: text (дефолт, читаемо в dev) | json (одна строка на событие).
    LOG_FORMAT: str = "text"
    LOG_LEVEL: str = "INFO"


    # --- Аутентификация (JWT RS256, асимметричная подпись) ---
    ALGORITHM: str = "RS256"
    # Пути к PEM-ключам. Приватным подписываем, публичным проверяем.
    # Генерация: python -m app.scripts.gen_keys  (см. README)
    JWT_PRIVATE_KEY_PATH: str = str(BASE_DIR / "keys" / "jwt_private.pem")
    JWT_PUBLIC_KEY_PATH: str = str(BASE_DIR / "keys" / "jwt_public.pem")
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60  # короткий access-токен (был 24ч)

    # Секрет для подписи CSRF-токенов и прочих HMAC. ОБЯЗАТЕЛЕН из окружения.
    SECRET_KEY: str

    # --- Cookie ---
    # В проде обязательно True (cookie только по HTTPS).
    COOKIE_SECURE: bool = False

    # --- CORS ---
    # Явный список разрешённых origin'ов (FastAPI не закрывает это по умолчанию).
    CORS_ORIGINS: List[str] = ["http://localhost:8000"]

    # --- Redis (rate limiting, блокировка по аккаунту) ---
    REDIS_URL: str = "redis://localhost:6379/0"

    # --- База данных ---
    POSTGRES_USER: str = "beauty_user"
    POSTGRES_PASSWORD: str  # ОБЯЗАТЕЛЕН из окружения, без дефолта в коде

    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: str = "5432"
    POSTGRES_DB: str = "beauty_platform"
    # TLS для коннекта к БД. Пусто = как раньше (без SSL: локальные контейнеры,
    # тесты). На проде managed-БД в другом ДЦ (трафик по публичному интернету) —
    # ставим "require" (шифрование, без проверки сертификата, как libpq). Другие
    # значения asyncpg: disable/allow/prefer/require/verify-ca/verify-full.
    POSTGRES_SSLMODE: str = ""

    # SQL-эхо в логи. В проде ДОЛЖНО быть False (иначе параметры запросов утекают).
    SQL_ECHO: bool = False

    # --- OTP (подтверждение телефона при регистрации) ---
    # Код и его состояние живут только в Redis (TTL) — своей БД не нужно.
    OTP_METHOD: str = "flash_call"  # голосовой звонок с кодом или sms
    OTP_LENGTH: int = 4
    OTP_TTL_MINUTES: int = 5
    MAX_VERIFY_ATTEMPTS: int = 3

    # Провайдер отправки: mock (код никуда не уходит, виден в dev_code ответа
    # и в логах) или live (SMSC.ru, резерв SMS.ru — см. app/services/sms_provider.py).
    SMS_MODE: str = "mock"
    SMSC_LOGIN: str = ""
    SMSC_PASSWORD: str = ""
    SMSC_SENDER_ID: str = ""
    SMSRU_API_ID: str = ""

    # --- Подтверждение телефона через Telegram-бота (блок 18) ---
    # Бесплатная альтернатива СМС: бот просит «Поделиться контактом», номер
    # отдаёт сам Telegram (он его верифицировал при регистрации аккаунта).
    # Токен бота — секрет, только из окружения. Username — без @, нужен для
    # deep link вида https://t.me/<username>?start=<request_id>.
    TG_VERIFY_ENABLED: bool = False
    TG_BOT_TOKEN: str = ""
    TG_BOT_USERNAME: str = ""
    # Прокси для ВСЕГО трафика к api.telegram.org: и опроса ботом, и отправки
    # уведомлений из воркера. С сентября 2026 хостинг не пропускает TCP до
    # Телеграма (ping проходит, соединение на 443 и 80 дропается), и бот
    # умирает в бесконечных ретраях. Пусто = ходим напрямую.
    # Формат: http://логин:пароль@хост:порт
    TG_PROXY_URL: str = ""

    # Публичный базовый URL сайта — для абсолютных ссылок из фоновых задач без
    # HTTP-контекста (напр. ежедневная рассылка вечерних окон). На стейдже
    # переопределяется через окружение.
    BEAUTY_HOST: str = ""
    SPORT_HOST: str = ""
    SPORT_MAINTENANCE_ENABLED: bool = False
    PUBLIC_BASE_URL: str = "https://rrumi.ru"

    # --- Пилот внешних карточек (доступ и показ выключены по умолчанию) ---
    EXTERNAL_CATALOG_ENABLED: bool = False
    EXTERNAL_CATALOG_ALLOW_REAL: bool = False
    EXTERNAL_CATALOG_IMPORT_KEY: str = ""
    EXTERNAL_CATALOG_VK_TOKEN: str = ""
    EXTERNAL_CATALOG_VK_WALL_TOKEN: str = ""
    # Отдельные привязки Telegram ID → Rumi user ID, без общих аккаунтов.
    EXTERNAL_CATALOG_MODERATORS: dict[int, int] = {}
    EXTERNAL_CATALOG_REVIEW_OPERATORS: dict[int, int] = {}
    EXTERNAL_CATALOG_BOT_TOKEN: str = ""
    EXTERNAL_CATALOG_SIGNING_KEY: str = ""  # отдельный ключ ссылок для поллера витрины
    EXTERNAL_CATALOG_DIGEST_HOUR: int = 9
    EXTERNAL_CATALOG_TRAINING_STAGE: bool = False
    EXTERNAL_CATALOG_TRAINING_UNTIL: str = ""

    # --- Яндекс.Метрика ---
    # Номер счётчика из кабинета metrika.yandex.ru. Пусто = счётчика на сайте
    # нет вообще: ни тега, ни расширенного CSP. Даже с номером счётчик грузится
    # только после явного согласия на аналитические cookie (п. 2.3 Политики
    # cookie), поэтому одной этой переменной для сбора статистики мало.
    YANDEX_METRIKA_ID: str = ""

    # --- Подтверждение через MAX-бота (блок 18, этап 2) ---
    # Механика зеркальна Telegram: кнопка request_contact, номер отдаёт
    # платформа. Токен — из кабинета dev.max.ru, username — без @.
    MAX_VERIFY_ENABLED: bool = False
    # Вход на сайт включается отдельно после согласования сценария с MAX.
    MAX_LOGIN_ENABLED: bool = False
    MAX_BOT_TOKEN: str = ""
    MAX_BOT_USERNAME: str = ""
    # Уведомления о записях в Telegram (клиенту/мастеру/бизнесу через того же
    # бота + ARQ). Требует TG_BOT_TOKEN; получают только привязавшие Telegram.
    TG_NOTIFY_ENABLED: bool = False
    # Карточка записи виджетом (Bot API 10.4, решение 0021) — только у этих
    # chat_id, через запятую. Пусто — виджета нет ни у кого: клиенты без
    # поддержки показывают такое сообщение неподдерживаемым вложением.
    TG_WIDGET_CHAT_IDS: str = ""

    # Каталог загруженных изображений — локальное хранилище (fallback, когда
    # S3 не задан: тесты/локалка). В docker — volume. При заданном S3-бакете
    # фото уходят в S3 (см. ниже + app/services/uploads.py).
    UPLOADS_DIR: str = "uploads"

    # --- S3 (Timeweb Object Storage, эндпоинт s3.twcstorage.ru) ---
    # Ключи/эндпоинт общие для приватного бакета бэкапов (backup_to_s3.sh
    # читает S3_* из .env сам) и публичного бакета фото (нужны приложению как
    # settings — заливка фото в uploads.py).
    S3_ENDPOINT: str = ""
    S3_ACCESS_KEY: str = ""
    S3_SECRET_KEY: str = ""
    # Публичный бакет фото. Задан S3_MEDIA_BUCKET → загрузки идут в S3 (в БД
    # публичный URL); пусто → локальный UPLOADS_DIR (тесты/локалка).
    S3_MEDIA_BUCKET: str = ""
    S3_MEDIA_PREFIX: str = ""       # prod / staging — изоляция окружений в одном бакете
    S3_PUBLIC_URL_BASE: str = ""    # база публичного URL, напр. https://<bucket>.s3.twcstorage.ru

    # --- Почта @rrumi.ru (SMTP Beget — домен куплен там, ящики бесплатные) ---
    # EMAIL_MODE=mock — письма в лог (dev/до кредов), live — реальная отправка.
    # Ящики созданы в панели Beget (домен куплен там).
    EMAIL_MODE: str = "mock"
    SMTP_HOST: str = "smtp.beget.com"
    SMTP_PORT: int = 465
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    EMAIL_FROM: str = "noreply@rrumi.ru"
    EMAIL_FROM_NAME: str = "Руми"
    # Ящик для алертов платформенным админам (новые заявки/жалобы и т.п.).
    # Аккаунт ответственного за подтверждение индивидуальных заказов.
    BUSINESS_ORDER_OPERATOR_ID: int = 0
    ADMIN_ALERT_EMAIL: str = "hello@rrumi.ru"

    # --- Вход через Яндекс (OAuth, стало возможно с доменом rrumi.ru) ---
    # Приложение регистрируется на oauth.yandex.ru (физлицо, без ООО).
    # Scope login:default_phone даёт ПРОВЕРЕННЫЙ Яндексом номер — вход
    # одновременно закрывает подтверждение телефона (третий канал после TG).
    YANDEX_OAUTH_ENABLED: bool = False
    YANDEX_CLIENT_ID: str = ""
    YANDEX_CLIENT_SECRET: str = ""

    # --- Вход через VK ID (OAuth 2.1 + PKCE; стало возможно с доменом + ООО) ---
    # Приложение регистрируется на id.vk.ru (нужна организация/ИНН). Публичный
    # клиент — секрет не нужен, безопасность даёт PKCE (code_verifier). Скоуп
    # phone отдаёт ПРОВЕРЕННЫЙ VK номер — вход = ещё один канал подтверждения
    # телефона (наша телефон-центричная модель). redirect_uri в кабинете VK:
    # https://rrumi.ru/api/v1/auth/vk/callback (+ staging-URI).
    # Включено дефолтом для теста на стейдже (client_id VK-приложения — публичный,
    # не секрет; секрета нет — PKCE). На проде при желании придержать: задать
    # VK_OAUTH_ENABLED=false в прод-.env до одобрения доступа к номеру телефона.
    VK_OAUTH_ENABLED: bool = True
    VK_CLIENT_ID: str = "54721847"

    # --- ВК-боты сообществ (Bots Long Poll API) ---
    # Сообществ два (решение 0013): старое стало БИЗНЕСОВЫМ и осталось на прежних
    # переменных VK_BOT_TOKEN/VK_GROUP_ID, новое — КЛИЕНТСКОЕ, VK_CLIENTS_*.
    # (VK_CLIENT_ID выше — другое: это приложение для входа через VK ID.)
    # Ключи с правами messages + manage (+ photos, docs) — только в .env на
    # сервере. У прода и стейджа РАЗНЫЕ сообщества: два процесса на одном Long
    # Poll отнимают друг у друга сообщения. Без ключа бот спит.
    VK_BOT_TOKEN: str = ""
    VK_GROUP_ID: int = 0
    # Короткий адрес сообщества для ссылок vk.me/<адрес>. Пусто — club<ID>.
    VK_GROUP_SCREEN_NAME: str = ""
    VK_CLIENTS_BOT_TOKEN: str = ""
    VK_CLIENTS_GROUP_ID: int = 0
    VK_CLIENTS_GROUP_SCREEN_NAME: str = ""
    # Чьё сообщество обслуживает ЭТОТ процесс бота: client или business.
    # Процессов два, образ и команда одни — различаются только окружением.
    VK_BOT_ROLE: str = "business"

    @staticmethod
    def _vk_address(group_id: int, screen_name: str) -> str:
        if not group_id:
            return ""
        return (screen_name or "").strip().lstrip("@") or f"club{group_id}"

    @property
    def vk_bot_address(self) -> str:
        """Адрес БИЗНЕСОВОГО сообщества для vk.me-ссылок или пустая строка."""
        return self._vk_address(self.VK_GROUP_ID, self.VK_GROUP_SCREEN_NAME)

    @property
    def vk_clients_bot_address(self) -> str:
        """Адрес КЛИЕНТСКОГО сообщества для vk.me-ссылок или пустая строка."""
        return self._vk_address(self.VK_CLIENTS_GROUP_ID, self.VK_CLIENTS_GROUP_SCREEN_NAME)

    @property
    def vk_link_address(self) -> str:
        """Куда звать «подключить ВКонтакте» с сайта: в клиентское сообщество,
        а пока его нет — в бизнесовое. Клиентов больше, а привязку ко второму
        сообществу человек получит сам, когда ему напишет (решение 0013, п. 5)."""
        return self.vk_clients_bot_address or self.vk_bot_address

    # --- Яндекс Карты (подсказки адреса + геокодирование) ---
    # Один ключ типа «JavaScript API и HTTP Геокодер» из developer.tech.yandex.ru
    # закрывает и подсказки/карту на фронте, и серверный геокодер (бэкфилл
    # старых салонов). Пусто (дефолт, локальная разработка/тесты без ключа) —
    # виджет подсказок и карта не подключаются, поля адреса остаются обычным
    # текстом, координаты не обязательны (старое поведение, дефолтные
    # координаты) — иначе без ключа было бы невозможно создать салон локально
    # или прогнать тесты. Как только ключ задан, форма требует выбрать адрес
    # из подсказок и не даёт сохранить без точных координат (см. business.py).
    YANDEX_MAPS_API_KEY: str = ""

    # Временный рубильник: пока нет официального подключения SMS-провайдера,
    # OTP_ENABLED=false пропускает реальную отправку/проверку кода (otp.py
    # возвращает фиктивный request_id и считает любой код верным).
    OTP_ENABLED: bool = True

    # --- Оплата бизнес-подписок (Т-Касса / Т-Бизнес) ---
    # TerminalKey и Password — из личного кабинета Т-Кассы (раздел с
    # терминалом, оба секретны — Password участвует в подписи каждого
    # запроса и вебхука, см. app/services/tkassa.py). Там же нужно прописать
    # адрес уведомлений PUBLIC_BASE_URL + /api/v1/payments/tkassa/notify и,
    # отдельным обращением в поддержку, включить метод Charge (для
    # автопродления) — по умолчанию он заблокирован.
    TKASSA_ENABLED: bool = False
    TKASSA_TERMINAL_KEY: str = ""
    TKASSA_PASSWORD: str = ""
    # --- Фискализация (54-ФЗ) ---
    # В Init уходит блок Receipt, касса пробивает чек через ОФД и сама шлёт
    # его плательщику. Значения — под ООО «РУМИ» на УСН «доходы» без НДС;
    # при смене СНО правится здесь, а не по коду.
    # ВАЖНО: чтобы это работало, к терминалу в кабинете Т-Кассы должна быть
    # подключена касса и указан ОФД — иначе Init начнёт отвечать ошибкой.
    RECEIPT_TAXATION: str = "usn_income"
    RECEIPT_TAX: str = "none"

    # Выключенный OTP в production = регистрация без подтверждения телефона.
    # Чтобы рубильник не дожил до релиза незамеченным, в production такое
    # состояние надо подтверждать явно вторым флагом — иначе приложение
    # не стартует (та же логика, что принудительный COOKIE_SECURE).
    OTP_DISABLED_ACK: bool = False

    @field_validator("EXTERNAL_CATALOG_MODERATORS")
    @classmethod
    def _distinct_catalog_moderators(cls, value: dict[int, int]) -> dict[int, int]:
        if any(chat < 1 or user < 1 for chat, user in value.items()) or len(set(value.values())) != len(value):
            raise ValueError("У каждого модератора должен быть отдельный аккаунт Руми")
        return value

    @model_validator(mode="after")
    def _otp_guard_in_prod(self) -> "Settings":
        # model_validator (не field_validator): должен срабатывать и на дефолтах
        if (
            self.ENVIRONMENT == "production"
            and not self.OTP_ENABLED
            and not self.OTP_DISABLED_ACK
        ):
            raise ValueError(
                "OTP_ENABLED=false в production: любой код подтверждения будет "
                "принят. Если это осознанно (SMS-провайдер ещё не подключён), "
                "задайте OTP_DISABLED_ACK=true; иначе включите OTP_ENABLED."
            )
        if (
            self.ENVIRONMENT == "production"
            and self.OTP_ENABLED
            and self.SMS_MODE == "mock"
            and not (self.TG_VERIFY_ENABLED or self.MAX_VERIFY_ENABLED)
        ):
            raise ValueError(
                "OTP включён в production, но нет ни одного живого канала "
                "подтверждения: SMS_MODE=mock (коды не уходят на телефон, "
                "а dev_code превращает проверку в бутафорию), Telegram и MAX "
                "выключены. Настройте SMS_MODE=live с кредами SMSC и/или "
                "TG_VERIFY_ENABLED/MAX_VERIFY_ENABLED=true, либо отключите "
                "OTP осознанно (OTP_ENABLED=false + OTP_DISABLED_ACK=true)."
            )
        if self.TG_VERIFY_ENABLED and not (self.TG_BOT_TOKEN and self.TG_BOT_USERNAME):
            raise ValueError(
                "TG_VERIFY_ENABLED=true, но не заданы TG_BOT_TOKEN/TG_BOT_USERNAME — "
                "кнопка на странице вела бы в никуда. Заполните оба или выключите флаг."
            )
        if self.MAX_VERIFY_ENABLED and not (self.MAX_BOT_TOKEN and self.MAX_BOT_USERNAME):
            raise ValueError(
                "MAX_VERIFY_ENABLED=true, но не заданы MAX_BOT_TOKEN/MAX_BOT_USERNAME — "
                "кнопка на странице вела бы в никуда. Заполните оба или выключите флаг."
            )
        if self.TKASSA_ENABLED and not (self.TKASSA_TERMINAL_KEY and self.TKASSA_PASSWORD):
            raise ValueError(
                "TKASSA_ENABLED=true, но не заданы TKASSA_TERMINAL_KEY/TKASSA_PASSWORD — "
                "оплата тарифов не сможет ни создать платёж, ни проверить подпись "
                "вебхука. Заполните оба или выключите флаг."
            )
        return self

    @field_validator("COOKIE_SECURE")
    @classmethod
    def _force_secure_in_prod(cls, v: bool, info) -> bool:
        # Подстраховка: в production cookie всегда secure.
        if info.data.get("ENVIRONMENT") == "production":
            return True
        return v

    @property
    def tg_proxy(self) -> str | None:
        """Единственное место, где решается «через прокси или напрямую».

        Нужен и опросу бота (aiogram), и отправке уведомлений (httpx мимо
        aiogram). Разъедутся эти два места — получим живого бота, который
        молчит, и искать причину будем долго.
        """
        return self.TG_PROXY_URL.strip() or None

    @property
    def tg_widget_chat_ids(self) -> set[int]:
        """chat_id, которым карточка записи уходит виджетом.

        Строка приходит из .env, и опечатка в ней не должна ронять отправку
        напоминаний всем: мусорные элементы пропускаем, а не бросаем.
        """
        ids: set[int] = set()
        for part in self.TG_WIDGET_CHAT_IDS.split(","):
            try:
                ids.add(int(part.strip()))
            except ValueError:
                continue
        return ids

    @property
    def DATABASE_URL(self) -> str:
        """Строка подключения для asyncpg."""
        # Логин/пароль экранируем: спецсимволы в пароле managed-БД (#, &, { …)
        # иначе ломают разбор URL — например, # обрезает строку как фрагмент.
        return (
            f"postgresql+asyncpg://{quote(self.POSTGRES_USER, safe='')}:{quote(self.POSTGRES_PASSWORD, safe='')}"
            f"@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
        )

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )


settings = Settings()

