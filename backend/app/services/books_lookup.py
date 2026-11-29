"""Book metadata lookup: Google Books -> Open Library -> AI (for titles the catalogues don't know, e.g. Russian
translations). Returns normalized dicts ready for BookCreate: title, author, total_pages, cover_url, description,
isbn, source."""
import logging
import re

import httpx

from app.core.config import settings

log = logging.getLogger("lifeos.books")
TIMEOUT = 8
UA = {"User-Agent": "LifeOS/1.0 (personal book tracker)"}


def _isbn(q: str) -> str | None:
    digits = re.sub(r"[\s-]", "", q)
    return digits if re.fullmatch(r"\d{9}[\dXx]|\d{13}", digits) else None


def _clean(b: dict) -> dict:
    pages = b.get("total_pages")
    return {"title": (b.get("title") or "").strip()[:300], "author": (b.get("author") or "").strip()[:200],
            "total_pages": pages if isinstance(pages, int) and 0 < pages <= 100000 else None,
            "cover_url": (b.get("cover_url") or "").replace("http://", "https://")[:500] or None,
            "description": (b.get("description") or "")[:3000], "isbn": b.get("isbn"), "source": b["source"]}


def google_books(q: str, limit: int) -> list[dict]:
    isbn = _isbn(q)
    params = {"q": f"isbn:{isbn}" if isbn else q, "maxResults": limit, "printType": "books"}
    headers = dict(UA)
    if settings.google_books_api_key:
        headers["x-goog-api-key"] = settings.google_books_api_key
    r = httpx.get("https://www.googleapis.com/books/v1/volumes", params=params, headers=headers, timeout=TIMEOUT)
    if r.status_code != 200:
        log.info("google books %s", r.status_code)
        return []
    out = []
    for it in r.json().get("items") or []:
        v = it.get("volumeInfo") or {}
        ids = {i.get("type"): i.get("identifier") for i in v.get("industryIdentifiers") or []}
        img = v.get("imageLinks") or {}
        out.append({"title": v.get("title", "") + (f": {v['subtitle']}" if v.get("subtitle") else ""),
                    "author": ", ".join(v.get("authors") or []), "total_pages": v.get("pageCount"),
                    "cover_url": img.get("thumbnail") or img.get("smallThumbnail"),
                    "description": v.get("description", ""), "isbn": ids.get("ISBN_13") or ids.get("ISBN_10"),
                    "source": "google"})
    return out


def open_library(q: str, limit: int) -> list[dict]:
    isbn = _isbn(q)
    params = {"isbn" if isbn else "q": isbn or q, "limit": limit,
              "fields": "title,author_name,number_of_pages_median,cover_i,isbn,first_sentence"}
    r = httpx.get("https://openlibrary.org/search.json", params=params, headers=UA, timeout=TIMEOUT)
    if r.status_code != 200:
        return []
    out = []
    for d in r.json().get("docs") or []:
        out.append({"title": d.get("title", ""), "author": ", ".join((d.get("author_name") or [])[:3]),
                    "total_pages": d.get("number_of_pages_median"),
                    "cover_url": f"https://covers.openlibrary.org/b/id/{d['cover_i']}-M.jpg" if d.get("cover_i") else None,
                    "description": "", "isbn": isbn or (d.get("isbn") or [None])[0], "source": "openlibrary"})
    return out


def ai_guess(q: str) -> list[dict]:
    from app.services import ai

    try:
        data = ai.ask_json(
            "Пользователь хочет добавить книгу: " + q[:200] + "\n"
            'Верни JSON-массив до 3 вариантов: [{"title": "название на языке запроса", "author": "автор", '
            '"total_pages": число страниц типичного издания или null, "description": "1-2 предложения"}]. '
            "Только реально существующие книги; если не знаешь такую книгу — верни [].")
    except Exception as e:  # noqa: BLE001 - AI is a best-effort fallback
        log.info("ai book lookup failed: %s", e)
        return []
    if not isinstance(data, list):
        return []
    return [{**d, "cover_url": None, "isbn": None, "source": "ai"} for d in data[:3] if isinstance(d, dict)
            and d.get("title")]


def lookup(q: str, limit: int = 8) -> list[dict]:
    q = q.strip()
    if len(q) < 2:
        return []
    results: list[dict] = []
    for fn in (google_books, open_library):
        try:
            results = fn(q, limit)
        except httpx.HTTPError as e:
            log.info("%s failed: %s", fn.__name__, e)
            results = []
        if results:
            break
    if not results:
        results = ai_guess(q)
    seen, out = set(), []
    for b in map(_clean, results):
        key = (b["title"].lower(), b["author"].lower())
        if b["title"] and key not in seen:
            seen.add(key)
            out.append(b)
    return out[:limit]
