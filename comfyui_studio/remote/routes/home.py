"""
GET `/` и GET `/remote/home` -- домашняя страница "терминала" (этап 4
дорожной карты, §0.3 "модель терминала"): список "апп" из
`apps_registry.py`, отдаётся самим процессом Remote (не Imagine) -- по
сути, "рабочий стол" телефона.

Простая серверная HTML-строка вместо шаблонизатора (Jinja2 и т.п.) --
страница из одного экрана с несколькими плитками не оправдывает новую
зависимость только ради неё; если апп станет больше и разметка
усложнится, тогда и стоит заводить настоящие шаблоны.

И эта страница, И reverse-proxy к Imagine (`imagine_proxy.py`)
защищены одной и той же проверкой `proxy_auth.resolve_device_and_token`
(не `auth.require_device`, как у остального REST API этого пакета) --
см. её докстринг про то, почему обычному браузеру (а не только
Android) нужны ещё query-параметр и cookie в дополнение к заголовку
Authorization.

НОВОЕ (этап "Запуск приложений через Remote", между этапами 6 и 6.5
дорожной карты): раньше плитка появлялась только для уже запущенных
приложений (см. историю list_available_apps в apps_registry.py) -- с
телефона нельзя было даже увидеть Imagine, пока его не запускали
вручную через Studio. Теперь показываются ВСЕ зарегистрированные
приложения; для незапущенных и умеющих стартовать через Remote (см.
RemoteApp.start_fn) -- кнопка "Запустить" вместо ссылки, дергающая
`POST /apps/{id}/start` (см. routes/apps.py) через
`window.__REMOTE_TOKEN__` в заголовке Authorization (обычный fetch()
умеет ставить заголовки -- в отличие от WebSocket-хендшейка, см.
proxy_auth.py, ограничение здесь не действует) и затем опрашивающая
`GET /apps` каждые несколько секунд, пока статус не станет "running".

НОВОЕ (живая просьба: "запустить с телефона можем, а выключить нет" +
"чтобы на ПК не появлялись фантомные процессы от предыдущих сессий"):
кнопка "Выключить сервер" внизу страницы -- дергает
`POST /api/v1/remote/system/stop-server` (см. routes/system.py), тот же
`window.__REMOTE_TOKEN__` в заголовке. Останавливает и Imagine, и сам
ComfyUI через `taskkill /F /T /PID` по всему дереву процессов (см.
comfy_launcher.stop_comfyui()/app_launcher.stop_imagine()) -- не просто
верхний процесс-обёртку, оставляющий реальный ComfyUI сиротой.
"""

from __future__ import annotations

import asyncio
from html import escape

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse

from ...shared_theme import read_appearance
from ...studio_appearance import INTERFACE_MODES, LEGACY, UI_ASSETS
from ...web_common import static_dir
from ..apps_registry import RemoteApp, list_all_apps
from ..proxy_auth import resolve_device_and_token, set_token_cookie

router = APIRouter()

_UNAUTHORIZED_HTML = """<!DOCTYPE html>
<html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ComfyUI Studio</title></head>
<body style="font-family:sans-serif; padding:2rem;">
<h1>Нужен токен</h1>
<p>Откройте эту ссылку с <code>?token=...</code> -- токен выдаётся при
сопряжении телефона в разделе «Удалённый доступ» настроек Studio.</p>
</body></html>"""


def _render_tile(app: RemoteApp) -> str:
    status = app.status_fn() if app.status_fn else "stopped"
    name = escape(app.name)
    app_id = escape(app.id)
    if status == "running":
        return f'<a class="tile" data-app-id="{app_id}" href="{escape(app.path)}">{name}</a>\n'
    if status == "starting":
        return (
            f'<div class="tile tile-pending" data-app-id="{app_id}" data-app-status="starting">'
            f'{name} <span class="hint">запускается…</span></div>\n'
        )
    if app.start_fn is not None:
        # НОВОЕ (автозапуск ComfyUI): если предыдущая попытка запуска
        # оборвалась асинхронной ошибкой (ComfyUI не поднялся вовремя,
        # упал сразу после старта и т.п. -- см. app_launcher.imagine_last_error()),
        # статус к этому моменту уже вернулся к "stopped" (см.
        # pollUntilRunning ниже -- перезагружает страницу и на "running",
        # И на "stopped"), но сама ошибка ещё жива -- показываем её под
        # кнопкой, а не молча предлагаем нажать "Запустить" заново без
        # объяснения, что пошло не так в прошлый раз.
        error = app.error_fn() if app.error_fn else None
        error_html = f'<div class="tile-error">{escape(error)}</div>' if error else ""
        return (
            f'<button class="tile tile-startable" data-app-id="{app_id}" '
            f'onclick="startApp(this)">{name} <span class="hint">запустить</span></button>\n'
            f'{error_html}\n'
        )
    # Зарегистрировано только для отображения статуса -- запускать
    # с телефона пока нечем (см. RemoteApp.start_fn), и оно сейчас не
    # запущено -- честно показываем как недоступное, без действия.
    return f'<div class="tile tile-disabled">{name} <span class="hint">недоступно</span></div>\n'


def _render_pc_fields() -> str:
    return "".join(
        f'<div><dt>{label}</dt><dd id="pc-{name}">—</dd></div>'
        for name, label in (
            ("cpu", "CPU"), ("ram", "RAM"), ("gpu", "Видеокарта"), ("gpu-util", "Нагрузка GPU"),
            ("gpu-temp", "Температура GPU"), ("vram", "VRAM"), ("running", "Выполняется"),
            ("pending", "Ожидает"), ("completed", "Готово за сессию"), ("eta", "Осталось (ETA)"),
        )
    )


def _render_home_html(apps: list[RemoteApp], token: str) -> str:
    appearance = read_appearance()
    theme = escape(appearance["theme"] or "GitHub Dark")
    motion = "on" if appearance["motion"] else "off"
    active_mode = appearance["interface"]
    interface_attr = f' data-interface="{active_mode}"' if active_mode != LEGACY else ""
    if apps:
        tiles = "".join(_render_tile(app) for app in apps)
    else:
        tiles = '<p class="empty">Нет зарегистрированных приложений.</p>'
    modes = "".join(
        f'<option value="{mode}"{" selected" if mode == active_mode else ""}>{label}</option>'
        for mode, label in INTERFACE_MODES.items()
    )

    # window.__REMOTE_TOKEN__ -- см. §0.3, вариант 2 (используется и
    # проксируемым JS-фронтендом Imagine для WS, и теперь этой же
    # страницей для запроса запуска приложений, см. startApp() ниже).
    return f"""<!DOCTYPE html>
<html lang="ru" data-theme="{theme}" data-studio-motion="{motion}"{interface_attr}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ComfyUI Studio</title>
<link rel="stylesheet" href="/remote/ui/themes.css">
<link rel="stylesheet" href="/remote/ui/studio_themes.css">
<link rel="stylesheet" href="/remote/ui/home.css">
<script src="/remote/ui/background_poll.js" defer></script>
<script src="/remote/ui/home.js" defer></script>
<style>
  body {{ font-family: sans-serif; background:var(--bg, #111); color:var(--text, #eee); margin:0; padding:2rem; }}
  h1 {{ font-size:1.3rem; font-weight:600; }}
  .tile {{ display:block; width:100%; box-sizing:border-box; text-align:left;
           padding:1.25rem; margin-bottom:1rem; background:var(--bg-panel, #222); border:none;
           border-radius:.5rem; color:var(--text, #fff); text-decoration:none; font-size:1.1rem;
           font-family:inherit; }}
  .tile:active {{ background:var(--bg-raised, #333); }}
  .tile-startable {{ cursor:pointer; }}
  .tile-pending, .tile-disabled {{ color:var(--text-muted, #aaa); }}
  .tile-error {{ color:#e5484d; font-size:.85rem; margin:-.75rem 0 1rem; padding:0 .25rem; }}
  .hint {{ color:var(--text-muted, #999); font-size:.85rem; }}
  .empty {{ color:var(--text-muted, #999); }}
  .server-actions {{ margin-top:2rem; padding-top:1rem; border-top:1px solid var(--border, #333); }}
  .tile-danger {{ background:transparent; border:1px solid #e5484d; color:#e5484d;
                   cursor:pointer; }}
  .tile-danger:active {{ background:#2a1616; }}
  .tile-danger:disabled {{ opacity:.5; cursor:default; }}
</style>
<script>window.__REMOTE_TOKEN__ = {token!r};</script>
</head>
<body>
<header class="home-header">
  <h1>ComfyUI Studio</h1>
  <a class="appearance-link" href="#appearance" id="appearance-link">Внешний вид</a>
</header>
<main class="home-main">
<details id="appearance" class="appearance">
  <summary>Внешний вид</summary>
  <label for="home-interface">Интерфейс Studio</label>
  <select id="home-interface" disabled>{modes}</select>
  <p class="appearance-hint">Оформление задаётся в настройках лаунчера на ПК.</p>
  <label class="motion-setting"><input type="checkbox" id="home-motion" checked> Анимации новых интерфейсов</label>
</details>
<section id="workspace" class="modern glass-only">
  <div class="workspace-copy">
    <p>Рабочая станция</p>
    <h2>Город под стеклом</h2>
    <a class="station-link" href="#pc-status"><span class="signal" aria-hidden="true"></span><span id="station-link-text">Состояние ПК</span></a>
  </div>
</section>
<section id="terminal" class="modern terminal-only" aria-labelledby="terminal-title">
  <h2 id="terminal-title">Терминал Studio</h2>
  <ol id="station-log" aria-label="Журнал событий станции"></ol>
</section>
<section id="tools">
<h2 class="modern">Инструменты</h2>
<div id="tiles">
{tiles}
</div>
</section>
<section id="pc-status" class="modern" aria-labelledby="pc-status-title">
  <header>
    <h2 id="pc-status-title">Состояние ПК</h2>
    <p id="pc-connection" data-state="loading" aria-live="polite"><span class="pc-radar" aria-hidden="true"></span><span id="pc-connection-text">Подключение к ПК…</span></p>
  </header>
  <ul id="pc-diagnostics" aria-label="Диагностика">
    <li id="pc-check-pc" data-ready="false"><span aria-hidden="true">○</span> Связь с ПК</li>
    <li id="pc-check-comfy" data-ready="false"><span aria-hidden="true">○</span> ComfyUI</li>
    <li id="pc-check-history" data-ready="false"><span aria-hidden="true">○</span> История очереди</li>
  </ul>
  <dl id="pc-metrics">{_render_pc_fields()}</dl>
  <div id="pc-steps" hidden>
    <div id="pc-chip" class="studio-step-chip" aria-hidden="true"><div class="studio-step-chip__body"><span id="pc-chip-percent"></span></div></div>
    <div id="pc-step-label"></div>
    <progress id="pc-step-progress" class="studio-step-progress" aria-label="Шаги генерации" value="0" max="100"></progress>
  </div>
</section>
<div class="server-actions">
  <button id="stopServerBtn" class="tile tile-danger" onclick="stopServer()">
    Выключить сервер <span class="hint" id="stopServerHint"></span>
  </button>
</div>
</main>
<nav class="modern home-nav" aria-label="Разделы Studio">
  <a href="#tools">Инструменты</a>
  <a href="#pc-status">Состояние ПК</a>
  <a href="#appearance">Внешний вид</a>
</nav>
<script>
// Кнопка "Запустить" -- POST /apps/{{id}}/start с Bearer-заголовком
// (обычный fetch умеет заголовки, в отличие от WS-хендшейка), затем
// опрос GET /apps раз в 2с, пока статус не станет "running" -- тогда
// просто перезагружаем страницу, сервер сам отрисует уже ссылку.
//
// НОВОЕ: при неуспехе (напр. "ComfyUI не запущен" из app_launcher.py)
// показываем ИМЕННО текст detail от сервера, а не общее "ошибка" --
// без этого сообщение вида "откройте ComfyUI Studio на ПК и нажмите
// Старт" до пользователя просто не доходило (см. живой баг: Imagine
// открывался, но не работал, а телефон не объяснял почему).
async function startApp(button) {{
    const appId = button.dataset.appId;
    button.disabled = true;
    button.dataset.appStatus = 'starting';
    button.querySelector('.hint').textContent = 'запускается…';
    try {{
        const resp = await fetch('/api/v1/remote/apps/' + appId + '/start', {{
            method: 'POST',
            headers: {{ 'Authorization': 'Bearer ' + window.__REMOTE_TOKEN__ }},
        }});
        if (!resp.ok) {{
            let detail = 'сервер отклонил запуск (' + resp.status + ')';
            try {{
                const body = await resp.json();
                if (body && body.detail) {{ detail = body.detail; }}
            }} catch (e) {{
                // тело не JSON -- оставляем общий текст выше
            }}
            button.disabled = false;
            delete button.dataset.appStatus;
            button.querySelector('.hint').textContent = detail;
            return;
        }}
    }} catch (e) {{
        button.disabled = false;
        delete button.dataset.appStatus;
        button.querySelector('.hint').textContent = 'нет соединения, повторите';
        return;
    }}
    pollUntilRunning(appId);
}}

async function pollUntilRunning(appId) {{
    try {{
        const resp = await fetch('/api/v1/remote/apps', {{
            headers: {{ 'Authorization': 'Bearer ' + window.__REMOTE_TOKEN__ }},
        }});
        const apps = await resp.json();
        const app = apps.find(a => a.id === appId);
        // "running" -- готово; "stopped" -- цепочка запуска оборвалась
        // асинхронной ошибкой (ComfyUI не поднялся и т.п., см.
        // app_launcher.imagine_last_error()) -- в обоих случаях просто
        // перезагружаем: сервер сам отрисует либо ссылку, либо кнопку
        // "Запустить" с текстом ошибки под ней (см. _render_tile выше).
        // Продолжаем опрос только пока статус остаётся "starting".
        if (app && app.status !== 'starting') {{
            window.location.reload();
            return;
        }}
    }} catch (e) {{
        // сеть моргнула -- просто попробуем ещё раз следующим тиком
    }}
    setTimeout(() => pollUntilRunning(appId), 2000);
}}

// Плитки уже в состоянии "starting" при загрузке страницы (например,
// открыли терминал сразу после нажатия "Запустить") -- тоже начинаем
// опрос сами, не дожидаясь клика.
document.querySelectorAll('.tile-pending').forEach(el => {{
    pollUntilRunning(el.dataset.appId);
}});

// НОВОЕ (живая просьба: "запустить с телефона можем, а выключить нет" +
// "чтобы на ПК не появлялись фантомные процессы от предыдущих сессий")
// -- POST /api/v1/remote/system/stop-server (см. routes/system.py) гасит
// и Imagine, и сам ComfyUI (в этом порядке, см. докстринг эндпоинта).
// confirm() -- та же простая, без зависимостей, схема, что и у
// остального этого файла (без шаблонизатора) -- действие необратимое
// (реальные процессы на ПК), поэтому лишний шаг подтверждения уместен,
// в отличие от startApp() выше.
async function stopServer() {{
    if (!confirm('Выключить ComfyUI и все запущенные приложения на ПК?')) {{
        console.log('stopServer: отменено пользователем');
        return;
    }}
    console.log('stopServer: подтверждено, отправляю запрос');
    const button = document.getElementById('stopServerBtn');
    const hint = document.getElementById('stopServerHint');
    button.disabled = true;
    hint.textContent = 'останавливаю…';
    try {{
        // AbortController -- страховка на случай настоящего зависания
        // (SSH-канал не открылся и не отклонился, а просто молчит) --
        // без этого fetch() мог бы ждать бесконечно с нулевой обратной
        // связью пользователю.
        const controller = new AbortController();
        const timeoutId = setTimeout(() => controller.abort(), 60000);
        const resp = await fetch('/api/v1/remote/system/stop-server', {{
            method: 'POST',
            headers: {{ 'Authorization': 'Bearer ' + window.__REMOTE_TOKEN__ }},
            signal: controller.signal,
        }});
        clearTimeout(timeoutId);
        console.log('stopServer: получен ответ, статус ' + resp.status);
        if (!resp.ok) {{
            let detail = 'сервер отклонил запрос (' + resp.status + ')';
            try {{
                const body = await resp.json();
                if (body && body.detail) {{ detail = body.detail; }}
            }} catch (e) {{
                // тело не JSON -- оставляем общий текст выше
            }}
            console.error('stopServer: сервер ответил ошибкой -- ' + detail);
            button.disabled = false;
            hint.textContent = detail;
            return;
        }}
    }} catch (e) {{
        console.error('stopServer: сетевая ошибка -- ' + e);
        button.disabled = false;
        hint.textContent = e && e.name === 'AbortError' ? 'сервер не ответил за 60с' : 'нет соединения, повторите';
        return;
    }}
    console.log('stopServer: успех, перезагружаю страницу');
    // Перезагружаем -- сервер сам отрисует плитки заново (Imagine снова
    // покажется кнопкой "Запустить", ComfyUI больше не поднят ни для
    // одной из них), та же схема, что и у pollUntilRunning() выше.
    window.location.reload();
}}
</script>
</body>
</html>"""


@router.get("/remote/ui/{asset}", include_in_schema=False)
def home_asset(asset: str) -> FileResponse:
    assets = {
        "home.css": (UI_ASSETS / "home.css", "text/css"),
        "home.js": (UI_ASSETS / "home.js", "text/javascript"),
        "city.png": (UI_ASSETS / "city.png", "image/png"),
        "themes.css": (static_dir("imagine_pony") / "css" / "themes.css", "text/css"),
        "studio_themes.css": (static_dir("web_common") / "css" / "studio_themes.css", "text/css"),
        "background_poll.js": (static_dir("web_common") / "js" / "background_poll.js", "text/javascript"),
    }
    if asset not in assets:
        raise HTTPException(404)
    path, mime = assets[asset]
    return FileResponse(
        path, media_type=mime, headers={"Cache-Control": "no-cache"}
    )


@router.get("/", response_class=HTMLResponse)
@router.get("/remote/home", response_class=HTMLResponse)
async def home(request: Request) -> HTMLResponse:
    resolved = resolve_device_and_token(request)
    if resolved is None:
        return HTMLResponse(_UNAUTHORIZED_HTML, status_code=401)

    _device_id, token = resolved
    # asyncio.to_thread -- та же причина, что и в imagine_proxy.py:
    # _render_home_html() внутри дёргает app.status_fn() для каждой
    # плитки, а тот (см. app_launcher.imagine_status()) синхронно
    # блокирующий (urlopen с таймаутом до 1с). Здесь это не так
    # критично, как было в proxy (эта страница отдаётся один раз на
    # заход в терминал, а не на каждую картинку), но тот же паттерн
    # "блокирующий вызов внутри async def" одинаково не к месту что
    # там, что тут -- не блокировать event loop Remote целиком, пока
    # непонятно, запущен ли Imagine.
    html = await asyncio.to_thread(_render_home_html, list_all_apps(), token)
    response = HTMLResponse(html)
    # НОВОЕ (живой отчёт: кнопка "как будто не появилась" после
    # обновления и перезапуска Remote-процесса) -- без явного заголовка
    # WebView/Chromium вправе показать ранее закэшированную версию этой
    # страницы вместо свежего запроса к серверу при обычной навигации
    # (не принудительном обновлении) -- страница и так целиком
    # динамическая (статусы плиток меняются от запроса к запросу), кэш
    # тут в принципе не нужен.
    response.headers["Cache-Control"] = "no-store"
    if request.query_params.get("token"):
        # Токен пришёл в URL -- закрепляем его в куке (см.
        # proxy_auth.py), чтобы дальнейшая навигация (клик по плитке,
        # подгрузка статики проксируемого апп) обычным браузером не
        # требовала повторно дописывать ?token= в каждый URL вручную.
        set_token_cookie(response, token)
    return response
