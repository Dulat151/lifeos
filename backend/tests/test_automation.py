"""Quick add, book lookup, automatic habits and task rollover."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

from app.services import books_lookup

TZ = ZoneInfo("Asia/Almaty")


def _fake_catalog(monkeypatch, docs=None, google_status=429):
    def fake_get(url, params=None, **kw):
        req = httpx.Request("GET", url)
        if "googleapis" in url:
            return httpx.Response(google_status, json={}, request=req)
        return httpx.Response(200, request=req, json={"docs": docs if docs is not None else [
            {"title": "Мастер и Маргарита", "author_name": ["Михаил Булгаков"], "number_of_pages_median": 439,
             "cover_i": 123}]})

    monkeypatch.setattr(books_lookup.httpx, "get", fake_get)


def test_book_lookup_falls_back_to_open_library(client, monkeypatch):
    _fake_catalog(monkeypatch)
    r = client.get("/api/v1/books/lookup?q=Мастер и Маргарита")
    assert r.status_code == 200, r.text
    b = r.json()[0]
    assert b["author"] == "Михаил Булгаков" and b["total_pages"] == 439 and b["source"] == "openlibrary"
    assert b["cover_url"] == "https://covers.openlibrary.org/b/id/123-M.jpg"


def test_quick_book_fills_details_and_does_not_duplicate(client, monkeypatch):
    _fake_catalog(monkeypatch)
    r = client.post("/api/v1/quick-add", json={"text": "книга мастер и маргарита"})
    assert r.status_code == 200, r.text
    assert r.json()["kind"] == "book" and "Булгаков" in r.json()["summary"]
    again = client.post("/api/v1/books/quick", json={"query": "Мастер и Маргарита"}).json()
    assert again["created"] is False
    books = client.get("/api/v1/books").json()
    assert len(books) == 1 and books[0]["total_pages"] == 439


def test_quick_book_without_catalog_hit_still_adds(client, monkeypatch):
    _fake_catalog(monkeypatch, docs=[])
    r = client.post("/api/v1/books/quick", json={"query": "Очень редкая книга"}).json()
    assert r["created"] and r["book"]["title"] == "Очень редкая книга"


def test_quick_add_task_with_time_creates_reminder(client):
    r = client.post("/api/v1/quick-add", json={"text": "завтра в 15 позвонить врачу !1"}).json()
    assert r["kind"] == "task" and r["title"] == "Позвонить врачу" and r["reminder"] is True
    t = client.get(f"/api/v1/tasks/{r['id']}").json()
    due = datetime.fromisoformat(t["due_at"]).astimezone(TZ)
    assert (due.hour, due.minute) == (15, 0) and t["priority"] == 1
    assert due.date() == datetime.now(TZ).date() + timedelta(days=1)
    rem = client.get("/api/v1/reminders").json()
    items = rem["items"] if isinstance(rem, dict) else rem
    assert any(x["entity_id"] == r["id"] for x in items)


def test_quick_add_expense_income_note(client):
    p = client.post("/api/v1/quick-add", json={"text": "такси 2000 вчера", "preview": True}).json()
    assert p["created"] is False and p["kind"] == "expense" and p["category"] == "Транспорт"
    assert client.get("/api/v1/finance/transactions").json()["items"] == []  # preview creates nothing
    e = client.post("/api/v1/quick-add", json={"text": "такси 2000 вчера"}).json()
    i = client.post("/api/v1/quick-add", json={"text": "зарплата 300 000"}).json()
    assert e["amount"] == "2000.00" and e["currency"] == "KZT" and i["kind"] == "income"
    txs = client.get("/api/v1/finance/transactions").json()["items"]
    yesterday = (datetime.now(TZ).date() - timedelta(days=1)).isoformat()
    assert {(t["kind"], t["category"], t["occurred_on"] if t["kind"] == "expense" else None) for t in txs} == {
        ("expense", "Транспорт", yesterday), ("income", "Зарплата", None)}
    n = client.post("/api/v1/quick-add", json={"text": "заметка идея для поста"}).json()
    assert n["kind"] == "note" and client.get(f"/api/v1/notes/{n['id']}").status_code == 200


def test_habit_checks_itself_from_reading(client, monkeypatch):
    _fake_catalog(monkeypatch, docs=[])
    h = client.post("/api/v1/habits", json={"title": "Читать 20 страниц", "kind": "numeric", "target": 20,
                                            "unit": "стр", "auto_source": "reading"}).json()
    assert h["auto_source"] == "reading"
    book = client.post("/api/v1/books", json={"title": "Книга", "total_pages": 300}).json()
    client.post(f"/api/v1/books/{book['id']}/sessions", json={"end_page": 12, "minutes": 15})
    row = next(x for x in client.get("/api/v1/habits").json() if x["id"] == h["id"])
    assert row["today_value"] == 12 and row["today_status"] == "partial"
    client.post(f"/api/v1/books/{book['id']}/sessions", json={"end_page": 25, "minutes": 10})
    row = next(x for x in client.get("/api/v1/habits").json() if x["id"] == h["id"])
    assert row["today_value"] == 25 and row["today_status"] == "done"
    # manual check-in is never overwritten by the automatic one
    client.post(f"/api/v1/habits/{h['id']}/check", json={"value": 40})
    row = next(x for x in client.get("/api/v1/habits").json() if x["id"] == h["id"])
    assert row["today_value"] == 40


def test_overdue_date_only_tasks_roll_over(client):
    today = datetime.now(TZ).date()
    old = datetime.combine(today - timedelta(days=3), datetime.min.time(), TZ).replace(hour=23, minute=59)
    meeting = old.replace(hour=10, minute=0)
    a = client.post("/api/v1/tasks", json={"title": "Без времени", "due_at": old.isoformat()}).json()
    b = client.post("/api/v1/tasks", json={"title": "Встреча", "due_at": meeting.isoformat()}).json()
    client.get("/api/v1/tasks")
    a2, b2 = (client.get(f"/api/v1/tasks/{x['id']}").json() for x in (a, b))
    assert datetime.fromisoformat(a2["due_at"]).astimezone(TZ).date() == today
    assert datetime.fromisoformat(b2["due_at"]).astimezone(TZ).date() == today - timedelta(days=3)


def test_rollover_can_be_disabled(client):
    assert client.patch("/api/v1/settings", json={"preferences": {"auto_rollover": False}}).status_code == 200
    old = datetime.combine(date.today() - timedelta(days=3), datetime.min.time(), TZ).replace(hour=23, minute=59)
    a = client.post("/api/v1/tasks", json={"title": "X", "due_at": old.isoformat()}).json()
    client.get("/api/v1/tasks")
    due = datetime.fromisoformat(client.get(f"/api/v1/tasks/{a['id']}").json()["due_at"]).astimezone(TZ)
    assert due.date() == old.date()
