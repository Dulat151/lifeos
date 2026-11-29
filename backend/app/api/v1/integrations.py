"""Calendar integrations: Google Calendar (OAuth 2.0) and CalDAV (Apple iCloud and other servers), two-way sync.
Without GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET the Google endpoints return 503 with an explanation —
success is never simulated. Sync logic lives in app.services.calendar_sync."""
import hmac
import secrets
from datetime import timedelta

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.config import settings
from app.core.deps import DB, CurrentUser
from app.core.time import utcnow
from app.models import ConnectedAccount, Note, Task
from app.services import connectors as cn
from app.services.caldav import ICLOUD_URL, CalDAVClient, CalDAVError, check_url
from app.services.calendar_sync import (
    SyncError,
    encrypt,
    list_google_calendars,
    sync_account,
    unlink_google_calendars,
)

router = APIRouter(prefix="/integrations", tags=["integrations"])
SCOPE = ("https://www.googleapis.com/auth/calendar.events https://www.googleapis.com/auth/tasks "
         "https://www.googleapis.com/auth/drive.file openid email")
STATE_COOKIE = "lifeos_oauth_state"


def _google_configured() -> bool:
    return bool(settings.google_client_id and settings.google_client_secret)


def _require_google():
    if not _google_configured():
        raise HTTPException(503, "Интеграция Google не настроена: задайте GOOGLE_CLIENT_ID и GOOGLE_CLIENT_SECRET")


def _account(db, user, provider: str) -> ConnectedAccount | None:
    return db.scalar(select(ConnectedAccount).where(ConnectedAccount.user_id == user.id,
                                                    ConnectedAccount.provider == provider))


def _status(acc: ConnectedAccount | None) -> dict:
    meta = (acc.meta or {}) if acc else {}
    return {"connected": bool(acc), "email": acc.external_email if acc else None,
            "last_sync_at": acc.last_sync_at.isoformat() if acc and acc.last_sync_at else None,
            "last_error": meta.get("last_error")}


def _run_sync(db, acc: ConnectedAccount, client: CalDAVClient | None = None) -> dict:
    try:
        stats = sync_account(db, acc, client)
    except SyncError as e:
        db.rollback()
        acc.meta = {**(acc.meta or {}), "last_error": str(e)}
        db.commit()
        raise HTTPException(401 if e.reconnect else 502, str(e)) from None
    db.commit()
    return stats


# Registry of external services. "available" = really implemented; "planned" = shown honestly as not yet
# available (no fake connect button). Adding a service = one entry here + its endpoints; the UI renders the list.
CATALOG = [
    {"id": "google_calendar", "name": "Google Calendar", "category": "calendar", "status": "available",
     "description": "Двусторонняя синхронизация событий, выбор календарей, создание событий в Google из LIFE OS."},
    {"id": "apple_calendar", "name": "Apple iCloud Календарь", "category": "calendar", "status": "available",
     "description": "Двусторонняя синхронизация через CalDAV с паролем приложения Apple. Подходит и для "
                    "Fastmail, Nextcloud, Яндекса."},
    {"id": "google_tasks", "name": "Google Tasks", "category": "tasks", "status": "available",
     "description": "Задачи из Google Tasks появляются в LIFE OS, отметка «выполнено» синхронизируется в обе стороны."},
    {"id": "google_drive", "name": "Google Drive", "category": "files", "status": "available",
     "description": "Сохранение заметок в Google Drive как Google Документов. Доступ только к файлам, созданным LIFE OS."},
    {"id": "telegram", "name": "Telegram", "category": "notifications", "status": "available",
     "description": "Бот присылает напоминания и план на день; сообщение боту становится задачей или заметкой."},
    {"id": "todoist", "name": "Todoist", "category": "tasks", "status": "available",
     "description": "Импорт задач Todoist; выполнение синхронизируется в обе стороны."},
    {"id": "microsoft", "name": "Microsoft To Do и Outlook", "category": "tasks", "status": "available",
     "description": "Задачи Microsoft To Do (выполнение в обе стороны) и события календаря Outlook на 60 дней вперёд."},
    {"id": "notion", "name": "Notion", "category": "notes", "status": "available",
     "description": "Импорт страниц Notion, к которым вы дали доступ, в заметки (папка «Notion»)."},
    {"id": "strava", "name": "Strava", "category": "health", "status": "available",
     "description": "Тренировки из Strava автоматически попадают в «Фитнес» и приносят XP."},
    {"id": "github", "name": "GitHub", "category": "productivity", "status": "available",
     "description": "Ваш вклад на GitHub: коммиты за 30 дней, за год и текущая серия."},
    {"id": "google_keep", "name": "Google Keep", "category": "notes", "status": "import",
     "description": "Импорт заметок из архива Google Takeout. API Keep для личных аккаунтов Google не существует."},
    {"id": "apple_notes", "name": "Apple Notes", "category": "notes", "status": "import",
     "description": "Импорт заметок (скрипт экспорта для Mac или Markdown). У Apple Notes нет веб-API."},
]


@router.get("/catalog")
def catalog(db: DB, user: CurrentUser):
    state = list_integrations(db, user)
    g = _account(db, user, "google")
    out = []
    for it in CATALOG:
        connected, configured, extra = False, True, {}
        pid = it["id"]
        if pid == "google_calendar":
            connected, configured = state["google"]["connected"], state["google"]["configured"]
        elif pid == "apple_calendar":
            connected = state["caldav"]["connected"]
        elif pid in ("google_tasks", "google_drive"):
            scope = cn.GTASKS_SCOPE if pid == "google_tasks" else cn.DRIVE_SCOPE
            configured, connected = _google_configured(), cn.google_has(g, scope)
            extra = {"needs_reconnect": bool(g) and not connected, "email": g.external_email if g else None}
            if pid == "google_tasks" and g:
                extra |= {"last_error": (g.meta or {}).get("tasks_error")}
        elif pid == "telegram":
            acc = _account(db, user, "telegram")
            configured, connected = cn.telegram_configured(), bool(cn.telegram_chat(acc))
            extra = {"email": acc.external_email if connected else None}
        elif pid in cn.PROVIDERS:
            acc = _account(db, user, pid)
            configured, connected = cn.PROVIDERS[pid].configured, bool(acc)
            if acc:
                meta = acc.meta or {}
                extra = {**_status(acc), "stats": meta.get("last_stats"), "github": meta.get("github")}
        out.append({**it, "connected": connected, "configured": configured, **extra})
    return out


@router.get("")
def list_integrations(db: DB, user: CurrentUser):
    g, c = _account(db, user, "google"), _account(db, user, "caldav")
    cmeta = (c.meta or {}) if c else {}
    gmeta = (g.meta or {}) if g else {}
    return {"google": {"configured": _google_configured(), **_status(g),
                       "calendars": gmeta.get("calendars") or (["primary"] if g else []),
                       "write_calendar": gmeta.get("write_calendar") or ("primary" if g else None)},
            "caldav": {**_status(c), "server_url": cmeta.get("server_url"), "calendar_name": cmeta.get("calendar_name")},
            "sync_minutes": settings.calendar_sync_minutes}


# ---------------------------------------------------------------- Google

@router.get("/google/connect")
def google_connect(user: CurrentUser):
    _require_google()
    state = f"{user.id}.{secrets.token_urlsafe(24)}"
    url = str(httpx.URL("https://accounts.google.com/o/oauth2/v2/auth", params={
        "client_id": settings.google_client_id, "redirect_uri": settings.google_redirect, "response_type": "code",
        "scope": SCOPE, "access_type": "offline", "prompt": "consent", "include_granted_scopes": "true",
        "state": state}))
    resp = Response(content=f'{{"url": "{url}"}}', media_type="application/json")
    resp.set_cookie(STATE_COOKIE, state, httponly=True, max_age=600, samesite="lax", secure=settings.cookie_secure)
    return resp


@router.get("/google/callback")
def google_callback(request: Request, db: DB, user: CurrentUser, code: str = "", state: str = "", error: str = ""):
    _require_google()
    if error:
        return RedirectResponse(f"{settings.frontend_url}/settings?google=denied#integrations")
    if not state or state != request.cookies.get(STATE_COOKIE) or not state.startswith(str(user.id)):
        raise HTTPException(400, "Неверный state OAuth")
    r = httpx.post("https://oauth2.googleapis.com/token", timeout=20, data={
        "code": code, "client_id": settings.google_client_id, "client_secret": settings.google_client_secret,
        "redirect_uri": settings.google_redirect, "grant_type": "authorization_code"})
    if r.status_code != 200:
        raise HTTPException(502, "Google отклонил код авторизации")
    tok = r.json()
    if "calendar.events" not in tok.get("scope", ""):
        return RedirectResponse(f"{settings.frontend_url}/settings?google=scope#integrations")
    email = ""
    info = httpx.get("https://openidconnect.googleapis.com/v1/userinfo", timeout=20,
                     headers={"Authorization": f"Bearer {tok['access_token']}"})
    if info.status_code == 200:
        email = info.json().get("email", "")
    acc = _account(db, user, "google")
    if not acc:
        acc = ConnectedAccount(user_id=user.id, provider="google", access_token_enc="", meta={})
        db.add(acc)
    acc.access_token_enc = encrypt(tok["access_token"])
    if tok.get("refresh_token"):
        acc.refresh_token_enc = encrypt(tok["refresh_token"])
    acc.expires_at = utcnow() + timedelta(seconds=int(tok.get("expires_in", 3600)))
    acc.scope = tok.get("scope", "")
    acc.external_email = email
    acc.meta = {**(acc.meta or {}), "last_error": None}
    db.commit()
    try:
        sync_account(db, acc)
        db.commit()
    except Exception as e:  # noqa: BLE001 - connection succeeded; the error is shown in settings
        db.rollback()
        acc.meta = {**(acc.meta or {}), "last_error": str(e)[:300]}
        db.commit()
    resp = RedirectResponse(f"{settings.frontend_url}/settings?google=connected#integrations")
    resp.delete_cookie(STATE_COOKIE)
    return resp


@router.post("/google/sync")
def google_sync(db: DB, user: CurrentUser):
    _require_google()
    acc = _account(db, user, "google")
    if not acc:
        raise HTTPException(404, "Google не подключён")
    return _run_sync(db, acc)


@router.get("/google/calendars")
def google_calendars(db: DB, user: CurrentUser):
    """Calendars of the connected Google account and which of them LIFE OS syncs."""
    _require_google()
    acc = _account(db, user, "google")
    if not acc:
        raise HTTPException(404, "Google не подключён")
    try:
        cals = list_google_calendars(acc)
    except SyncError as e:
        db.commit()
        raise HTTPException(401 if e.reconnect else 502, str(e)) from None
    db.commit()  # token refresh
    m = acc.meta or {}
    return {"calendars": cals, "selected": m.get("calendars") or ["primary"],
            "write_calendar": m.get("write_calendar") or "primary"}


class GoogleCalendarsIn(BaseModel):
    selected: list[str] = Field(min_length=1, max_length=50)
    write_calendar: str = "primary"


@router.put("/google/calendars")
def set_google_calendars(payload: GoogleCalendarsIn, db: DB, user: CurrentUser):
    _require_google()
    acc = _account(db, user, "google")
    if not acc:
        raise HTTPException(404, "Google не подключён")
    try:
        cals = {c["id"]: c for c in list_google_calendars(acc)}
    except SyncError as e:
        raise HTTPException(401 if e.reconnect else 502, str(e)) from None
    selected = list(dict.fromkeys(c for c in payload.selected if c in cals))
    if not selected:
        raise HTTPException(422, "Выберите хотя бы один календарь")
    if payload.write_calendar not in selected or not cals[payload.write_calendar]["writable"]:
        raise HTTPException(422, "Календарь для новых событий должен быть выбран и доступен для записи")
    m = acc.meta or {}
    removed = set(m.get("calendars") or ["primary"]) - set(selected)
    unlink_google_calendars(db, user, removed)
    acc.meta = {**m, "calendars": selected, "write_calendar": payload.write_calendar,
                "calendars_info": {c: {"name": cals[c]["name"], "color": cals[c]["color"],
                                       "writable": cals[c]["writable"]} for c in selected}}
    db.commit()
    stats = _run_sync(db, acc)
    return {"selected": selected, "write_calendar": payload.write_calendar, "removed": sorted(removed), **stats}


@router.delete("/google", status_code=204)
def google_disconnect(db: DB, user: CurrentUser):
    acc = _account(db, user, "google")
    if acc:
        db.delete(acc)
        db.commit()
    return Response(status_code=204)


# ---------------------------------------------------------------- CalDAV (iCloud)

class CalDAVLogin(BaseModel):
    server_url: str = Field(ICLOUD_URL, max_length=500)
    username: str = Field(min_length=1, max_length=320)
    password: str = Field(min_length=1, max_length=200)


class CalDAVConnect(CalDAVLogin):
    calendar_url: str = Field(min_length=1, max_length=1000)
    calendar_name: str = Field("", max_length=200)


def _client(payload: CalDAVLogin) -> CalDAVClient:
    return CalDAVClient(payload.username.strip(), payload.password.strip())


@router.post("/caldav/discover")
def caldav_discover(payload: CalDAVLogin, user: CurrentUser):
    """Checks the login and lists calendars. Nothing is stored."""
    try:
        with _client(payload) as c:
            cals = c.discover(payload.server_url.strip() or ICLOUD_URL)
    except CalDAVError as e:
        raise HTTPException(400, str(e)) from None
    if not cals:
        raise HTTPException(404, "На сервере не найдено календарей с событиями")
    return {"calendars": cals}


@router.post("/caldav")
def caldav_connect(payload: CalDAVConnect, db: DB, user: CurrentUser):
    server = payload.server_url.strip() or ICLOUD_URL
    try:
        check_url(server)
        check_url(payload.calendar_url)
    except CalDAVError as e:
        raise HTTPException(400, str(e)) from None
    if httpx.URL(payload.calendar_url).host.split(".")[-2:] != httpx.URL(server).host.split(".")[-2:]:
        raise HTTPException(400, "Календарь должен быть на том же сервере")
    acc = _account(db, user, "caldav")
    is_new = acc is None
    if is_new:
        acc = ConnectedAccount(user_id=user.id, provider="caldav", access_token_enc="", meta={})
        db.add(acc)
    elif (acc.meta or {}).get("calendar_url") != payload.calendar_url:
        acc.last_sync_at = None  # another calendar: start over
    acc.external_email = payload.username.strip()
    acc.access_token_enc = encrypt(payload.password.strip())
    acc.meta = {"server_url": server, "calendar_url": payload.calendar_url,
                "calendar_name": payload.calendar_name or "Календарь", "last_error": None}
    db.commit()
    try:
        stats = sync_account(db, acc)
    except SyncError as e:
        db.rollback()
        if is_new:
            db.delete(acc)  # do not keep an account whose login does not work
        db.commit()
        raise HTTPException(400, str(e)) from None
    db.commit()
    return stats


@router.post("/caldav/sync")
def caldav_sync(db: DB, user: CurrentUser):
    acc = _account(db, user, "caldav")
    if not acc:
        raise HTTPException(404, "CalDAV-календарь не подключён")
    return _run_sync(db, acc)


@router.delete("/caldav", status_code=204)
def caldav_disconnect(db: DB, user: CurrentUser):
    acc = _account(db, user, "caldav")
    if acc:
        db.delete(acc)
        db.commit()
    return Response(status_code=204)


# ---------------------------------------------------------------- Google Tasks / Drive (same Google account)

def _google_with(db, user, scope: str, name: str) -> ConnectedAccount:
    _require_google()
    acc = _account(db, user, "google")
    if not acc:
        raise HTTPException(409, "Сначала подключите Google")
    if not cn.google_has(acc, scope):
        raise HTTPException(409, f"Нет доступа к {name} — нажмите «Переподключить Google»")
    return acc


@router.post("/google/tasks/sync")
def google_tasks_sync(db: DB, user: CurrentUser):
    acc = _google_with(db, user, cn.GTASKS_SCOPE, "Google Tasks")
    try:
        stats = cn.sync_google_tasks(db, user, acc)
    except SyncError as e:
        db.rollback()
        raise HTTPException(401 if e.reconnect else 502, str(e)) from None
    acc.meta = {**(acc.meta or {}), "tasks_error": None}
    db.commit()
    return stats


@router.post("/google/drive/notes/{note_id}")
def google_drive_export(note_id: str, db: DB, user: CurrentUser):
    acc = _google_with(db, user, cn.DRIVE_SCOPE, "Google Drive")
    note = db.scalar(select(Note).where(Note.id == _uuid(note_id), Note.user_id == user.id, Note.deleted_at.is_(None)))
    if not note:
        raise HTTPException(404, "Заметка не найдена")
    try:
        f = cn.drive_export_note(acc, note)
    except SyncError as e:
        raise HTTPException(401 if e.reconnect else 502, str(e)) from None
    db.commit()  # token may have been refreshed
    return {"id": f.get("id"), "url": f.get("webViewLink")}


def _uuid(v: str):
    import uuid

    try:
        return uuid.UUID(v)
    except ValueError:
        raise HTTPException(404, "Не найдено") from None


# ---------------------------------------------------------------- generic OAuth connectors

def _provider(pid: str) -> cn.Provider:
    p = cn.PROVIDERS.get(pid)
    if not p:
        raise HTTPException(404, "Неизвестная интеграция")
    if not p.configured:
        up = pid.upper()
        raise HTTPException(503, f"Интеграция {p.name} не настроена: задайте {up}_CLIENT_ID и {up}_CLIENT_SECRET")
    return p


@router.get("/oauth/{pid}/connect")
def oauth_connect(pid: str, user: CurrentUser):
    p = _provider(pid)
    state = f"{user.id}.{secrets.token_urlsafe(24)}"
    resp = Response(content=f'{{"url": "{cn.auth_url(p, state)}"}}', media_type="application/json")
    resp.set_cookie(STATE_COOKIE, state, httponly=True, max_age=600, samesite="lax", secure=settings.cookie_secure)
    return resp


@router.get("/oauth/{pid}/callback")
def oauth_callback(pid: str, request: Request, db: DB, user: CurrentUser, code: str = "", state: str = "",
                   error: str = ""):
    p = _provider(pid)
    back = f"{settings.frontend_url}/integrations"
    if error or not code:
        return RedirectResponse(f"{back}?{pid}=denied")
    if not state or state != request.cookies.get(STATE_COOKIE) or not state.startswith(str(user.id)):
        raise HTTPException(400, "Неверный state OAuth")
    acc = _account(db, user, pid)
    if not acc:
        acc = ConnectedAccount(user_id=user.id, provider=pid, access_token_enc="", meta={})
        db.add(acc)
    try:
        tok = cn.exchange_code(p, acc, code)
    except SyncError as e:
        db.rollback()
        raise HTTPException(502, str(e)) from None
    acc.external_email = cn.account_email(p, tok)[:320]
    acc.meta = {**(acc.meta or {}), "last_error": None}
    db.commit()
    try:
        cn.sync_connector(db, acc)
        db.commit()
    except Exception as e:  # noqa: BLE001 - connection succeeded; the error is shown on the card
        db.rollback()
        acc = _account(db, user, pid)
        acc.meta = {**(acc.meta or {}), "last_error": str(e)[:300]}
        db.commit()
    resp = RedirectResponse(f"{back}?{pid}=connected")
    resp.delete_cookie(STATE_COOKIE)
    return resp


@router.post("/oauth/{pid}/sync")
def oauth_sync(pid: str, db: DB, user: CurrentUser):
    _provider(pid)
    acc = _account(db, user, pid)
    if not acc:
        raise HTTPException(404, "Интеграция не подключена")
    try:
        stats = cn.sync_connector(db, acc)
    except SyncError as e:
        db.rollback()
        acc = _account(db, user, pid)
        acc.meta = {**(acc.meta or {}), "last_error": str(e)}
        db.commit()
        raise HTTPException(401 if e.reconnect else 502, str(e)) from None
    db.commit()
    return stats


@router.delete("/oauth/{pid}", status_code=204)
def oauth_disconnect(pid: str, db: DB, user: CurrentUser):
    acc = _account(db, user, pid)
    if acc:
        db.delete(acc)  # imported tasks / notes / workouts stay; they are the user's data now
        db.commit()
    return Response(status_code=204)


# ---------------------------------------------------------------- Telegram bot

@router.post("/telegram/connect")
def telegram_connect(db: DB, user: CurrentUser):
    if not cn.telegram_configured():
        raise HTTPException(503, "Telegram-бот не настроен: задайте TELEGRAM_BOT_TOKEN и TELEGRAM_BOT_USERNAME")
    try:
        cn.ensure_webhook()
    except SyncError as e:
        raise HTTPException(502, str(e)) from None
    token = secrets.token_urlsafe(24)
    acc = _account(db, user, "telegram")
    if not acc:
        acc = ConnectedAccount(user_id=user.id, provider="telegram", access_token_enc="", meta={})
        db.add(acc)
    acc.meta = {**(acc.meta or {}), "link": cn.link_hash(token), "link_expires": (utcnow() + timedelta(minutes=15)).isoformat()}
    db.commit()
    return {"url": f"https://t.me/{settings.telegram_bot_username.lstrip('@')}?start={token}"}


@router.post("/telegram/test")
def telegram_test(db: DB, user: CurrentUser):
    chat = cn.telegram_chat(_account(db, user, "telegram"))
    if not chat:
        raise HTTPException(409, "Telegram не подключён")
    try:
        cn.telegram_send(chat, "✅ LIFE OS: тестовое уведомление. Всё работает!")
    except SyncError as e:
        raise HTTPException(502, str(e)) from None
    return {"ok": True}


@router.delete("/telegram", status_code=204)
def telegram_disconnect(db: DB, user: CurrentUser):
    acc = _account(db, user, "telegram")
    if acc:
        db.delete(acc)
        db.commit()
    return Response(status_code=204)


TG_HELP = ("Я бот LIFE OS. Пишите как обычно — я сам пойму, что это:\n\n"
           "• «завтра в 15 позвонить врачу» — задача с напоминанием\n"
           "• «кофе 1500», «такси 2000 вчера» — расход с категорией\n"
           "• «зарплата 300000» — доход\n"
           "• «книга Мастер и Маргарита» — книга с обложкой и страницами\n"
           "• «заметка …» или /note … — заметка\n"
           "• /today — задачи на сегодня\n"
           "• /help — эта справка\n\n"
           "Сюда же приходят напоминания, если выбрать канал «Telegram».")


@router.post("/telegram/webhook", include_in_schema=False)
async def telegram_webhook(request: Request, db: DB):
    if not cn.telegram_configured() or not hmac.compare_digest(
            request.headers.get("x-telegram-bot-api-secret-token", ""), cn.telegram_secret()):
        raise HTTPException(403, "forbidden")
    upd = await request.json()
    msg = upd.get("message") or {}
    chat_id, text = str((msg.get("chat") or {}).get("id") or ""), (msg.get("text") or "").strip()
    if not chat_id or not text:
        return {"ok": True}
    try:
        reply = _telegram_handle(db, msg, chat_id, text)
        db.commit()
    except Exception:  # noqa: BLE001 - always answer 200 so Telegram does not retry forever
        db.rollback()
        reply = "Не получилось обработать сообщение, попробуйте ещё раз."
    if reply:
        try:
            cn.telegram_send(chat_id, reply)
        except SyncError:
            pass
    return {"ok": True}


def _telegram_handle(db, msg: dict, chat_id: str, text: str) -> str | None:
    from app.models import User

    if text.startswith("/start"):
        token = text.split(maxsplit=1)[1] if " " in text else ""
        acc = token and db.scalar(select(ConnectedAccount).where(
            ConnectedAccount.provider == "telegram", ConnectedAccount.meta["link"].as_string() == cn.link_hash(token)))
        if not acc:
            return "Ссылка недействительна. Откройте LIFE OS → Интеграции → Telegram и нажмите «Подключить»."
        meta = acc.meta or {}
        if meta.get("link_expires", "") < utcnow().isoformat():
            return "Ссылка устарела. Нажмите «Подключить» в LIFE OS ещё раз."
        who = (msg.get("from") or {}).get("username") or (msg.get("chat") or {}).get("first_name") or "Telegram"
        acc.meta = {**meta, "chat_id": chat_id, "link": None, "link_expires": None}
        acc.external_email = f"@{who}" if (msg.get("from") or {}).get("username") else who
        return "✅ Telegram подключён к LIFE OS.\n\n" + TG_HELP
    acc = db.scalar(select(ConnectedAccount).where(ConnectedAccount.provider == "telegram",
                                                   ConnectedAccount.meta["chat_id"].as_string() == chat_id))
    if not acc:
        return "Этот чат не подключён. Откройте LIFE OS → Интеграции → Telegram → «Подключить»."
    user = db.get(User, acc.user_id)
    if text in ("/help", "/start"):
        return TG_HELP
    if text.startswith("/today"):
        from datetime import datetime, time

        from app.core.time import local_today, user_tz

        end = datetime.combine(local_today(user) + timedelta(days=1), time.min, tzinfo=user_tz(user))
        tasks = db.scalars(select(Task).where(Task.user_id == user.id, Task.archived.is_(False), Task.status != "done",
                                              Task.due_at < end).order_by(Task.due_at).limit(15)).all()
        if not tasks:
            return "На сегодня задач нет 🎉"
        return "Задачи на сегодня:\n" + "\n".join(f"• {t.title}" for t in tasks)
    if text.strip() in ("/note", "/book"):
        return "Напишите текст после команды, например: /book Атомные привычки"
    if text.startswith("/") and not text.startswith(("/note", "/book")):
        return TG_HELP
    from app.services import quick_add as qa

    return qa.summary(qa.apply(db, user, qa.parse(text, user)))
