"""Публичные экраны «Для клубов». Анкета и демо открываются отдельно."""

from app.services.sport_tariffs import SPORT_ADDITIONAL_VENUE_PRICE, get_sport_calculator_pricing_table
from app.web.components.footer import render_footer
from app.web.components.header import render_header
from app.web.components.icons import (
    ICON_ARROW_RIGHT,
    ICON_BUILDING2,
    ICON_CALENDAR_CHECK,
    ICON_CHECK,
    ICON_CHART_COLUMN,
    ICON_USERS,
)
from app.web.components.styles import get_base_styles

BUSINESS = "/sport/business"
APPLICATION = f"{BUSINESS}/register-gym"
DEMO = f"{BUSINESS}/demo"
COLLAGE = "/static/sport/rumi-sport-collage.webp"
NAVIGATION = {
    "home": ("Главная", BUSINESS),
    "features": ("Возможности", f"{BUSINESS}/features"),
    "pricing": ("Тарифы", f"{BUSINESS}/pricing"),
    "partners": ("Партнёрам", f"{BUSINESS}/partners"),
    "faq": ("Вопросы", f"{BUSINESS}/faq"),
}
MODULES = {
    "site": ("Сайт клуба", "Страница клуба с собственной ссылкой",
             "Залы, направления, тренеры, фотографии и расписание в одном месте.", ICON_BUILDING2),
    "booking": ("Онлайн-запись", "Запись на тренировки",
                "Спортсмен выбирает групповое занятие или свободное время индивидуальной тренировки.", ICON_CALENDAR_CHECK),
    "memberships": ("Абонементы", "Абонементы и оплаты",
                    "Клуб настраивает абонементы и ведёт учёт оплат и посещений.", ICON_CHECK),
    "clients": ("Клиентская база", "Карточки спортсменов",
                "Команда клуба работает с контактами и историей записей в пределах своей роли.", ICON_USERS),
    "schedule": ("Расписание и тренеры", "Расписание по залам",
                 "Команда привязывает занятия к залам и тренерам, ведёт списки участников.", ICON_CALENDAR_CHECK),
    "analytics": ("Отчёты", "Статистика клуба",
                  "В кабинете доступны сведения о тренировках, записях и оплатах.", ICON_CHART_COLUMN),
    "cabinet": ("Кабинет спортсмена", "Профиль спортсмена",
                "Спортсмен может посмотреть свои записи в Руми Спорт.", ICON_USERS),
    "documents": ("Документы", "Документы клуба",
                  "В кабинете можно добавить документы, которые спортсмены смогут открыть со страницы клуба.", ICON_BUILDING2),
}
PROBLEMS = (
    ("Постоянно спрашивают расписание", "Актуальное расписание доступно онлайн"),
    ("Запись через сообщения и звонки", "Самостоятельная онлайн-запись"),
    ("Данные в разных таблицах", "Единая клиентская база"),
    ("Тренеры не знают, кто придёт", "Списки участников"),
)
QUESTIONS = (
    ("Как подключить клуб?", "Заполните анкету. Мы пришлём индивидуальный заказ на почту клуба."),
    ("Можно ли посмотреть кабинет заранее?", f'Да, <a href="{DEMO}">в демо кабинета</a> доступны расписание и записи на вымышленных данных.'),
    ("Когда откроется рабочий кабинет?", "После подтверждения индивидуального заказа и применимого поручения на обработку данных. "
     "Заказ содержит функции, лимиты, цену, срок и порядок продления."),
    ("Как показать несколько залов?", "Добавьте залы в кабинете клуба. Спортсмены увидят адреса и смогут выбрать нужный зал в расписании."),
    ("Где посмотреть условия и документы?", '<a href="/sport/legal/license">Лицензионная оферта</a> и '
     '<a href="/sport/tariffs?tab=documents">документы сервиса</a> доступны на сайте.'),
    ("Как спортсмен записывается?", 'Спортсмен выбирает клуб в <a href="/sport/clubs">каталоге</a>, '
     "переходит к расписанию и выбирает занятие."),
)


def _cta(label="Подключить клуб", variant=""):
    return f'<a class="btn-primary sb-cta {variant}" href="{APPLICATION}">{label}{ICON_ARROW_RIGHT}</a>'


def _heading(label, title, lead, image=False):
    visual = f'<img class="sb-page-photo" src="{COLLAGE}" alt="" fetchpriority="high">' if image else ""
    return f"""
    <section class="sb-wrap sb-page-hero{' sb-page-hero--image' if image else ''}">
        <div><p class="sb-label">{label}</p><h1>{title}</h1><p class="sb-lead">{lead}</p></div>
        {visual}
    </section>"""


def _section_heading(label, title):
    return f'<div class="sb-section-head"><p class="sb-label">{label}</p><h2>{title}</h2></div>'


def _problems():
    return "".join(f'<div><span>{problem}</span>{ICON_ARROW_RIGHT}<strong>{solution}</strong></div>'
                   for problem, solution in PROBLEMS)


def _final_call():
    return f"""
    <section class="sb-wrap sb-final">
        <div>
            <h2>Начните работать онлайн</h2>
            <p>Расскажите о клубе. Мы уточним нужные функции и пришлём индивидуальный заказ.</p>
            {_cta(variant="sb-cta--dark")}
        </div>
        <img src="{COLLAGE}" alt="" loading="lazy">
    </section>"""


def _plan_cards(prices, *, selected_format=None):
    plans = (
        ("coach", "Тренер", "Персональные тренеры и инструкторы", prices["coach"]["amount"]),
        ("club", "Спортивный клуб", "Один зал с командой тренеров", prices["1"]["amount"]),
        ("network", "Спортивная сеть", "Клубы с несколькими залами", prices["2"]["amount"]),
        ("custom", "Индивидуальный заказ", "Подбор функций и условий для клуба", None),
    )
    cards = []
    for key, plan, audience, price in plans:
        amount = _rubles(price) if price is not None else "По заказу"
        if key == "network":
            amount = f"от {amount}"
        highlight = " sb-card--highlight" if key == (selected_format or "club") else ""
        current = ' aria-current="true"' if key == selected_format else ""
        period = "<small> / мес.</small>" if price is not None else ""
        cards.append(f'<article class="sb-card{highlight}" data-sb-format="{key}"{current}><h3>{plan}</h3>'
                     f'<strong>{amount}</strong>{period}<p>{audience}</p></article>')
    return "".join(cards)


def _rubles(price):
    return f'{price:,}'.replace(",", " ") + " ₽"


def _home():
    pillars = (
        (ICON_BUILDING2, "Сайт клуба", "Ваш бренд, тренеры, расписание и онлайн-запись."),
        (ICON_CHART_COLUMN, "Управление", "Клиенты, абонементы, оплаты, документы и отчёты."),
        (ICON_USERS, "Спортсмены", "Запись на занятия и история записей в личном кабинете."),
    )
    pillar_cards = "".join(
        f'<article class="sb-card sb-pillar"><span>{icon}</span><div><h3>{title}</h3><p>{lead}</p></div></article>'
        for icon, title, lead in pillars
    )
    audience = "".join(f'<li>{item}</li>' for item in (
        "Единоборства", "Детские спортивные секции", "Танцевальные и фитнес-студии",
        "Гимнастика и акробатика", "Независимые залы", "Клубы с филиалами",
    ))
    module_cards = "".join(f'<article class="sb-card">{icon}<h3>{title}</h3><p>{lead}</p></article>'
                           for title, _, lead, icon in list(MODULES.values())[:6])
    return f"""
    <section class="sb-wrap sb-hero">
        <div>
            <p class="sb-label">Цифровая платформа для спортивных клубов</p>
            <h1>Больше спорта.<br><span>Меньше рутины.</span></h1>
            <p class="sb-lead">Сайт клуба, онлайн-запись, абонементы, клиентская база и расписание в одной системе.
            Вы занимаетесь тренировками, мы помогаем организовать работу клуба.</p>
            <div class="sb-actions">{_cta()}<a href="/sport/sparta">Смотреть пример сайта {ICON_ARROW_RIGHT}</a></div>
            <ul class="sb-facts"><li><strong>Сайт</strong>страница клуба</li>
                <li><strong>Запись</strong>для спортсменов</li><li><a href="{DEMO}"><strong>Демо</strong>пример кабинета</a></li></ul>
        </div>
        <div class="sb-hero-visual">
            <img src="{COLLAGE}" alt="Спортсмены разных направлений" fetchpriority="high">
            <div class="sb-float sb-float--booking">{ICON_CALENDAR_CHECK}<div><strong>Новая запись</strong><small>Грэпплинг · сегодня, 18:00</small></div></div>
            <div class="sb-float sb-float--stats"><small>Пример отчёта</small><strong>Записи за неделю</strong>
                <div class="sb-bars" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></div></div>
        </div>
    </section>
    <div class="sb-wrap sb-grid sb-pillars">{pillar_cards}</div>
    <section class="sb-wrap sb-audience"><h2>Для кого</h2><ul>{audience}</ul></section>
    <section class="sb-wrap sb-section">
        {_section_heading("Возможности", "Всё для работы клуба")}
        <div class="sb-grid sb-grid--features">{module_cards}</div>
        <a class="sb-more" href="{BUSINESS}/features">Все возможности платформы {ICON_ARROW_RIGHT}</a>
    </section>
    <section class="sb-section sb-navy"><div class="sb-wrap sb-split">
        {_section_heading("Ценность для клуба", "Меньше ручной работы. Больше контроля.")}
        <div class="sb-problems">{_problems()}<a class="btn-primary sb-cta sb-cta--lime" href="{BUSINESS}/features">Посмотреть все решения</a></div>
    </div></section>
    <section class="sb-wrap sb-section">
        {_section_heading("Тарифы", "Стоимость подключения")}
        <div class="sb-grid sb-plans">{_plan_cards(get_sport_calculator_pricing_table(2))}</div>
        <a class="sb-more" href="{BUSINESS}/pricing">Тарифы и калькулятор {ICON_ARROW_RIGHT}</a>
    </section>"""


def _features(module):
    current = module if module in MODULES else "site"
    tabs = "".join(
        f'<a href="?module={key}#modules"{" aria-current=true" if current == key else ""}>{label}</a>'
        for key, (label, _, _, _) in MODULES.items()
    )
    label, title, lead, icon = MODULES[current]
    preview = {
        "site": ("Сайт спортивного клуба", ("Направления", "Тренеры", "Расписание")),
        "booking": ("Запись на занятие", ("Групповая тренировка", "Грэпплинг · 18:00")),
        "memberships": ("Абонемент", ("8 групповых занятий", "Посещено 3 из 8")),
        "clients": ("Карточка спортсмена", ("Участник 1", "Записи и посещения")),
        "schedule": ("Расписание", ("17:00 · Бокс · Зал 1", "18:00 · Грэпплинг · Зал 2")),
        "analytics": ("Записи за неделю", ("Групповые тренировки · 36", "Индивидуальные тренировки · 12")),
        "cabinet": ("Мои записи", ("Грэпплинг · пятница, 18:00", "Запись подтверждена")),
        "documents": ("Документы клуба", ("Правила посещения", "Заявление на участие")),
    }
    preview_title, preview_rows = preview[current]
    rows = "".join(f"<li>{row}</li>" for row in preview_rows)
    return f"""
    {_heading("Возможности платформы", "Клуб работает в одной системе",
              "Сайт, запись, абонементы, клиентская база, расписание и кабинеты спортсменов и команды.", image=True)}
    <section class="sb-wrap sb-explorer" id="modules" aria-label="Возможности платформы">
        <nav class="sb-explorer-nav" aria-label="Разделы возможностей">{tabs}</nav>
        <article class="sb-explorer-panel">
            <div><p class="sb-label">{label}</p><h2>{title}</h2><p>{lead}</p></div>
            <div class="sb-explorer-preview">
                <p class="sb-label">Пример на вымышленных данных</p><h3>{icon} {preview_title}</h3>
                <ul>{rows}</ul><a href="{DEMO}">Открыть демо кабинета {ICON_ARROW_RIGHT}</a>
            </div>
        </article>
    </section>
    <section class="sb-section sb-navy"><div class="sb-wrap">
        {_section_heading("До и после", "Решаем ежедневные задачи владельца клуба")}
        <div class="sb-problems sb-problems--grid">{_problems()}</div>
    </div></section>
    <section class="sb-wrap sb-example sb-split">
        <div>{_section_heading("Реальный пример", "Спарта")}
            <p>Томский клуб единоборств. На сайте можно выбрать направление и записаться на тренировку.</p>
            <a class="btn-primary sb-cta sb-cta--lime" href="/sport/sparta">Открыть сайт клуба {ICON_ARROW_RIGHT}</a></div>
        <div class="sb-example-links"><a href="/sport/sparta/schedule">Расписание {ICON_ARROW_RIGHT}</a>
            <a href="/sport/clubs">Каталог клубов {ICON_ARROW_RIGHT}</a></div>
    </section>"""


def _pricing(estimate):
    prices = get_sport_calculator_pricing_table()
    selected = estimate if estimate in prices else "1"
    formats = {"coach": "coach", "1": "club"}
    selected_format = formats.get(selected, "network")
    labels = {key: "Отдельный тренер" if key == "coach" else f"Залов — {key}" for key in prices}
    options = []
    for key, price in prices.items():
        is_selected = " selected" if key == selected else ""
        options.append(
            f'<option value="{key}" data-format="{formats.get(key, "network")}" '
            f'data-amount="{_rubles(price["amount"])}"{is_selected}>{labels[key]}</option>'
        )
    return f"""
    {_heading("Тарифы", "Прозрачная стоимость", "Справочная стоимость зависит от формата работы и числа залов. "
              "Цена, функции, лимиты, срок доступа и продление фиксируются в индивидуальном заказе.")}
    <section class="sb-wrap sb-section sb-section--compact" aria-label="Тарифы">
        <div class="sb-grid sb-plans" id="sb-estimate-formats">{_plan_cards(prices, selected_format=selected_format)}</div>
    </section>
    <section class="sb-section sb-tint" id="calculator"><div class="sb-wrap">
        {_section_heading("Калькулятор", "Сколько стоит платформа для вашего клуба")}
        <div class="sb-calculator sb-split">
            <form action="{BUSINESS}/pricing#calculator" method="get">
                <label for="sb-estimate">Формат работы или количество залов</label>
                <select id="sb-estimate" name="estimate">{"".join(options)}</select>
                <button class="btn-primary sb-cta" type="submit">Рассчитать</button>
            </form>
            <div class="sb-calculator-result"><p>Справочная стоимость в месяц</p>
                <output id="sb-estimate-result" for="sb-estimate" aria-live="polite" aria-atomic="true">
                    <span>{labels[selected]}</span>
                    <strong>{_rubles(prices[selected]["amount"])}</strong>
                </output>
                <p>Каждый зал после первого · +{_rubles(SPORT_ADDITIONAL_VENUE_PRICE)} в месяц</p></div>
        </div>
    </div></section>
    <section class="sb-wrap sb-section sb-split">
        {_section_heading("Условия подключения", "Что входит в заказ")}
        <div class="sb-terms"><p>Обсудите нужные функции и лимиты с командой Руми. До подтверждения заказа можно открыть демо кабинета.</p>
            <a href="/sport/tariffs?tab=documents">Документы сервиса {ICON_ARROW_RIGHT}</a>
            <a href="/sport/tariffs?tab=guides">Инструкции {ICON_ARROW_RIGHT}</a></div>
    </section>
    <script>
        (() => {{
            const select = document.getElementById('sb-estimate');
            const result = document.getElementById('sb-estimate-result');
            const cards = document.querySelectorAll('#sb-estimate-formats [data-sb-format]');
            select.addEventListener('change', () => {{
                const option = select.selectedOptions[0];
                for (const card of cards) {{
                    const current = card.dataset.sbFormat === option.dataset.format;
                    card.classList.toggle('sb-card--highlight', current);
                    if (current) card.setAttribute('aria-current', 'true');
                    else card.removeAttribute('aria-current');
                }}
                result.querySelector('span').textContent = option.textContent;
                result.querySelector('strong').textContent = option.dataset.amount;
            }});
        }})();
    </script>"""


def _partners():
    steps = (
        ("Заявка", "Расскажите о клубе и оставьте контакты для связи."),
        ("Обсуждение", "Согласуем нужные функции, лимиты, цену и срок доступа."),
        ("Подтверждение", "Ознакомьтесь с условиями заказа и применимым поручением."),
        ("Подключение", "После подтверждения условий откроется рабочий кабинет."),
    )
    cards = "".join(f'<article class="sb-card"><span class="sb-label">Шаг {index}</span><h3>{title}</h3><p>{text}</p></article>'
                    for index, (title, text) in enumerate(steps, 1))
    return f"""
    {_heading("Партнёрам", "Растём вместе", "Обсудим задачи вашего клуба: от публикации страницы и расписания до работы команды в кабинете.", image=True)}
    <section class="sb-wrap sb-partners sb-split">
        <div>{_section_heading("Индивидуальные условия", "Подключение по заказу")}
            <p>В заказе будут функции, лимиты, стоимость, срок доступа и условия продления.</p>{_cta("Обсудить подключение", "sb-cta--dark")}</div>
        <ul><li>{ICON_CHECK}Уточняем задачи вашего клуба</li>
            <li>{ICON_CHECK}Отправляем условия на почту</li>
            <li>{ICON_CHECK}<a href="{DEMO}">Демо кабинета доступно заранее</a></li></ul>
    </section>
    <section class="sb-wrap sb-section">
        {_section_heading("Как начнём", "От знакомства до запуска")}
        <div class="sb-grid sb-plans">{cards}</div>
    </section>"""


def _faq():
    answers = "".join(
        f'<details{" open" if index == 0 else ""}><summary>{question}<span aria-hidden="true">+</span></summary><p>{answer}</p></details>'
        for index, (question, answer) in enumerate(QUESTIONS)
    )
    return f"""
    {_heading("Вопросы и ответы", "Что важно знать до старта",
              "Как подать заявку, посмотреть демо и перейти к работе с клубом.")}
    <section class="sb-wrap sb-faq">
        <div>{answers}</div>
        <aside class="sb-card"><h2>Не нашли ответ?</h2><p>Расскажите о клубе в анкете. Мы свяжемся с вами по почте.</p>{_cta()}</aside>
    </section>"""


def render_sport_business_page(user=None, *, page="home", success=False, module="", estimate=""):
    label = "Больше спорта. Меньше рутины" if page == "home" else NAVIGATION[page][0]
    navigation = "".join(
        '<a href="{}"{}>{}</a>'.format(url, ' aria-current="page"' if current == page else "", name)
        for current, (name, url) in NAVIGATION.items()
    )
    screens = {"home": _home, "features": lambda: _features(module),
               "pricing": lambda: _pricing(estimate), "partners": _partners, "faq": _faq}
    confirmation = (
        f'<div class="sb-wrap sb-notice" role="status"><strong>Заявка на подключение клуба принята!</strong>'
        f'<p>Мы свяжемся с вами по почте из заявки. До согласования заказа доступно <a href="{DEMO}">демо кабинета</a>.</p></div>'
    ) if success else ""
    return f"""<!doctype html>
<html lang="ru">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>{label} · Для клубов | Руми Спорт</title>
    <meta name="description" content="Руми Спорт для клубов. Страница клуба, онлайн-запись, расписание и кабинет команды.">
    {get_base_styles()}
</head>
<body class="sport-directory rumi-sport">
    {render_header("sport_business", user)}
    <main class="sb-public">
        <div class="sb-nav-bar"><div class="sb-wrap sb-nav-inner">
            <nav aria-label="Для клубов">{navigation}</nav>
            <a class="btn-primary sb-cta" href="{APPLICATION}">Подключить клуб</a>
        </div></div>
        {confirmation}
        {screens[page]()}
        {_final_call()}
    </main>
    {render_footer(user, sport=True)}
</body>
</html>"""
