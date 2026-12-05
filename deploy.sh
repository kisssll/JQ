#!/usr/bin/env bash
# deploy.sh — деплой одного стека: ./deploy.sh staging|prod
#
# Что делает: git pull → тег текущего образа как *-prev (для отката) →
# build → миграции alembic → up -d → ожидание /health → edge-Caddy up.
# Staging обновляется автоматически GitHub Actions'ом по пушу в staging
# (.github/workflows/deploy-staging.yml); прод — только руками этим скриптом.
#
# Откат при неудаче:
#   docker tag rumi-app:<env>-prev rumi-app:<env> && ./deploy.sh <env> --no-pull --no-build
set -euo pipefail
cd "$(dirname "$0")"

ENV_NAME="${1:?Использование: ./deploy.sh staging|prod [--no-pull] [--no-build]}"
shift || true
NO_PULL=0; NO_BUILD=0
for arg in "$@"; do
    case "$arg" in
        --no-pull)  NO_PULL=1 ;;
        --no-build) NO_BUILD=1 ;;
        *) echo "Неизвестный флаг: $arg" >&2; exit 1 ;;
    esac
done

case "${ENV_NAME}" in
    prod)
        COMPOSE=(docker compose -p rumi-prod -f docker-compose.prod.yml)
        COMPOSE_FILE="docker-compose.prod.yml"
        PROJECT="rumi-prod"
        APP_CONTAINER="rumi-prod-app"
        IMAGE="rumi-app:prod"
        BRANCH="main"
        ;;
    staging)
        COMPOSE=(docker compose -p rumi-staging -f docker-compose.staging.yml --env-file .env.staging)
        COMPOSE_FILE="docker-compose.staging.yml"
        PROJECT="rumi-staging"
        APP_CONTAINER="rumi-staging-app"
        IMAGE="rumi-app:staging"
        BRANCH="staging"
        ;;
    *)
        echo "Использование: ./deploy.sh staging|prod" >&2; exit 1 ;;
esac

# Каждое окружение жёстко привязано к своей ветке (staging → staging,
# prod → main): общий чекаут больше не нужно переключать руками, и деплой
# не зависит от того, на какой ветке сервер оставили в прошлый раз.
echo "[deploy:${ENV_NAME}] обновление кода (ветка ${BRANCH})..."
if [ "${NO_PULL}" -eq 0 ]; then
    git fetch origin
    git checkout "${BRANCH}"
    git pull --ff-only || git reset --hard "origin/${BRANCH}"
fi

# Проверяем и копируем существующую базу до операций с контейнерами.
staging_booking_ids() {
    "${COMPOSE[@]}" exec -T db sh -c '
        exec psql -X -At -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
            -c "SELECT id FROM sport_bookings"
    ' | LC_ALL=C sort
}

if [ "${ENV_NAME}" = "staging" ]; then
    actual_volume=$(docker inspect rumi-staging-db --format \
        '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Name}}{{end}}{{end}}')
    if [ "$actual_volume" != "rumi-staging_pgdata_staging" ]; then
        echo "[deploy:staging] неожиданный том PostgreSQL, выкладка остановлена" >&2
        exit 1
    fi

    backup_dir="$HOME/.rumi-staging-backups"
    install -d -m 700 "$backup_dir"
    snapshot_dir=$(umask 077; mktemp -d "$backup_dir/.pending.XXXXXXXX")
    trap 'rm -f -- "$snapshot_dir/database.partial" "$snapshot_dir/bookings.before" "$snapshot_dir/bookings.after" "$snapshot_dir/bookings.missing"; rmdir -- "$snapshot_dir"' EXIT
    staging_booking_ids > "$snapshot_dir/bookings.before"
    "${COMPOSE[@]}" exec -T db sh -c '
        exec pg_dump -Fc -U "$POSTGRES_USER" -d "$POSTGRES_DB"
    ' > "$snapshot_dir/database.partial"
    "${COMPOSE[@]}" exec -T db pg_restore --file=/dev/null < "$snapshot_dir/database.partial"
    backup_path="$backup_dir/staging-$(date -u +%Y%m%dT%H%M%SZ)-${snapshot_dir##*.}.dump"
    chmod 600 "$snapshot_dir/database.partial"
    mv -- "$snapshot_dir/database.partial" "$backup_path"
    echo "[deploy:staging] резервная копия проверена: ${backup_path##*/}"
fi

# Внешняя сеть edge нужна стекам и Caddy (создаётся один раз)
docker network inspect edge >/dev/null 2>&1 || docker network create edge

# Текущий образ — в *-prev, чтобы был путь назад
if docker image inspect "${IMAGE}" >/dev/null 2>&1; then
    docker tag "${IMAGE}" "${IMAGE}-prev"
fi

if [ "${NO_BUILD}" -eq 0 ]; then
    echo "[deploy:${ENV_NAME}] сборка образа..."
    "${COMPOSE[@]}" build app
fi

# Имена контейнеров стека фиксированы в compose-файле (container_name), поэтому
# конфликт «container name is already in use» всегда упирается в одно из них.
# Читаем список из файла, а не держим в скрипте: новый сервис иначе молча
# выпал бы из чистки.
STACK_NAMES=$(awk '/^[[:space:]]*container_name:[[:space:]]*/ {print $2}' "${COMPOSE_FILE}")

# Снести контейнеры, занимающие имена стека, ПО ИМЕНИ, а не по метке проекта.
# Вся прежняя чистка фильтровала по label=com.docker.compose.project, и этого
# оказалось мало: деплой падал на «name /rumi-staging-redis is already in use»
# уже после того, как цикл ожидания не нашёл ни одного контейнера проекта —
# занявший имя контейнер этой метки не нёс (создан прошлым compose другой
# версии либо потерял метки при переименовании), поэтому был невидим.
purge_stack_names() {
    local left name
    for name in ${STACK_NAMES}; do
        docker rm -f "${name}" >/dev/null 2>&1 || true
    done
    # rm -f возвращается раньше, чем демон закончил удаление.
    for _ in $(seq 1 20); do
        left=""
        for name in ${STACK_NAMES}; do
            docker inspect "${name}" >/dev/null 2>&1 && left="${left} ${name}"
        done
        [ -z "${left}" ] && break
        sleep 0.5
    done
}

# Если предыдущий деплой оборвался, compose оставляет переименованные
# контейнеры вида <хеш>_rumi-staging-arq в статусе created — они занимают имя
# и следующий up -d падает с «container name is already in use». Это не
# «осиротевшие» в смысле --remove-orphans (они принадлежат сервисам проекта),
# поэтому чистим сами.
# Ловим два признака: (1) статус created — контейнер создан и не запущен;
# (2) имя вида <12 hex>_<сервис> — так compose переименовывает старый
# контейнер перед пересозданием. Второй признак снимаем в любом состоянии,
# включая running: под таким именем compose ничего не оставляет намеренно, а
# «работающий переименованный» — как раз тот случай, когда каноническое имя
# свободно и следующий up -d падает с «No such container: rumi-staging-app».
STALE=$(
    {
        docker ps -a --filter "label=com.docker.compose.project=${PROJECT}" \
                     --filter "status=created" --format '{{.ID}}'
        docker ps -a --filter "label=com.docker.compose.project=${PROJECT}" \
                     --format '{{.ID}} {{.Names}}' \
            | awk '$2 ~ /^[0-9a-f]{12}_/ {print $1}'
    } | sort -u
)
if [ -n "${STALE}" ]; then
    echo "[deploy:${ENV_NAME}] убираю недозапущенные контейнеры прошлого деплоя..."
    # shellcheck disable=SC2086
    docker rm -f ${STALE} >/dev/null || true
    # rm -f возвращается раньше, чем демон закончил удаление, и следующий шаг
    # спотыкался об «removal of container is already in progress». Ждём.
    for _ in $(seq 1 20); do
        left=""
        for id in ${STALE}; do
            docker inspect "${id}" >/dev/null 2>&1 && left="${left} ${id}"
        done
        [ -z "${left}" ] && break
        sleep 0.5
    done
fi

echo "[deploy:${ENV_NAME}] миграции..."
# На staging БД-контейнер должен подняться до миграций
if [ "${ENV_NAME}" = "staging" ]; then
    "${COMPOSE[@]}" up -d db redis
fi
# Первый запуск на живой БД, созданной через create_all: см. RUNBOOK.md
# (разово `alembic stamp head` вместо upgrade)
if [ "${ENV_NAME}" = "staging" ]; then
    "${COMPOSE[@]}" run --rm -e STAGING_BACKUP_VERIFIED=1 app alembic upgrade head
    staging_booking_ids > "$snapshot_dir/bookings.after"
    LC_ALL=C comm -23 "$snapshot_dir/bookings.before" "$snapshot_dir/bookings.after" > "$snapshot_dir/bookings.missing"
    if [ -s "$snapshot_dir/bookings.missing" ]; then
        echo "[deploy:staging] после миграций отсутствуют прежние записи. Сохранена копия ${backup_path##*/}" >&2
        exit 1
    fi
    echo "[deploy:staging] все прежние записи на месте ($(wc -l < "$snapshot_dir/bookings.before"))"
elif [ "${ENV_NAME}" = "prod" ]; then
    echo "[deploy:prod] резервная копия PostgreSQL перед миграциями..."
    db_config=$("${COMPOSE[@]}" run --rm --no-deps app python -c '
from app.core.config import settings
for value in (settings.POSTGRES_HOST, settings.POSTGRES_PORT, settings.POSTGRES_USER,
              settings.POSTGRES_DB, settings.POSTGRES_PASSWORD, settings.POSTGRES_SSLMODE or "prefer"):
    print(value)
')
    mapfile -t db_fields <<< "$db_config"
    if [ "${#db_fields[@]}" -ne 6 ] || [ -z "${db_fields[0]}" ] || [ -z "${db_fields[3]}" ]; then
        echo "[deploy:prod] не удалось определить параметры PostgreSQL" >&2
        exit 1
    fi
    backup_dir="$HOME/.rumi-prod-backups"
    install -d -m 700 "$backup_dir"
    backup_file=$(umask 077; mktemp "$backup_dir/prod-$(date -u +%Y%m%dT%H%M%SZ)-XXXXXXXX.partial")
    trap 'rm -f -- "$backup_file"' EXIT
    PGPASSWORD="${db_fields[4]}" PGSSLMODE="${db_fields[5]}" \
        pg_dump --format=custom --file="$backup_file" --host="${db_fields[0]}" \
        --port="${db_fields[1]}" --username="${db_fields[2]}" --dbname="${db_fields[3]}"
    unset db_config db_fields
    pg_restore --file=/dev/null "$backup_file"
    backup_final="${backup_file%.partial}.dump"
    mv -- "$backup_file" "$backup_final"
    trap - EXIT
    echo "[deploy:prod] резервная копия проверена: ${backup_final##*/}"
    "${COMPOSE[@]}" run --rm -e PROD_BACKUP_VERIFIED=1 app alembic upgrade head
else
    "${COMPOSE[@]}" run --rm app alembic upgrade head
fi

echo "[deploy:${ENV_NAME}] запуск стека..."
# Без --remove-orphans: он пересекался с чисткой выше на одном и том же
# контейнере и давал ту же ошибку про «removal already in progress».
#
# Пересоздание отдельного сервиса (чаще всего max-bot) периодически падает с
# «No such container» / «container name is already in use»: compose переименует
# старый контейнер, а дальше теряет его. Остаток вида <хеш>_<сервис> в статусе
# created появляется уже ВНУТРИ up -d, поэтому чистка выше его не застаёт. До
# сих пор это лечилось руками; делаем то же автоматически — снести остатки и
# повторить один раз. Если и вторая попытка падает, выходим с ошибкой.
if ! "${COMPOSE[@]}" up -d; then
    # Точечная чистка между попытками не помогает: она обнуляет кэш compose, и
    # повторный up -d ссылается на уже удалённый контейнер («No such container:
    # rumi-staging-app»). Поэтому в ветке восстановления опускаем стек целиком и
    # поднимаем с чистого листа — на пару секунд дольше, зато детерминированно.
    # Данные в томах, БД это не задевает.
    echo "[deploy:${ENV_NAME}] up -d не удался, поднимаю стек с чистого листа..." >&2
    "${COMPOSE[@]}" down --remove-orphans || true
    # down возвращается раньше, чем демон снял все контейнеры, и следующий up -d
    # падал на «container name /rumi-staging-redis is already in use». Ждём, пока
    # от проекта не останется ни одного контейнера, и добиваем упрямые вручную.
    for _ in $(seq 1 30); do
        REST=$(docker ps -a --filter "label=com.docker.compose.project=${PROJECT}" \
                            --format '{{.ID}}')
        [ -z "${REST}" ] && break
        sleep 1
    done
    REST=$(docker ps -a --filter "label=com.docker.compose.project=${PROJECT}" --format '{{.ID}}')
    if [ -n "${REST}" ]; then
        # shellcheck disable=SC2086
        docker rm -f ${REST} >/dev/null 2>&1 || true
        sleep 2
    fi
    # И по именам — на случай контейнера без метки проекта (см. purge_stack_names).
    purge_stack_names
    "${COMPOSE[@]}" up -d
fi

echo "[deploy:${ENV_NAME}] ожидание /health (до 60с)..."
for i in $(seq 1 30); do
    if docker exec "${APP_CONTAINER}" python -c \
        "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).status==200 else 1)" \
        2>/dev/null; then
        HEALTHY=1; break
    fi
    HEALTHY=0; sleep 2
done
if [ "${HEALTHY}" -ne 1 ]; then
    echo "[deploy:${ENV_NAME}] ПРОВАЛ health-check. Логи:" >&2
    docker logs "${APP_CONTAINER}" 2>&1 | tail -30 >&2
    echo "Откат: docker tag ${IMAGE}-prev ${IMAGE} && ./deploy.sh ${ENV_NAME} --no-pull --no-build" >&2
    exit 1
fi

echo "[deploy:${ENV_NAME}] edge-Caddy..."
docker compose -p rumi-edge -f docker-compose.edge.yml up -d

echo "[deploy:${ENV_NAME}] готово:"
"${COMPOSE[@]}" ps
