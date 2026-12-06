# RUNBOOK — сервер Timeweb (prod + staging)

Схема: один сервер, три compose-проекта — `rumi-prod` (app+arq+redis, БД = managed PostgreSQL Timeweb), `rumi-staging` (то же + свой контейнер Postgres) и `rumi-edge` (один Caddy на 80/443, проксирует оба стека через внешнюю docker-сеть `edge`; staging закрыт basic_auth).

Адреса до появления домена: прод — `https://<IP сервера>` (самоподписанный сертификат), staging — `https://staging.201-24-60-247.sslip.io` (sslip.io = wildcard-DNS, имя публично резолвится в IP; выдуманные хосты типа `.test` не работают у провайдеров с DPI — режут TLS по SNI несуществующих имён). С реальным доменом staging переезжает на `staging.<домен>` (см. §3).

## 1. Первый запуск (один раз)

```bash
# --- под root ---
bash server/bootstrap.sh 'ssh-ed25519 AAAA... artem-rumi-deploy'
# НЕ закрывая сессию, из второго терминала проверить: ssh deploy@<host>

# --- дальше под deploy ---
cd /opt/rumi && git clone https://github.com/YatchenkoArD/be.git && cd be
```

### Секреты (блок 03 — старые скомпрометированы публичной git-историей!)
```bash
cp .env.example .env && cp .env.staging.example .env.staging
chmod 600 .env .env.staging
# в .env:  новый SECRET_KEY (openssl rand -hex 32), креды managed-БД из панели
#          Timeweb, DOMAIN (до домена — IP сервера), STAGING_BASIC_AUTH_HASH
#          (docker run --rm caddy:2-alpine caddy hash-password --plaintext '...';
#           в хеше КАЖДЫЙ $ удвоить до $$ — compose интерполирует $ в .env)
# в .env.staging:  свой SECRET_KEY и пароль БД (НЕ прод-значения)
# пароль managed-БД сменить в панели Timeweb (ротация)

# RS256-ключи: прод и staging — РАЗНЫЕ пары.
# ВАЖНО: контейнер работает под пользователем app (uid 999) — после генерации
# отдать ключи ему, иначе 500 при выпуске JWT (PermissionError):
#   docker run --rm -u 0 -v /opt/rumi/be/keys:/k rumi-app:prod sh -c 'chown -R 999 /k && chmod 600 /k/*.pem'
#   (то же для keys-staging с образом rumi-app:staging)
python3 -m venv /tmp/genkeys && /tmp/genkeys/bin/pip install cryptography
SECRET_KEY=x POSTGRES_PASSWORD=x /tmp/genkeys/bin/python -m app.scripts.gen_keys   # → ./keys (прод)
mkdir keys-staging && mv keys/jwt_*.pem keys-staging/ && \
SECRET_KEY=x POSTGRES_PASSWORD=x /tmp/genkeys/bin/python -m app.scripts.gen_keys   # → ./keys ещё раз
```

### Первые миграции (блок 04)
Живая БД создавалась через `Base.metadata.create_all` — Alembic в ней не инициализирован. Если разворачиваем **существующую** прод-БД, сначала проверьте, что схема содержит все поля текущей модели, и только затем один раз выполните:
```bash
docker compose -p rumi-prod -f docker-compose.prod.yml run --rm app alembic stamp head
```
Нельзя использовать `stamp head`, если в базе отсутствуют новые поля: эта команда только записывает номер ревизии и не меняет таблицы. Для базы, на которой уже был выполнен такой stamp до миграции диапазона цен, восстановите поле и повторите деплой:
```bash
docker compose -p rumi-prod -f docker-compose.prod.yml exec -T db \
  sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -c "ALTER TABLE services ADD COLUMN IF NOT EXISTS price_max INTEGER"'
```
После этого создание услуг с фиксированной ценой и диапазоном использует актуальную схему. Для **чистой** БД ничего не нужно — `deploy.sh` сам прогонит `alembic upgrade head`.

### Запуск
```bash
./deploy.sh staging     # использует существующий PostgreSQL и создаёт резервную копию
# docker compose -p rumi-staging -f docker-compose.staging.yml --env-file .env.staging \
#     run --rm app python -m app.scripts.seed_data
./deploy.sh prod
```

Staging использует внешний Docker-том `rumi-staging_pgdata_staging`. При отсутствии тома,
контейнера PostgreSQL или таблицы записей выкладка остановится. При восстановлении
сначала подключите существующий том к контейнеру `rumi-staging-db` и проверьте его данные.
Перед каждой выкладкой проверенный дамп сохраняется в `~/.rumi-staging-backups`.
При первой выкладке защиты со старого серверного скрипта миграции могут остановиться
с сообщением о недостающем бэкапе. Повторный запуск использует новый скрипт из staging.

### Бэкапы (блок 04)
```bash
crontab -e   # под deploy:
0 3 * * * cd /opt/rumi/be && ./backup_to_s3.sh >> /var/log/db_backup.log 2>&1
```
S3-переменные — в `.env` (панель Timeweb → S3 VK Cloud). **Проверить restore**: скачать дамп, развернуть в staging-Postgres, убедиться, что приложение живо, — бэкап без проверенного restore не считается.

### Автодеплой из GitHub (канонический репозиторий — KISLAARR/be)
Модель веток: **`staging` → staging** (deploy-staging.yml), **`main` → прод**
(deploy-prod.yml; можно запустить и руками из вкладки Actions). `deploy.sh`
сам чекаутит нужную ветку — общий чекаут на сервере руками не переключать.

Secrets (Settings → Secrets → Actions, нужна роль Admin): `DEPLOY_HOST`,
`DEPLOY_USER=deploy`, `DEPLOY_SSH_KEY` (ключ staging), `DEPLOY_PROD_SSH_KEY`
(ОТДЕЛЬНЫЙ ключ прода). Оба ключа на сервере ограничены форс-командами:
каждый умеет запустить только свой deploy.sh, ни shell, ни чужой стек.

**Обязательное условие для прод-автодеплоя**: branch protection на `main`
(и желательно `staging`) — изменения только через одобренный PR. Иначе
прод катит любой, у кого есть право пуша в репозиторий.

## 2. Обычная работа

| Действие | Команда |
| --- | --- |
| Деплой прод | пуш/merge в `main` (или Actions → deploy-prod → Run); руками: `./deploy.sh prod` |
| Деплой staging руками | `./deploy.sh staging` |
| Откат | `docker tag rumi-app:prod-prev rumi-app:prod && ./deploy.sh prod --no-pull --no-build` |
| Логи | `docker logs -f rumi-prod-app` (или `-staging-`, `rumi-edge-caddy`) |
| Статус | `docker compose -p rumi-prod -f docker-compose.prod.yml ps` |
| Здоровье воркера | `docker exec rumi-prod-arq arq --check app.core.worker.WorkerSettings` |

## 3. Когда появится домен

1. DNS: A-записи `домен` и `staging.домен` → IP сервера.
2. В `.env`: `DOMAIN=домен`, `STAGING_DOMAIN=staging.домен`, `PROD_TLS=<email>` и `STAGING_TLS=<email>` (включают Let's Encrypt; без них остаётся самоподписанный — на IP-адресах LE не работает вовсе).
3. `docker compose -p rumi-edge -f docker-compose.edge.yml up -d --force-recreate` — Caddy сам получит сертификаты Let's Encrypt.

## 4. Когда юристы подключат SMSC (OTP)

В `.env` и `.env.staging`: `OTP_ENABLED=true`, `SMS_MODE=live`, `SMSC_LOGIN/PASSWORD/SENDER_ID`, убрать `OTP_DISABLED_ACK`. Перезапустить стеки.

## 5. Блок 05 — мониторинг и логи

Приложение уже инструментировано: при заданном `SENTRY_DSN` шлёт ошибки в GlitchTip/Sentry, без него — no-op. Логи в проде/стейдже — JSON в stdout (`LOG_FORMAT=json` в compose), ротация docker-драйвером (10 МБ × 3). Телефоны в телеметрии/логах маскируются (152-ФЗ).

**5.1 Поднять GlitchTip (self-host).** Решить, тянет ли VPS ещё один стек (Django web+worker + свои postgres+redis) — на 4 ГБ рядом с prod+staging+edge может быть тесно; альтернатива — отдельный маленький VPS.
```bash
cp .env.glitchtip.example .env.glitchtip && chmod 600 .env.glitchtip
# заполнить GLITCHTIP_SECRET_KEY (openssl rand -hex 32), GLITCHTIP_DB_PASSWORD,
# GLITCHTIP_DOMAIN=https://glitchtip.rrumi.ru, EMAIL_URL (SMTP Beget для алертов)
docker compose -p rumi-glitchtip -f docker-compose.glitchtip.yml --env-file .env.glitchtip up -d
# первый вход в веб → создать пользователя-владельца, оставить open-registration=false
```

**5.2 Отдать наружу.** DNS: A-запись `glitchtip.rrumi.ru` → IP сервера. В `Caddyfile` добавить хост-блок (по образцу prod), reverse_proxy на `rumi-glitchtip-web:8000`, затем `up -d --force-recreate caddy` (edge).

**5.3 Подключить приложение.** В GlitchTip создать организацию/проект → скопировать **DSN**. Вписать в `.env` и `.env.staging`: `SENTRY_DSN=<dsn>` (по желанию `SENTRY_TRACES_SAMPLE_RATE=0.1`). Пересоздать `app`, `arq-worker` (+ боты) — при старте увидят DSN и начнут слать ошибки. Проверка: `docker exec rumi-staging-app python -c "import sentry_sdk; sentry_sdk.capture_message('test from staging')"` → событие в GlitchTip.

**5.4 Алерт на новые ошибки.** В GlitchTip: проект → Alerts → notification на email (`DEFAULT_FROM_EMAIL`) или webhook в Telegram.

**5.5 Внешний uptime-пинг.** Завести бесплатный монитор (UptimeRobot / healthchecks.io / Уптайм Робот) на `https://rrumi.ru/health` (ожидать `{"status":"ok"}`, интервал 1–5 мин) с оповещением на email/Telegram. Внешний — чтобы поймать и полное падение сервера (self-host мониторинг этого не увидит).

## Пилот внешних карточек «Красота»

На staging показ вымышленных карточек включён по умолчанию. Очередь
`/external/moderation` проверяет доступ по индивидуальным аккаунтам Руми.
`EXTERNAL_CATALOG_ENABLED=false` отключает выдачу, импорт и очередь.
`EXTERNAL_CATALOG_ALLOW_REAL` по умолчанию выключен.

В `.env.staging` задаются отдельный `EXTERNAL_CATALOG_BOT_TOKEN`,
`EXTERNAL_CATALOG_MODERATORS` (JSON из двух пар Telegram user ID → Rumi user ID)
и `EXTERNAL_CATALOG_IMPORT_KEY`. Оба сотрудника открывают личный чат тестового
бота и нажимают «Начать». Дневная сводка идёт в `DEFAULT_TIMEZONE` в
`EXTERNAL_CATALOG_DIGEST_HOUR`. Один токен обслуживает сервис
`external-catalog-bot`.

Из карточки бота модератор открывает оригинал ВКонтакте и предпросмотр каталога
в Руми. Город, специализацию и описание вводят ответом на сообщение с
запросом. Публичное имя и название сохраняются через защищённое поле в
Telegram. Срок ввода — пять минут. После проверки источника «Опубликовать»
запрашивает готовое основание или комментарий через «Другое». Обращения
разбираются из карточки бота, с защищённым просмотром заявки и основанием решения.

Для Telegram на staging Caddy пропускает только `GET /external/tg` и
`POST /external/tg/data` без Basic Auth. Первый маршрут отдаёт оболочку.
Второй проверяет Telegram initData, подпись ссылки, версию и срок действия.
Для рабочих карточек дополнительно нужна роль действующего модератора. Для
учебной карточки сверяются Telegram-аккаунт и активный учебный сеанс.
Остальные маршруты защищены Basic Auth. После смены
конфигурации Caddy проверяют, что оболочка доступна через доверенный HTTPS,
API отклоняет запрос без initData, а `/salons` требует Basic Auth.

### Временное обучение в Telegram

Режим по умолчанию закрыт. На staging укажите в `.env.staging` значение
`EXTERNAL_CATALOG_TRAINING_UNTIL` в формате ISO 8601 с зоной UTC (`Z` или
`+00:00`). Рекомендуемое окно для приёмки — 72 часа с момента включения.
Создайте заново контейнеры `app` и `external-catalog-bot`, чтобы оба получили
одно значение. Дедлайн автоматически закрывает кнопки и экраны при проверке
любого обращения. Для досрочного закрытия очистите значение и обновите
окружение обоих контейнеров. Настройки рабочего токена и роли сохраняются.
Настройка `EXTERNAL_CATALOG_TRAINING_STAGE=true` задана в staging Compose
для этих контейнеров.

Передайте коллегам имя тестового бота. В личном чате `/start` покажет
инструкцию и кнопку «Учебный режим». Учебное задание использует вымышленный
источник, выбор города из списка и одну иллюстрацию. Карточка и её состояние
хранятся в Redis до конца окна. Пользователю доступен один сеанс за раз,
после снятия можно начать заново. Учебная публикация открывается только в
мини-приложении под тем же Telegram ID. Для обучения доступ к очереди, VK,
заявкам или каталогу не требуется.

Для приёмки пройдите упражнение из двух тестовых аккаунтов без роли
модератора, проверьте отказ по чужой ссылке, снятие и начало заново. Отдельно
проверьте, что штатный модератор видит и рабочую очередь, и учебный режим.
После закрытия окна предыдущая кнопка и ссылка на результат должны получить
отказ, а очередь должна остаться доступной модератору.

Импорт принимает пакет до 100 карточек в `POST /api/v1/external-catalog/import`
с заголовком `X-External-Import-Key`. Для передачи отобранных лидов запускают
`scripts/lead_finder_catalog_push.py --db <sqlite> --selection <json>`. Файл
отбора содержит массив объектов с полями `id` (номер лида), `category`
(слаг специализации Руми) и `description` (публичное описание своими словами).
Параметр `--base-url` включает отправку. Для staging с Basic Auth скрипт
читает `RUMI_STAGE_BASIC` из окружения. Телефон, переписка, имя для обращения
и служебные поля Lead Finder в пакет не входят.

Для чтения обложек можно задать сервисный ключ VK
`EXTERNAL_CATALOG_VK_TOKEN` в `.env.staging`. По умолчанию staging
использует собственный `VK_BOT_TOKEN` для метода `groups.getById`.
При просмотре черновика салона Руми
запрашивает его официальное сообщество. Если обложка недоступна, проверяет
аватар. В боте «Изменить» открывает добавление, замену и снятие фото. Новое
фото отправляют ответом на запрос бота. Снятие фото сохраняется в карточке.

Фото объявления используют отдельный сервисный доступ
`EXTERNAL_CATALOG_VK_WALL_TOKEN` с чтением `wall.getById` и `groups.getById`.
Токен задают в хранилище нужной среды, на staging он передаётся вебу и поллеру
через `.env.staging`. При пустой настройке по-прежнему доступны аватар
мастера, обложка салона и ручная замена обложки.

Загрузку из проверенного открытого сообщества можно увидеть в защищённом
предпросмотре или открыть через «Галерея объявления» в боте. Там же модератор
для каждого кадра отдельно указывает проверенное основание или снимает кадр.
Для возврата к уже опубликованному профилю в боте есть команда `/card номер`.
Обычная публикация карточки сама фото не допускает. Скрытие карточки и смена
ссылки на объявление у черновика снимают ранее загруженные фото. Откат
миграции `f0c24ce28a69` удаляет галерею и текущие допуски, но оставляет
историю действий в общем аудите.

Публичные ссылки строятся по стабильному VK ID. Для сообщества мастера
в отборе Lead Finder указывают `kind: "person"`. Для салона используется
его официальное сообщество. Дата объявления служит для внутренней сортировки.

Реальные карточки включаются после решения владельца о городах и составе пилота,
проверки допустимости обработки и публикации, успешной приёмки живого тестового
бота и проверки доступа обоих сотрудников. Затем оператор выставляет
`EXTERNAL_CATALOG_ALLOW_REAL=true` в разрешённой среде и вручную проверяет
источник и основание каждой публикации. Цель Метрики `external_catalog_source`
считает переходы только после согласия, заявки и состоявшиеся подключения
записи учитываются в агрегатах очереди. Сервисное уведомление готовится в Руми
для ручной отправки сотрудником.
