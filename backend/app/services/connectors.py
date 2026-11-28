"""External connectors beyond calendars: Todoist, Google Tasks, Google Drive, Notion, Strava, GitHub,
Microsoft (To Do + Outlook calendar) and a Telegram bot.

Every OAuth provider is described once in PROVIDERS; the API layer (app.api.v1.integrations) runs the same
connect / callback / sync / disconnect flow for all of them. A provider without client id/secret reports
"needs server setup" — a connection is never simulated. Tokens are stored encrypted (Fernet).
"""
import base64
import hashlib
import hmac
import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

import httpx
from sqlalchemy import select

from app.core.config import settings
from app.core.time import utcnow
from app.models import (
    CalendarEvent,
    ConnectedAccount,
    Folder,
    Note,
    Task,
    User,
    Workout,
)
from app.services import gamification as gm
from app.services.calendar_sync import SyncError, decrypt, encrypt, google_access_token

log = logging.getLogger("lifeos.connectors")
TIMEOUT = 30


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    auth_url: str
    token_url: str
    scope: str
    extra_auth: dict = field(default_factory=dict)
    basic_auth: bool = False  # client credentials in an Authorization: Basic header (Notion)
    json_body: bool = False

    @property
    def client_id(self) -> str:
        return getattr(settings, f"{self.id}_client_id", "")

    @property
    def client_secret(self) -> str:
        return getattr(settings, f"{self.id}_client_secret", "")

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self.client_secret)

    @property
    def redirect_uri(self) -> str:
        return f"{settings.frontend_url.rstrip('/')}/api/v1/integrations/oauth/{self.id}/callback"


PROVIDERS: dict[str, Provider] = {p.id: p for p in (
    Provider("todoist", "Todoist", "https://todoist.com/oauth/authorize", "https://todoist.com/oauth/access_token",
             "data:read_write"),
    Provider("notion", "Notion", "https://api.notion.com/v1/oauth/authorize", "https://api.notion.com/v1/oauth/token",
             "", extra_auth={"owner": "user"}, basic_auth=True, json_body=True),
    Provider("strava", "Strava", "https://www.strava.com/oauth/authorize", "https://www.strava.com/oauth/token",
             "read,activity:read_all", extra_auth={"approval_prompt": "auto"}),
    Provider("github", "GitHub", "https://github.com/login/oauth/authorize",
             "https://github.com/login/oauth/access_token", "read:user"),
    Provider("microsoft", "Microsoft", "https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
             "https://login.microsoftonline.com/common/oauth2/v2.0/token",
             "offline_access User.Read Tasks.ReadWrite Calendars.Read", extra_auth={"prompt": "select_account"}),
)}


def auth_url(p: Provider, state: str) -> str:
    params = {"client_id": p.client_id, "redirect_uri": p.redirect_uri, "response_type": "code", "state": state,
              **({"scope": p.scope} if p.scope else {}), **p.extra_auth}
    return str(httpx.URL(p.auth_url, params=params))


def _token_request(p: Provider, data: dict) -> dict:
    headers = {"Accept": "application/json"}
    body = {**data}
    if p.basic_auth:
        headers["Authorization"] = "Basic " + base64.b64encode(f"{p.client_id}:{p.client_secret}".encode()).decode()
    else:
        body |= {"client_id": p.client_id, "client_secret": p.client_secret}
    try:
        r = httpx.post(p.token_url, timeout=TIMEOUT, headers=headers,
                       **({"json": body} if p.json_body else {"data": body}))
    except httpx.HTTPError as e:
        raise SyncError(f"{p.name} недоступен: {e.__class__.__name__}") from e
    tok = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if r.status_code != 200 or "access_token" not in tok:
        raise SyncError(f"{p.name} отклонил авторизацию", reconnect=True)
    return tok


def _store_token(acc: ConnectedAccount, tok: dict) -> None:
    acc.access_token_enc = encrypt(tok["access_token"])
    if tok.get("refresh_token"):
        acc.refresh_token_enc = encrypt(tok["refresh_token"])
    if tok.get("expires_at"):  # Strava: absolute epoch
        acc.expires_at = datetime.fromtimestamp(int(tok["expires_at"]), UTC)
    elif tok.get("expires_in"):
        acc.expires_at = utcnow() + timedelta(seconds=int(tok["expires_in"]))
    else:
        acc.expires_at = None
    if tok.get("scope"):
        acc.scope = tok["scope"] if isinstance(tok["scope"], str) else " ".join(tok["scope"])


def exchange_code(p: Provider, acc: ConnectedAccount, code: str) -> dict:
    tok = _token_request(p, {"grant_type": "authorization_code", "code": code, "redirect_uri": p.redirect_uri})
    _store_token(acc, tok)
    return tok


def access_token(p: Provider, acc: ConnectedAccount) -> str:
    if not acc.expires_at or acc.expires_at > utcnow() + timedelta(seconds=60):
        return decrypt(acc.access_token_enc)
    if not acc.refresh_token_enc:
        raise SyncError(f"Требуется повторное подключение {p.name}", reconnect=True)
    tok = _token_request(p, {"grant_type": "refresh_token", "refresh_token": decrypt(acc.refresh_token_enc)})
    _store_token(acc, tok)
    return tok["access_token"]


def _call(name: str, method: str, url: str, token: str, headers: dict | None = None, **kw) -> httpx.Response:
    try:
        r = httpx.request(method, url, timeout=TIMEOUT,
                          headers={"Authorization": f"Bearer {token}", **(headers or {})}, **kw)
    except httpx.HTTPError as e:
        raise SyncError(f"{name} недоступен: {e.__class__.__name__}") from e
    if r.status_code == 401:
        raise SyncError(f"{name} отозвал доступ — подключите заново", reconnect=True)
    if r.status_code >= 400:
        raise SyncError(f"Ошибка {name} ({r.status_code})")
    return r


def account_email(p: Provider, tok: dict) -> str:
    """Display name of the connected account (best effort, from the token response or a profile call)."""
    t = tok["access_token"]
    try:
        if p.id == "notion":
            owner = (tok.get("owner") or {}).get("user") or {}
            return ((owner.get("person") or {}).get("email") or tok.get("workspace_name") or "Notion")[:320]
        if p.id == "strava":
            a = tok.get("athlete") or {}
            return f"{a.get('firstname', '')} {a.get('lastname', '')}".strip() or "Strava"
        if p.id == "github":
            return _call("GitHub", "GET", "https://api.github.com/user", t).json().get("login", "")
        if p.id == "microsoft":
            me = _call("Microsoft", "GET", "https://graph.microsoft.com/v1.0/me", t).json()
            return me.get("mail") or me.get("userPrincipalName") or ""
        if p.id == "todoist":
            r = _call("Todoist", "GET", "https://api.todoist.com/api/v1/user", t).json()
            return r.get("email", "")
    except SyncError:
        return ""
    return ""


# ---------------------------------------------------------------- helpers

def _find(db, model, user: User, uid: str):
    return db.scalar(select(model).where(model.user_id == user.id, model.external_uid == uid))


def _complete_local(db, user: User, t: Task, done: bool) -> None:
    """Mirror a completion that happened in the external app (XP is idempotent, undo is revoked)."""
    if done and t.status != "done":
        t.status, t.completed_at = "done", utcnow()
        gm.award(db, user, "task_done", "task", t.id, amount=gm.task_xp(t))
    elif not done and t.status == "done":
        t.status, t.completed_at = "todo", None
        gm.revoke(db, user, "task_done", "task", t.id)


def _parse_dt(v: str | None) -> datetime | None:
    if not v:
        return None
    try:
        d = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def _folder(db, user: User, name: str) -> uuid.UUID:
    f = db.scalar(select(Folder).where(Folder.user_id == user.id, Folder.name == name, Folder.parent_id.is_(None)))
    if not f:
        f = Folder(user_id=user.id, name=name)
        db.add(f)
        db.flush()
    return f.id


def _stats(**kw) -> dict:
    return {"imported": 0, "updated": 0, **kw}


# ---------------------------------------------------------------- Todoist

TODOIST = "https://api.todoist.com/api/v1"
TODOIST_PRIORITY = {4: 1, 3: 2, 2: 3, 1: 4}  # Todoist 4 = urgent; LIFE OS 1 = urgent


def sync_todoist(db, user: User, acc: ConnectedAccount) -> dict:
    token = access_token(PROVIDERS["todoist"], acc)
    st, cursor, seen = _stats(completed=0), None, set()
    for _ in range(20):
        r = _call("Todoist", "GET", f"{TODOIST}/tasks", token, params={"limit": 200, **({"cursor": cursor} if cursor else {})})
        data = r.json()
        for it in data.get("results", []):
            uid = f"todoist:{it['id']}"
            seen.add(uid)
            due = it.get("due") or {}
            vals = {"title": (it.get("content") or "Без названия")[:300], "description": it.get("description") or "",
                    "priority": TODOIST_PRIORITY.get(it.get("priority", 1), 4),
                    "due_at": _parse_dt(due.get("datetime") or (due.get("date") and f"{due['date'][:10]}T12:00:00"))}
            t = _find(db, Task, user, uid)
            if t:
                changed = any(getattr(t, k) != v for k, v in vals.items())
                for k, v in vals.items():
                    setattr(t, k, v)
                _complete_local(db, user, t, False)
                st["updated"] += int(changed)
            else:
                db.add(Task(user_id=user.id, external_uid=uid, category="todoist", **vals))
                st["imported"] += 1
        cursor = data.get("next_cursor")
        if not cursor:
            break
    # tasks no longer active in Todoist were completed (or deleted) there
    for t in db.scalars(select(Task).where(Task.user_id == user.id, Task.external_uid.like("todoist:%"),
                                           Task.status != "done", Task.archived.is_(False))):
        if t.external_uid not in seen:
            _complete_local(db, user, t, True)
            st["completed"] += 1
    return st


# ---------------------------------------------------------------- Google Tasks / Drive (Google account)

GTASKS = "https://tasks.googleapis.com/tasks/v1"
GTASKS_SCOPE = "https://www.googleapis.com/auth/tasks"
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.file"


def google_has(acc: ConnectedAccount | None, scope: str) -> bool:
    return bool(acc and scope in (acc.scope or ""))


def sync_google_tasks(db, user: User, acc: ConnectedAccount) -> dict:
    if not google_has(acc, GTASKS_SCOPE):
        raise SyncError("Нет доступа к Google Tasks — переподключите Google", reconnect=True)
    token = google_access_token(acc)
    st, page = _stats(completed=0), None
    for _ in range(10):
        r = _call("Google Tasks", "GET", f"{GTASKS}/lists/@default/tasks", token, params={
            "showCompleted": "true", "showHidden": "true", "maxResults": 100, **({"pageToken": page} if page else {})})
        data = r.json()
        for it in data.get("items", []):
            if it.get("deleted") or not (it.get("title") or "").strip():
                continue
            uid = f"gtasks:{it['id']}"
            vals = {"title": it["title"][:300], "description": it.get("notes") or "", "due_at": _parse_dt(it.get("due"))}
            done = it.get("status") == "completed"
            t = _find(db, Task, user, uid)
            if not t:
                if done:
                    continue  # do not import old history as fresh completions
                t = Task(user_id=user.id, external_uid=uid, category="google_tasks", **vals)
                db.add(t)
                db.flush()
                st["imported"] += 1
            else:
                for k, v in vals.items():
                    setattr(t, k, v)
                if done and t.status != "done":
                    st["completed"] += 1
                _complete_local(db, user, t, done)
        page = data.get("nextPageToken")
        if not page:
            break
    return st


def drive_export_note(acc: ConnectedAccount, note: Note) -> dict:
    """Save a note to Google Drive as a Google Doc (drive.file: the app only sees files it created)."""
    if not google_has(acc, DRIVE_SCOPE):
        raise SyncError("Нет доступа к Google Drive — переподключите Google", reconnect=True)
    token = google_access_token(acc)
    boundary = f"lifeos{uuid.uuid4().hex}"
    meta = json.dumps({"name": (note.title or "Заметка")[:200], "mimeType": "application/vnd.google-apps.document"},
                      ensure_ascii=False)
    body = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{meta}\r\n"
            f"--{boundary}\r\nContent-Type: text/plain; charset=UTF-8\r\n\r\n{note.content or ''}\r\n--{boundary}--")
    r = _call("Google Drive", "POST", "https://www.googleapis.com/upload/drive/v3/files", token,
              headers={"Content-Type": f"multipart/related; boundary={boundary}"},
              params={"uploadType": "multipart", "fields": "id,webViewLink"}, content=body.encode())
    return r.json()


# ---------------------------------------------------------------- Notion

NOTION = "https://api.notion.com/v1"
NOTION_HEADERS = {"Notion-Version": "2022-06-28"}


def _rich(rt: list) -> str:
    return "".join(x.get("plain_text", "") for x in rt or [])


def _block_md(b: dict) -> str | None:
    t = b.get("type")
    v = b.get(t) or {}
    text = _rich(v.get("rich_text"))
    return {
        "paragraph": text, "heading_1": f"# {text}", "heading_2": f"## {text}", "heading_3": f"### {text}",
        "bulleted_list_item": f"- {text}", "numbered_list_item": f"1. {text}", "quote": f"> {text}",
        "to_do": f"- [{'x' if v.get('checked') else ' '}] {text}", "toggle": f"- {text}",
        "callout": f"> {text}", "code": f"```\n{text}\n```", "divider": "---",
    }.get(t)


def _page_title(page: dict) -> str:
    for prop in (page.get("properties") or {}).values():
        if prop.get("type") == "title":
            return _rich(prop.get("title")) or "Без названия"
    return "Без названия"


def sync_notion(db, user: User, acc: ConnectedAccount) -> dict:
    token = access_token(PROVIDERS["notion"], acc)
    st, cursor, folder = _stats(), None, None
    for _ in range(5):  # up to 500 pages per run
        body = {"filter": {"property": "object", "value": "page"}, "page_size": 100,
                **({"start_cursor": cursor} if cursor else {})}
        data = _call("Notion", "POST", f"{NOTION}/search", token, headers=NOTION_HEADERS, json=body).json()
        for page in data.get("results", []):
            if page.get("archived") or page.get("in_trash"):
                continue
            uid = f"notion:{page['id']}"
            edited = _parse_dt(page.get("last_edited_time"))
            note = _find(db, Note, user, uid)
            if note and note.updated_at and edited and note.updated_at >= edited:
                continue
            blocks = _call("Notion", "GET", f"{NOTION}/blocks/{page['id']}/children", token,
                           headers=NOTION_HEADERS, params={"page_size": 100}).json().get("results", [])
            content = "\n\n".join(md for md in map(_block_md, blocks) if md is not None)
            title = _page_title(page)[:300]
            if note:
                note.title, note.content = title, content
                st["updated"] += 1
            else:
                folder = folder or _folder(db, user, "Notion")
                db.add(Note(user_id=user.id, external_uid=uid, title=title, content=content, folder_id=folder,
                            category="imported"))
                st["imported"] += 1
        cursor = data.get("next_cursor")
        if not data.get("has_more") or not cursor:
            break
    return st


# ---------------------------------------------------------------- Strava

def sync_strava(db, user: User, acc: ConnectedAccount) -> dict:
    token = access_token(PROVIDERS["strava"], acc)
    after = int((acc.last_sync_at or utcnow() - timedelta(days=30)).timestamp()) - 86400
    st = _stats()
    for page in range(1, 6):
        items = _call("Strava", "GET", "https://www.strava.com/api/v3/athlete/activities", token,
                      params={"after": after, "per_page": 100, "page": page}).json()
        for a in items:
            uid = f"strava:{a['id']}"
            if _find(db, Workout, user, uid):
                continue
            km = round((a.get("distance") or 0) / 1000, 2)
            kind = a.get("sport_type") or a.get("type") or "Activity"
            w = Workout(user_id=user.id, external_uid=uid, title=(a.get("name") or kind)[:200],
                        performed_on=date.fromisoformat((a.get("start_date_local") or utcnow().isoformat())[:10]),
                        duration_minutes=round((a.get("moving_time") or 0) / 60),
                        notes=f"Strava · {kind}" + (f" · {km} км" if km else ""))
            db.add(w)
            db.flush()
            gm.award(db, user, "workout", "workout", w.id)
            st["imported"] += 1
        if len(items) < 100:
            break
    return st


# ---------------------------------------------------------------- GitHub

GITHUB_QUERY = """{ viewer { login contributionsCollection { contributionCalendar {
  totalContributions weeks { contributionDays { date contributionCount } } } } } }"""


def sync_github(db, user: User, acc: ConnectedAccount) -> dict:
    token = access_token(PROVIDERS["github"], acc)
    data = _call("GitHub", "POST", "https://api.github.com/graphql", token, json={"query": GITHUB_QUERY}).json()
    viewer = (data.get("data") or {}).get("viewer")
    if not viewer:
        raise SyncError("GitHub не вернул данные о вкладе")
    cal = viewer["contributionsCollection"]["contributionCalendar"]
    days = [d for w in cal["weeks"] for d in w["contributionDays"]]
    streak = 0
    for d in reversed(days):
        if d["contributionCount"] > 0:
            streak += 1
        elif streak or d["date"] != days[-1]["date"]:  # today may still be empty
            break
    last30 = days[-30:]
    acc.meta = {**(acc.meta or {}), "github": {
        "login": viewer["login"], "year_total": cal["totalContributions"],
        "last30": sum(d["contributionCount"] for d in last30), "streak": streak,
        "days": [[d["date"], d["contributionCount"]] for d in last30]}}
    return {"year_total": cal["totalContributions"], "streak": streak}


# ---------------------------------------------------------------- Microsoft To Do + Outlook calendar

GRAPH = "https://graph.microsoft.com/v1.0"
MS_IMPORTANCE = {"high": 1, "normal": 2, "low": 4}


def _ms_list_id(token: str, acc: ConnectedAccount) -> str:
    lid = (acc.meta or {}).get("todo_list")
    if lid:
        return lid
    lists = _call("Microsoft", "GET", f"{GRAPH}/me/todo/lists", token).json().get("value", [])
    default = next((x for x in lists if x.get("wellknownListName") == "defaultList"), lists[0] if lists else None)
    if not default:
        raise SyncError("В Microsoft To Do нет списков задач")
    acc.meta = {**(acc.meta or {}), "todo_list": default["id"]}
    return default["id"]


def sync_microsoft(db, user: User, acc: ConnectedAccount) -> dict:
    token = access_token(PROVIDERS["microsoft"], acc)
    st = _stats(completed=0, events=0)
    lid = _ms_list_id(token, acc)
    url = f"{GRAPH}/me/todo/lists/{lid}/tasks?$top=100"
    for _ in range(10):
        data = _call("Microsoft", "GET", url, token).json()
        for it in data.get("value", []):
            uid = f"mstodo:{it['id']}"[:200]
            done = it.get("status") == "completed"
            due = (it.get("dueDateTime") or {}).get("dateTime")
            vals = {"title": (it.get("title") or "Без названия")[:300],
                    "description": ((it.get("body") or {}).get("content") or "")[:5000],
                    "priority": MS_IMPORTANCE.get(it.get("importance"), 2), "due_at": _parse_dt(due)}
            t = _find(db, Task, user, uid)
            if not t:
                if done:
                    continue
                db.add(Task(user_id=user.id, external_uid=uid, category="microsoft_todo", **vals))
                st["imported"] += 1
                continue
            for k, v in vals.items():
                setattr(t, k, v)
            if done and t.status != "done":
                st["completed"] += 1
            _complete_local(db, user, t, done)
        url = data.get("@odata.nextLink")
        if not url:
            break
    # Outlook calendar: read-only import of the next 60 days
    now = utcnow()
    start, end = now - timedelta(days=7), now + timedelta(days=60)
    r = _call("Microsoft", "GET", f"{GRAPH}/me/calendarView", token, headers={"Prefer": 'outlook.timezone="UTC"'},
              params={"startDateTime": start.isoformat(), "endDateTime": end.isoformat(), "$top": 250,
                      "$select": "id,subject,bodyPreview,start,end,isAllDay,location,isCancelled"})
    seen = set()
    for it in r.json().get("value", []):
        if it.get("isCancelled"):
            continue
        uid = f"outlook:{it['id']}"[:255]
        seen.add(uid)
        vals = {"title": (it.get("subject") or "Без названия")[:200], "description": it.get("bodyPreview") or "",
                "location": ((it.get("location") or {}).get("displayName") or "")[:200],
                "starts_at": _parse_dt(it["start"]["dateTime"]), "ends_at": _parse_dt(it["end"]["dateTime"]),
                "all_day": bool(it.get("isAllDay"))}
        ev = db.scalar(select(CalendarEvent).where(CalendarEvent.user_id == user.id, CalendarEvent.external_uid == uid))
        if ev:
            for k, v in vals.items():
                setattr(ev, k, v)
        else:
            db.add(CalendarEvent(user_id=user.id, external_source="outlook", external_uid=uid, color="#0078d4", **vals))
            st["events"] += 1
    for ev in db.scalars(select(CalendarEvent).where(
            CalendarEvent.user_id == user.id, CalendarEvent.external_source == "outlook",
            CalendarEvent.starts_at >= start, CalendarEvent.starts_at <= end)):
        if ev.external_uid not in seen:
            db.delete(ev)
    return st


SYNCERS = {"todoist": sync_todoist, "notion": sync_notion, "strava": sync_strava, "github": sync_github,
           "microsoft": sync_microsoft}


def sync_connector(db, acc: ConnectedAccount) -> dict:
    user = db.get(User, acc.user_id)
    stats = SYNCERS[acc.provider](db, user, acc)
    acc.last_sync_at = utcnow()
    acc.meta = {**(acc.meta or {}), "last_error": None, "last_stats": stats}
    return stats


def sync_all_connectors(session_factory) -> dict:
    """Celery beat entry point (Google Tasks rides on the Google account)."""
    with session_factory() as db:
        accs = db.execute(select(ConnectedAccount.id, ConnectedAccount.provider).where(
            ConnectedAccount.provider.in_((*SYNCERS, "google")))).all()
    ok = failed = 0
    for acc_id, provider in accs:
        with session_factory() as db:
            acc = db.get(ConnectedAccount, acc_id)
            if provider == "google" and not google_has(acc, GTASKS_SCOPE):
                continue
            try:
                if provider == "google":
                    sync_google_tasks(db, db.get(User, acc.user_id), acc)
                else:
                    sync_connector(db, acc)
                db.commit()
                ok += 1
            except Exception as e:  # noqa: BLE001 - one broken account must not stop the others
                db.rollback()
                acc = db.get(ConnectedAccount, acc_id)
                key = "tasks_error" if provider == "google" else "last_error"
                acc.meta = {**(acc.meta or {}), key: str(e)[:300]}
                db.commit()
                failed += 1
                log.warning("connector sync failed for %s (%s): %s", acc_id, provider, e)
    return {"ok": ok, "failed": failed}


def push_task_status(db, user: User, t: Task) -> None:
    """LIFE OS -> external app: mirror completion of an imported task. Best effort: never blocks the user."""
    uid = t.external_uid or ""
    done = t.status == "done"
    try:
        if uid.startswith("todoist:"):
            acc = _acc(db, user, "todoist")
            if acc:
                token = access_token(PROVIDERS["todoist"], acc)
                _call("Todoist", "POST", f"{TODOIST}/tasks/{uid[8:]}/{'close' if done else 'reopen'}", token)
        elif uid.startswith("gtasks:"):
            acc = _acc(db, user, "google")
            if google_has(acc, GTASKS_SCOPE):
                body = {"status": "completed"} if done else {"status": "needsAction", "completed": None}
                _call("Google Tasks", "PATCH", f"{GTASKS}/lists/@default/tasks/{uid[7:]}", google_access_token(acc),
                      json=body)
        elif uid.startswith("mstodo:"):
            acc = _acc(db, user, "microsoft")
            if acc:
                token = access_token(PROVIDERS["microsoft"], acc)
                _call("Microsoft", "PATCH", f"{GRAPH}/me/todo/lists/{_ms_list_id(token, acc)}/tasks/{uid[7:]}", token,
                      json={"status": "completed" if done else "notStarted"})
    except SyncError as e:
        log.warning("push task status failed (%s): %s", uid, e)


def _acc(db, user: User, provider: str) -> ConnectedAccount | None:
    return db.scalar(select(ConnectedAccount).where(ConnectedAccount.user_id == user.id,
                                                    ConnectedAccount.provider == provider))


# ---------------------------------------------------------------- Telegram bot

TG = "https://api.telegram.org"


def telegram_configured() -> bool:
    return bool(settings.telegram_bot_token and settings.telegram_bot_username)


def telegram_secret() -> str:
    return hmac.new(settings.secret_key.encode(), b"telegram-webhook", hashlib.sha256).hexdigest()


def link_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def tg_call(method: str, **payload) -> dict:
    try:
        r = httpx.post(f"{TG}/bot{settings.telegram_bot_token}/{method}", json=payload, timeout=TIMEOUT)
    except httpx.HTTPError as e:
        raise SyncError(f"Telegram недоступен: {e.__class__.__name__}") from e
    data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if not data.get("ok"):
        raise SyncError(f"Telegram: {data.get('description') or r.status_code}")
    return data


def ensure_webhook() -> None:
    tg_call("setWebhook", url=f"{settings.frontend_url.rstrip('/')}/api/v1/integrations/telegram/webhook",
            secret_token=telegram_secret(), allowed_updates=["message"])


def telegram_send(chat_id: str, text: str) -> None:
    tg_call("sendMessage", chat_id=chat_id, text=text[:4000], disable_web_page_preview=True)


def telegram_chat(acc: ConnectedAccount | None) -> str | None:
    return (acc.meta or {}).get("chat_id") if acc else None
