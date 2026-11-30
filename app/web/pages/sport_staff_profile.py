"""A separate Sport staff profile, using the shared Rumi identity."""
from html import escape


def render_sport_staff_profile(user, clubs, *, notice: str = "", error: bool = False) -> str:
    name = escape(user.full_name or "")
    phone = escape(user.phone or "")
    message = (f'<p class="notice {"error" if error else "success"}" role="status">{escape(notice)}</p>'
               if notice else "")
    club_cards = "".join(
        f'<article class="club"><span>{escape(club[1])}</span><b>{escape(club[2])}</b>'
        f'<a href="/sport/{escape(club[0], quote=True)}/admin">Панель клуба →</a></article>'
        for club in clubs
    )
    if not club_cards:
        club_cards = '<p>Действующего доступа к панели клуба нет. Регистрация не назначает роль сотрудника.</p>'
    return f'''<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>Профиль · Руми Спорт</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#f2f2f0;color:#111;font:16px/1.5 Arial,sans-serif}}
header{{background:#090909;color:#fff;padding:18px max(20px,calc((100vw - 1060px)/2))}}
header a{{color:#fff;text-decoration:none;font-weight:700}}main{{max-width:1060px;margin:auto;padding:32px 20px 70px}}
h1{{font-size:clamp(30px,5vw,52px);line-height:1.05;margin:0 0 25px}}h2{{margin:0 0 16px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,320px),1fr));gap:18px}}
.card{{background:#fff;border:1px solid #ddd;padding:clamp(20px,3vw,32px)}}
label{{display:grid;gap:6px;margin:16px 0;font-weight:700}}input{{width:100%;min-height:44px;padding:10px;border:1px solid #aaa;font:inherit}}
button,.club a{{display:inline-block;background:#e31810;color:#fff;border:0;padding:13px 20px;font:700 14px Arial,sans-serif;text-decoration:none;cursor:pointer}}
.muted{{color:#666}}.club{{display:grid;gap:7px;border-top:1px solid #ddd;padding:16px 0}}.club a{{justify-self:start}}
.notice{{padding:14px 18px;background:#e4f3e7;margin-bottom:20px}}.notice.error{{background:#ffe5e2}}
</style></head><body><header><a href="/sport">Руми Спорт</a></header>
<main><p class="muted">Руми Спорт / Профиль сотрудника</p><h1>Профиль</h1>{message}
<div class="grid"><section class="card"><h2>Личные данные</h2>
<p>Телефон аккаунта: <strong>{phone}</strong></p>
<form action="/sport/profile" method="post"><label>ФИО
<input name="full_name" required maxlength="100" autocomplete="name" value="{name}"></label>
<button type="submit">Сохранить</button></form></section>
<section class="card"><h2>Доступ к клубам</h2>{club_cards}</section></div></main></body></html>'''
