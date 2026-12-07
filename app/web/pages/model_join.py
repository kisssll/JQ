# app/web/pages/model_join.py
"""«Стать моделью» — бесплатная форма включения статуса и редактирования
анкеты (идемпотентно, одна и та же страница/эндпоинт).

Анкета устроена как визард «по одному вопросу за раз» (как в анкетах
знакомств) — фото, о себе и категории услуг. Категории — то же самое поле
model_looking_for, что и раньше: чекбоксы на сабмите схлопываются в строку
через запятую, а при редактировании восстанавливаются эвристикой
match_category_slugs.
"""
from app.services.uploads import MAX_UPLOAD_BYTES
from app.web.cities import city_options_html
from app.web.components.escaping import e

from app.web.components.header import render_header
from app.web.components.footer import render_footer
from app.web.components.styles import get_base_styles
from app.web.components.icons import ICON_CAMERA
from app.web.service_categories import SERVICE_CATEGORY_GROUPS, match_category_slugs


def render_model_join_page(user, error: str | None = None, photos: list[dict] | None = None) -> str:
    is_model = bool(getattr(user, "is_model", False))
    title = "Редактировать анкету модели" if is_model else "Стать моделью"
    submit_label = "Сохранить" if is_model else "Стать моделью"

    error_html = ""
    if error:
        error_html = f'<div class="profile-alert profile-alert-error">{e(error)}</div>'

    photo = getattr(user, "model_photo_url", None) or ""
    bio = getattr(user, "model_bio", "") or ""
    city = getattr(user, "city", "") or ""
    looking_for = getattr(user, "model_looking_for", "") or ""
    selected_slugs = set(match_category_slugs(looking_for)) if looking_for else set()

    gallery_cards = "".join(
        f'<div class="model-gallery-item" data-photo-id="{p["id"]}">'
        f'<img src="{e(p["url"])}" alt="" loading="lazy">'
        f'<button type="button" aria-label="Удалить фото из галереи">&times;</button>'
        f'</div>'
        for p in (photos or [])
    )

    category_options = "".join(
        f'<label class="category-option mj-category-option" data-slug="{slug}">'
        f'<input type="checkbox" name="model-category" value="{slug}" data-label="{e(label)}"'
        f'{" checked" if slug in selected_slugs else ""}> {e(label)}</label>'
        for slug, label, _kw in SERVICE_CATEGORY_GROUPS
    )

    categories_button = f'<button type="submit" class="mj-next-btn">{submit_label}</button>'

    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>{title} | Руми</title>
    {get_base_styles()}
</head>
<body>
    {render_header("model", user)}

    <main class="main-content model-join-main">
        <h1 style="margin-bottom:0.5rem">{ICON_CAMERA} {title}</h1>
        <p class="text-muted" style="margin-bottom:1.5rem">Участие в моделинге бесплатное. Заполните анкету, чтобы мастера могли приглашать вас на отработку техник.</p>
        {f'<a class="mj-cabinet-link" href="/model/dashboard">← Кабинет модели</a>' if is_model else ""}
        {error_html}

        <form id="modelJoinForm" class="card" style="padding:1.5rem" enctype="multipart/form-data">
            <div class="mj-progress-label" id="mjProgressLabel"></div>
            <div class="mj-progress-track"><div class="mj-progress-fill" id="mjProgressFill"></div></div>

            <div class="mj-step" data-step="photo">
                <div class="mj-step-h"><span class="mj-step-num">1</span><h2>Ваше фото</h2></div>
                <p class="mj-hint">Мастера в первую очередь смотрят на фото анкеты — выберите чёткое, где хорошо видно лицо и причёску.</p>
                <div class="mj-photo-row">
                    <div class="mj-photo-placeholder">
                        {ICON_CAMERA}
                        <img id="modelJoinPreview" src="{e(photo)}" alt="Фото анкеты"{"" if photo else " hidden"}>
                    </div>
                    <div>
                        <button type="button" id="modelJoinChoose" class="btn-outline">Выбрать фото</button>
                        <input type="file" id="modelJoinPhoto" name="photo" accept="image/*" hidden>
                        <p id="modelJoinPhotoStatus" class="mj-feedback" role="status">{"Фото сохранено" if photo else ""}</p>
                    </div>
                </div>
                <div id="model-city" class="mj-city">
                    <label class="r-field__label" for="modelJoinCity">Город</label>
                    <select id="modelJoinCity" name="city" class="r-input custom-select city-select">
                        <option value="" disabled{" selected" if not city else ""}>Выберите город</option>{city_options_html(city)}
                    </select>
                    <p class="mj-feedback">Этот же город используется в настройках аккаунта.</p>
                </div>
                <div class="mj-step-actions">
                    <button type="button" class="mj-next-btn mj-next" data-next="bio">Далее</button>
                </div>
            </div>

            <div class="mj-step" data-step="bio" style="display:none">
                <button type="button" class="mj-back-btn mj-back" data-to="photo">← Назад</button>
                <div class="mj-step-h"><span class="mj-step-num">2</span><h2>О себе</h2></div>
                <p class="mj-hint">Расскажите про рост, особенности внешности, опыт съёмок или тестовых работ — это первое, что читают мастера.</p>
                <textarea name="bio" rows="4" placeholder="Расскажите о себе — рост, особенности внешности, опыт..." style="width:100%;padding:0.6rem;border:1px solid var(--color-border);border-radius:var(--radius-8)">{e(bio)}</textarea>
                <div class="mj-step-actions">
                    <button type="button" class="mj-next-btn mj-next" data-next="categories">Далее</button>
                </div>
            </div>

            <div class="mj-step" data-step="categories" style="display:none">
                <button type="button" class="mj-back-btn mj-back" data-to="bio">← Назад</button>
                <div class="mj-step-h"><span class="mj-step-num">3</span><h2>Какие услуги вам интересны</h2></div>
                <p class="mj-hint">Отметьте направления, в которых хотите быть моделью, — мастера чаще приглашают по совпадающим категориям.</p>
                <div class="mj-category-grid">{category_options}</div>
                <textarea name="looking_for" id="modelLookingFor" style="display:none">{e(looking_for)}</textarea>
                <div class="mj-step-actions">
                    {categories_button}
                </div>
            </div>
            <p id="modelJoinError" class="mj-feedback mj-error" role="alert"></p>
        </form>

        <div id="model-gallery" class="card" style="padding:1.5rem;margin-top:1rem">
            <h3 style="margin-bottom:0.5rem">Галерея (до 6 фото)</h3>
            <p class="text-muted" style="font-size:0.85rem;margin-bottom:1rem">Салоны увидят эти фото в вашей анкете — чем больше ракурсов, тем лучше.</p>
            <div id="modelGalleryGrid" class="model-gallery-grid">{gallery_cards}</div>
            <button type="button" id="modelGalleryChoose" class="btn-outline" style="margin-top:0.75rem">+ Добавить фото</button>
            <input type="file" id="modelGalleryInput" accept="image/*" multiple hidden>
            <p id="modelGalleryStatus" class="mj-feedback" role="status"></p>
        </div>
    </main>
    {render_footer(user)}

    <style>
        .model-join-main {{ padding:calc(var(--site-header-height, 60px) + 1.5rem) 1.5rem 3rem; max-width:760px; margin:0 auto; box-sizing:border-box }}
        .mj-cabinet-link {{ display:inline-block; margin-bottom:1rem; color:var(--color-accent-text) }}
        .mj-photo-row {{ display:flex; align-items:center; gap:1rem }}
        .mj-photo-placeholder {{ position:relative; flex:none; width:96px; height:96px; display:grid; place-items:center; overflow:hidden; border-radius:50%; background:var(--color-surface-alt); color:var(--color-muted) }}
        .mj-photo-placeholder img {{ position:absolute; inset:0; width:100%; height:100%; object-fit:cover }}
        .mj-feedback {{ margin:0.5rem 0 0; font-size:0.85rem; color:var(--color-muted) }}
        .mj-feedback:empty {{ display:none }}
        .mj-error {{ color:var(--color-danger) }}
        #modelJoinForm, #model-city, #model-gallery {{ scroll-margin-top:calc(var(--site-header-height, 60px) + 1rem) }}
        .mj-city {{ margin-top:1rem; max-width:24rem }}
        .mj-city select {{ width:100% }}
        .model-gallery-grid {{ display:flex; flex-wrap:wrap; gap:0.75rem }}
        .model-gallery-item {{ position:relative; width:96px; height:96px }}
        .model-gallery-item img {{ width:100%; height:100%; object-fit:cover; border-radius:var(--radius-16) }}
        .model-gallery-item button {{ position:absolute; top:-0.4rem; right:-0.4rem; width:1.5rem; height:1.5rem; border-radius:50%; border:none; background:var(--color-danger); color:var(--color-on-status); cursor:pointer; font-size:0.9rem; line-height:1 }}
        .mj-progress-label {{ font-size:0.8rem; color:var(--color-muted); margin-bottom:0.5rem }}
        .mj-progress-track {{ height:4px; background:var(--color-border); border-radius:var(--radius-8); overflow:hidden; margin-bottom:1.5rem }}
        .mj-progress-fill {{ height:100%; width:0; background:var(--color-primary); transition:width 0.25s ease }}
        .mj-step-h {{ display:flex; align-items:center; gap:0.6rem; margin:0 0 0.5rem }}
        .mj-step-num {{ width:26px; height:26px; border-radius:50%; background:var(--color-primary); color:var(--color-on-dark); font-size:0.8rem; font-weight:700; display:flex; align-items:center; justify-content:center; flex-shrink:0 }}
        .mj-step-h h2 {{ font-size:1.05rem; margin:0; font-weight:600 }}
        .mj-hint {{ color:var(--color-muted); font-size:0.85rem; margin:0 0 0.9rem }}
        .mj-back-btn {{ background:none; border:none; color:var(--color-muted); cursor:pointer; padding:0; margin-bottom:0.75rem; font-size:0.85rem }}
        .mj-back-btn:hover {{ color:var(--color-accent-text) }}
        .mj-step-actions {{ display:flex; gap:0.75rem; margin-top:1.25rem }}
        /* Явные inline-подобные значения (с фолбэком у var()) вместо общих
           .btn-primary/.btn-outline — кнопки шагов визарда не должны зависеть
           от того, что где-то ещё на странице переопределит эти классы. */
        .mj-next-btn {{
            display:inline-flex; align-items:center; justify-content:center;
            background:linear-gradient(135deg, var(--color-primary), var(--color-accent-hover));
            color:var(--color-on-dark) !important; padding:10px 24px; border-radius:var(--radius-pill); border:none;
            font-weight:600; font-size:0.95rem; cursor:pointer; opacity:1; visibility:visible;
        }}
        .mj-next-btn:hover {{ opacity:0.92 }}
        .mj-category-grid {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(11rem,1fr)); gap:0.5rem }}
        .mj-category-option {{ border:1px solid var(--color-border); border-radius:var(--radius-16); white-space:normal }}
        .mj-category-option:has(input:checked) {{ border-color:var(--color-primary); background:color-mix(in srgb, var(--color-primary) 8%, transparent) }}

    </style>

    <script>
    (function() {{
        const photoInput = document.getElementById('modelJoinPhoto');
        const preview = document.getElementById('modelJoinPreview');
        const photoStatus = document.getElementById('modelJoinPhotoStatus');
        const photoChoose = document.getElementById('modelJoinChoose');
        const error = document.getElementById('modelJoinError');
        const savedPhoto = preview.getAttribute('src');
        preview.addEventListener('load', () => {{ preview.hidden = false; }});
        preview.addEventListener('error', () => {{ preview.hidden = true; }});
        photoChoose.addEventListener('click', () => photoInput.click());
        photoInput.addEventListener('change', function() {{
            const file = photoInput.files[0];
            if (!file) return;
            error.textContent = '';
            if (file.size > {MAX_UPLOAD_BYTES}) {{
                photoInput.value = '';
                preview.src = savedPhoto;
                preview.hidden = !savedPhoto;
                photoStatus.textContent = 'Файл больше 5 МБ. Выберите другое фото.';
                return;
            }}
            photoStatus.textContent = 'Фото выбрано. Оно загрузится при сохранении анкеты.';
            const reader = new FileReader();
            reader.onload = () => {{
                if (photoInput.files[0] !== file) return;
                preview.src = reader.result;
            }};
            reader.readAsDataURL(file);
        }});

        async function responseData(response) {{
            const data = await response.json().catch(() => ({{}}));
            if (response.status === 401) throw new Error('Войдите снова и повторите сохранение.');
            if (!response.ok) {{
                throw new Error(typeof data.detail === 'string' ? data.detail : 'Ошибка сохранения.');
            }}
            return data;
        }}

        const galleryInput = document.getElementById('modelGalleryInput');
        const galleryGrid = document.getElementById('modelGalleryGrid');
        const galleryChoose = document.getElementById('modelGalleryChoose');
        const galleryStatus = document.getElementById('modelGalleryStatus');
        galleryChoose.addEventListener('click', () => galleryInput.click());
        galleryInput.addEventListener('change', async function() {{
            if (!galleryInput.files.length) return;
            const formData = new FormData();
            for (const file of galleryInput.files) formData.append('files', file);
            galleryChoose.disabled = true;
            galleryStatus.textContent = 'Загружаем фото…';
            try {{
                const res = await fetch('/api/v1/upload/model/photo', {{ method: 'POST', body: formData }});
                const data = await responseData(res);
                for (const photo of data.photos) {{
                    const card = document.createElement('div');
                    card.className = 'model-gallery-item';
                    card.dataset.photoId = photo.id;
                    const image = document.createElement('img');
                    image.src = photo.url;
                    image.alt = '';
                    const remove = document.createElement('button');
                    remove.type = 'button';
                    remove.textContent = '×';
                    remove.setAttribute('aria-label', 'Удалить фото из галереи');
                    card.append(image, remove);
                    galleryGrid.append(card);
                }}
                const saved = data.photos.length === 1 ? 'Фото сохранено.' : 'Сохранено фото: ' + data.photos.length + '.';
                galleryStatus.textContent = data.errors.length ? saved + ' ' + data.errors[0].detail : saved;
            }} catch (err) {{
                const detail = err instanceof TypeError ? 'Проверьте интернет.' : err.message;
                galleryStatus.textContent = detail + ' Выберите фото и попробуйте ещё раз.';
            }} finally {{
                galleryChoose.disabled = false;
                galleryInput.value = '';
            }}
        }});

        galleryGrid.addEventListener('click', async function(event) {{
            const btn = event.target.closest('button');
            if (!btn) return;
            const card = btn.closest('.model-gallery-item');
            btn.disabled = true;
            try {{
                const res = await fetch('/api/v1/upload/model/photo/' + card.dataset.photoId + '/delete', {{ method: 'POST' }});
                await responseData(res);
                card.remove();
                galleryStatus.textContent = 'Фото удалено.';
            }} catch (err) {{
                galleryStatus.textContent = 'Не удалось удалить фото. Попробуйте ещё раз.';
                btn.disabled = false;
            }}
        }});

        const form = document.getElementById('modelJoinForm');
        const steps = Array.from(form.querySelectorAll('.mj-step'));
        const stepIds = steps.map(s => s.dataset.step);
        const progressFill = document.getElementById('mjProgressFill');
        const progressLabel = document.getElementById('mjProgressLabel');

        function goToStep(id) {{
            const idx = stepIds.indexOf(id);
            if (idx === -1) return;
            steps.forEach(s => {{ s.style.display = (s.dataset.step === id ? '' : 'none'); }});
            progressFill.style.width = ((idx + 1) / stepIds.length * 100) + '%';
            progressLabel.textContent = 'Шаг ' + (idx + 1) + ' из ' + stepIds.length;
            form.scrollIntoView({{ behavior: 'smooth', block: 'start' }});
        }}

        form.querySelectorAll('.mj-next').forEach(btn => {{
            btn.addEventListener('click', () => goToStep(btn.dataset.next));
        }});
        form.querySelectorAll('.mj-back').forEach(btn => {{
            btn.addEventListener('click', () => goToStep(btn.dataset.to));
        }});
        progressFill.style.width = (100 / stepIds.length) + '%';
        progressLabel.textContent = 'Шаг 1 из ' + stepIds.length;

        const categories = form.querySelectorAll('input[name="model-category"]');
        const lookingFor = document.getElementById('modelLookingFor');
        categories.forEach(box => {{
            box.addEventListener('change', () => {{
                lookingFor.value = Array.from(categories)
                    .filter(category => category.checked)
                    .map(category => category.dataset.label)
                    .join(', ');
            }});
        }});

        form.addEventListener('submit', async function(event) {{
            event.preventDefault();
            const btn = form.querySelector('button[type="submit"]');
            if (btn.disabled) return;
            const formData = new FormData(form);
            const replacingPhoto = photoInput.files.length > 0;
            btn.disabled = true;
            photoChoose.disabled = true;
            error.textContent = '';
            try {{
                const res = await fetch('/api/v1/model-matching/profile', {{ method: 'POST', body: formData }});
                const data = await responseData(res);
                if (data.status !== 'ok') throw new Error('Сервер не подтвердил сохранение.');
                const photoSaved = replacingPhoto && data.model_photo_url;
                window.location.href = '/model/dashboard?saved=' + (photoSaved ? 'photo' : 'profile');
            }} catch (err) {{
                const detail = err instanceof TypeError ? 'Проверьте интернет.' : err.message;
                error.textContent = 'Не удалось сохранить анкету. ' + detail + ' Нажмите «{submit_label}», чтобы повторить.';
                btn.disabled = false;
                photoChoose.disabled = false;
            }}
        }});

    }})();
    </script>
</body>
</html>"""
