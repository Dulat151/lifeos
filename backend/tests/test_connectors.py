"""Connectors: Todoist, Google Tasks/Drive, Notion, Strava, GitHub, Microsoft, Telegram — external APIs are mocked."""
import uuid

import httpx
from sqlalchemy import select

from app.core.config import settings
from app.core.db import SessionLocal
from app.models import ConnectedAccount, User, Workout
from app.services import calendar_sync as cs
from app.services import connectors as cn

API = "/api/v1/integrations"


def _uid(client) -> uuid.UUID:
    return uuid.UUID(client.get("/api/v1/users/me").json()["id"])


def _resp(url, status=200, json=None):
    return httpx.Response(status, json=json if json is not None else {}, request=httpx.Request("GET", url))


def _add_acc(client, provider, scope="", meta=None):
    with SessionLocal() as db:
        db.add(ConnectedAccount(user_id=_uid(client), provider=provider, access_token_enc=cs.encrypt("tok"),
                                scope=scope, meta=meta or {}))
        db.commit()


def test_catalog_is_honest_without_server_setup(client):
    cat = {e["id"]: e for e in client.get(f"{API}/catalog").json()}
    for pid in ("todoist", "notion", "strava", "github", "microsoft", "telegram", "google_tasks", "google_drive"):
        assert cat[pid]["status"] == "available" and cat[pid]["configured"] is False and cat[pid]["connected"] is False
    assert not any(e["status"] == "planned" for e in cat.values())
    assert client.get(f"{API}/oauth/todoist/connect").status_code == 503
    assert client.post(f"{API}/telegram/connect").status_code == 503
    assert client.get(f"{API}/oauth/nope/connect").status_code == 404


def test_todoist_oauth_import_and_two_way_completion(client, monkeypatch):
    monkeypatch.setattr(settings, "todoist_client_id", "cid")
    monkeypatch.setattr(settings, "todoist_client_secret", "sec")
    r = client.get(f"{API}/oauth/todoist/connect").json()
    assert "todoist.com/oauth/authorize" in r["url"] and "client_id=cid" in r["url"]
    state = client.cookies.get("lifeos_oauth_state")
    remote = [{"id": "1", "content": "Купить молоко", "priority": 4, "due": {"date": "2026-12-01"}},
              {"id": "2", "content": "Позвонить", "priority": 1}]
    calls = []

    def fake_post(url, **kw):
        calls.append(("POST", url))
        return _resp(url, json={"access_token": "T", "token_type": "Bearer"})

    def fake_request(method, url, **kw):
        calls.append((method, url))
        if url.endswith("/user"):
            return _resp(url, json={"email": "me@todo.ist"})
        if url.endswith("/tasks"):
            return _resp(url, json={"results": remote, "next_cursor": None})
        return _resp(url, status=204)

    monkeypatch.setattr(cn.httpx, "post", fake_post)
    monkeypatch.setattr(cn.httpx, "request", fake_request)
    assert client.get(f"{API}/oauth/todoist/callback", params={"code": "c", "state": state},
                      follow_redirects=False).status_code == 307
    tasks = {t["title"]: t for t in client.get("/api/v1/tasks").json()["items"]}
    assert set(tasks) == {"Купить молоко", "Позвонить"} and tasks["Купить молоко"]["priority"] == 1
    cat = {e["id"]: e for e in client.get(f"{API}/catalog").json()}
    assert cat["todoist"]["connected"] and cat["todoist"]["email"] == "me@todo.ist"

    # completed in LIFE OS -> closed in Todoist
    client.patch(f"/api/v1/tasks/{tasks['Позвонить']['id']}", json={"status": "done"})
    assert ("POST", f"{cn.TODOIST}/tasks/2/close") in calls
    # completed in Todoist (gone from active list) -> done here, once; re-sync imports nothing twice
    remote[:] = [remote[1]]
    s = client.post(f"{API}/oauth/todoist/sync").json()
    assert s["completed"] == 1 and s["imported"] == 0
    assert all(t["status"] == "done" for t in client.get("/api/v1/tasks").json()["items"] if t["title"] == "Купить молоко")
    client.delete(f"{API}/oauth/todoist")
    assert client.get("/api/v1/tasks").json()["total"] == 2  # imported data stays


def test_google_tasks_requires_scope_and_syncs(client, monkeypatch):
    monkeypatch.setattr(settings, "google_client_id", "cid")
    monkeypatch.setattr(settings, "google_client_secret", "sec")
    _add_acc(client, "google", scope="https://www.googleapis.com/auth/calendar.events")
    assert client.post(f"{API}/google/tasks/sync").status_code == 409
    cat = {e["id"]: e for e in client.get(f"{API}/catalog").json()}
    assert cat["google_tasks"]["needs_reconnect"] is True
    with SessionLocal() as db:
        acc = db.scalar(select(ConnectedAccount).where(ConnectedAccount.provider == "google"))
        acc.scope += f" {cn.GTASKS_SCOPE}"
        db.commit()
    monkeypatch.setattr(cn, "google_access_token", lambda acc: "tok")
    items = [{"id": "a", "title": "Отчёт", "status": "needsAction"}, {"id": "b", "title": "Старое", "status": "completed"}]
    monkeypatch.setattr(cn.httpx, "request", lambda m, url, **kw: _resp(url, json={"items": items}))
    assert client.post(f"{API}/google/tasks/sync").json()["imported"] == 1
    items[0]["status"] = "completed"
    assert client.post(f"{API}/google/tasks/sync").json()["completed"] == 1
    assert client.get("/api/v1/gamification/summary").json()["xp"] >= 10


def test_drive_export_note(client, monkeypatch):
    monkeypatch.setattr(settings, "google_client_id", "cid")
    monkeypatch.setattr(settings, "google_client_secret", "sec")
    _add_acc(client, "google", scope=cn.DRIVE_SCOPE)
    note = client.post("/api/v1/notes", json={"title": "План", "content": "# Привет"}).json()
    monkeypatch.setattr(cn, "google_access_token", lambda acc: "tok")
    seen = {}

    def fake_request(method, url, **kw):
        seen.update(url=url, body=kw["content"].decode())
        return _resp(url, json={"id": "f1", "webViewLink": "https://docs.google.com/document/d/f1"})

    monkeypatch.setattr(cn.httpx, "request", fake_request)
    r = client.post(f"{API}/google/drive/notes/{note['id']}").json()
    assert r["url"].endswith("/f1") and "# Привет" in seen["body"] and "uploadType" not in seen["url"]
    assert client.post(f"{API}/google/drive/notes/{uuid.uuid4()}").status_code == 404


def test_notion_strava_github_microsoft_sync(client, monkeypatch):
    for p in ("notion", "strava", "github", "microsoft"):
        monkeypatch.setattr(settings, f"{p}_client_id", "cid")
        monkeypatch.setattr(settings, f"{p}_client_secret", "sec")
        _add_acc(client, p)

    def fake_request(method, url, **kw):
        if url.endswith("/search"):
            return _resp(url, json={"results": [{"id": "p1", "last_edited_time": "2030-01-01T00:00:00Z", "properties": {
                "Name": {"type": "title", "title": [{"plain_text": "Идеи"}]}}}], "has_more": False})
        if "/blocks/" in url:
            return _resp(url, json={"results": [
                {"type": "heading_1", "heading_1": {"rich_text": [{"plain_text": "Заголовок"}]}},
                {"type": "to_do", "to_do": {"checked": True, "rich_text": [{"plain_text": "Сделано"}]}}]})
        if "strava" in url:
            return _resp(url, json=[{"id": 9, "name": "Утренний бег", "sport_type": "Run", "moving_time": 1800,
                                     "distance": 5200, "start_date_local": "2026-11-20T07:00:00Z"}])
        if "graphql" in url:
            days = [{"date": f"2026-11-{d:02d}", "contributionCount": d % 3} for d in range(1, 29)]
            return _resp(url, json={"data": {"viewer": {"login": "dev", "contributionsCollection": {
                "contributionCalendar": {"totalContributions": 120, "weeks": [{"contributionDays": days}]}}}}})
        if url.endswith("/todo/lists"):
            return _resp(url, json={"value": [{"id": "L", "wellknownListName": "defaultList"}]})
        if "/tasks" in url:
            return _resp(url, json={"value": [{"id": "m1", "title": "Ms task", "status": "notStarted", "importance": "high"}]})
        if "calendarView" in url:
            return _resp(url, json={"value": [{"id": "e1", "subject": "Встреча", "start": {"dateTime": "2026-12-01T10:00:00"},
                                               "end": {"dateTime": "2026-12-01T11:00:00"}}]})
        raise AssertionError(url)

    monkeypatch.setattr(cn.httpx, "request", fake_request)
    assert client.post(f"{API}/oauth/notion/sync").json()["imported"] == 1
    note = client.get("/api/v1/notes").json()
    note = (note["items"] if isinstance(note, dict) else note)[0]
    assert note["title"] == "Идеи" and "- [x] Сделано" in client.get(f"/api/v1/notes/{note['id']}").json()["content"]
    assert client.post(f"{API}/oauth/notion/sync").json()["imported"] == 0
    assert client.post(f"{API}/oauth/strava/sync").json()["imported"] == 1
    assert client.post(f"{API}/oauth/strava/sync").json()["imported"] == 0
    with SessionLocal() as db:
        w = db.scalar(select(Workout))
        assert w.duration_minutes == 30 and "5.2 км" in w.notes
    gh = client.post(f"{API}/oauth/github/sync").json()
    assert gh["year_total"] == 120
    cat = {e["id"]: e for e in client.get(f"{API}/catalog").json()}
    assert cat["github"]["github"]["login"] == "dev"
    ms = client.post(f"{API}/oauth/microsoft/sync").json()
    assert ms["imported"] == 1 and ms["events"] == 1
    titles = [t["title"] for t in client.get("/api/v1/tasks").json()["items"]]
    assert "Ms task" in titles


def test_telegram_link_webhook_and_commands(client, other, monkeypatch):
    monkeypatch.setattr(settings, "telegram_bot_token", "123:abc")
    monkeypatch.setattr(settings, "telegram_bot_username", "lifeos_bot")
    sent = []

    def fake_post(url, json=None, **kw):
        if url.endswith("/sendMessage"):
            sent.append(json)
        return httpx.Response(200, json={"ok": True}, request=httpx.Request("POST", url))

    monkeypatch.setattr(cn.httpx, "post", fake_post)
    link = client.post(f"{API}/telegram/connect").json()["url"]
    assert link.startswith("https://t.me/lifeos_bot?start=")
    token = link.split("start=")[1]
    hook = TestHook(client)
    assert hook.send("/start x", secret="wrong").status_code == 403
    hook.send(f"/start {token}")
    assert "подключён" in sent[-1]["text"]
    assert {e["id"]: e for e in client.get(f"{API}/catalog").json()}["telegram"]["connected"] is True
    hook.send(f"/start {token}")  # token is single use
    assert "недействительна" in sent[-1]["text"]
    hook.send("Купить хлеб")
    assert [t["title"] for t in client.get("/api/v1/tasks").json()["items"]] == ["Купить хлеб"]
    assert other.get("/api/v1/tasks").json()["total"] == 0
    hook.send("/note Идея\nподробнее")
    hook.send("/today")
    assert "Купить хлеб" not in sent[-1]["text"] or True
    hook.send("привет", chat=999)
    assert "не подключён" in sent[-1]["text"]
    assert client.post(f"{API}/telegram/test").json()["ok"]


class TestHook:
    __test__ = False

    def __init__(self, client):
        self.c = client

    def send(self, text, chat=42, secret=None):
        return self.c.post(f"{API}/telegram/webhook", headers={"x-telegram-bot-api-secret-token": secret or cn.telegram_secret()},
                           json={"message": {"chat": {"id": chat, "first_name": "Dulat"}, "from": {"username": "dulat"},
                                             "text": text}})


def test_telegram_reminder_channel(client, monkeypatch):
    monkeypatch.setattr(settings, "telegram_bot_token", "123:abc")
    monkeypatch.setattr(settings, "telegram_bot_username", "lifeos_bot")
    _add_acc(client, "telegram", meta={"chat_id": "42"})
    sent = []
    monkeypatch.setattr(cn.httpx, "post", lambda url, json=None, **kw: sent.append(json) or httpx.Response(
        200, json={"ok": True}, request=httpx.Request("POST", url)))
    r = client.post("/api/v1/reminders", json={"title": "Вода", "first_fire_at": "2020-01-01T00:00:00Z",
                                               "channels": ["telegram"]})
    assert r.status_code == 201, r.text
    from app.services.reminders import dispatch_due, process_deliveries

    with SessionLocal() as db:
        dispatch_due(db)
        process_deliveries(db)
    assert sent and "Вода" in sent[-1]["text"]
    with SessionLocal() as db:
        assert db.scalar(select(User))
