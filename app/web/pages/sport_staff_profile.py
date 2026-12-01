"""A separate Sport staff profile, using the shared Rumi identity."""
from html import escape


def render_sport_staff_profile(user, clubs, *, notice: str = "", error: bool = False) -> str:
    name = escape(user.full_name or "")
    phone = escape(user.phone or "")
    message = (f'<p class="notice {"error" if error else "success"}" role="status">{escape(notice)}</p>'
               if notice else "")
    club_cards = "".join(
        f'<article class="club"><span>{escape(club[1])}</span><b>{escape(club[2])}</b>'
        f'<a href="/sport/{escape(club[0], quote=True)}/admin">Кабинет клуба →</a></article>'
        for club in clubs
    )
    if not club_cards:
        club_cards = '<p>Действующего доступа к панели клуба нет. Регистрация не назначает роль сотрудника.</p>'
    return f'''<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>Профиль · Руми Спорт</title>
<link rel="stylesheet" href="/static/src/css/design-tokens.css">
<style>
@font-face{{font-family:Manrope;src:url('/static/dist/manrope-cyrillic.woff2') format('woff2');font-weight:100 900;font-display:swap}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--rumi-sport-white);color:var(--rumi-sport-ink);font:16px/1.5 Manrope,Arial,sans-serif}}
header{{background:var(--rumi-sport-ink);color:var(--rumi-sport-white);padding:16px max(20px,calc((100vw - 1060px)/2))}}
header a{{color:var(--rumi-sport-white);text-decoration:none;font-weight:700}}main{{max-width:1060px;margin:auto;padding:20px 20px 48px}}
h1{{font-size:clamp(28px,4vw,40px);line-height:1.15;margin:0 0 18px}}h2{{font-size:20px;margin:0 0 12px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,320px),1fr));gap:18px}}
.card{{background:var(--rumi-sport-white);border:1px solid var(--rumi-sport-profile-line);border-radius:var(--radius-16);padding:clamp(18px,3vw,24px)}}
label{{display:grid;gap:6px;margin:16px 0;font-weight:700}}input{{width:100%;min-height:44px;padding:10px;border:1px solid var(--rumi-sport-profile-input-line);border-radius:var(--radius-8);background:var(--rumi-sport-profile-input);color:var(--rumi-sport-ink);font:inherit}}
button,.club a{{display:inline-block;background:var(--rumi-sport-profile-action);color:var(--rumi-sport-white);border:0;border-radius:var(--radius-8);padding:13px 20px;font:700 14px Manrope,Arial,sans-serif;text-decoration:none;cursor:pointer}}
button:hover,.club a:hover{{background:var(--rumi-sport-profile-action-hover)}}button:focus-visible,.club a:focus-visible{{outline:3px solid var(--rumi-sport-profile-focus);outline-offset:2px}}
.muted{{color:var(--rumi-sport-profile-muted);font-size:13px;margin:0 0 10px}}.club{{display:grid;gap:7px;border-top:1px solid var(--rumi-sport-profile-line);padding:16px 0}}.club a{{justify-self:start}}
.notice{{padding:14px 18px;background:var(--rumi-sport-profile-success);margin-bottom:20px}}.notice.error{{background:var(--rumi-sport-profile-error)}}
</style></head><body><header><a href="/sport">Руми Спорт</a></header>
<main><p class="muted">Руми Спорт / Профиль сотрудника</p><h1>Профиль</h1>{message}
<div class="grid"><section class="card"><h2>Личные данные</h2>
<p>Телефон аккаунта: <strong>{phone}</strong></p>
<form action="/sport/profile" method="post"><label>ФИО
<input name="full_name" required maxlength="100" autocomplete="name" value="{name}"></label>
<button type="submit">Сохранить</button></form></section>
<section class="card"><h2>Доступ к клубам</h2>{club_cards}</section></div></main></body></html>'''
