"""Smart quick add: one phrase -> the right record, without filling forms.

  "завтра в 15 позвонить врачу"      -> task due tomorrow 15:00 (+ reminder)
  "кофе 1500" / "такси 2000 вчера"   -> expense, category guessed
  "зарплата 300000" / "+50000 фриланс" -> income
  "книга Мастер и Маргарита"         -> book with cover/author/pages from catalogues
  "заметка идея для стартапа"        -> note
  "Купить молоко #дом !1 в пятницу"  -> task with tag, priority, due date

Rule based (works without AI, instant, predictable)."""
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from app.core.time import user_tz

WEEKDAYS = {"понедельник": 0, "пн": 0, "вторник": 1, "вт": 1, "среда": 2, "среду": 2, "ср": 2, "четверг": 3, "чт": 3,
            "пятница": 4, "пятницу": 4, "пт": 4, "суббота": 5, "субботу": 5, "сб": 5, "воскресенье": 6, "вс": 6,
            "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6}
MONTHS = {"января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6, "июля": 7, "августа": 8,
          "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12}

# category -> stems (matched against the start of each word, lowercase)
EXPENSE_CATEGORIES = {
    "Кафе и рестораны": ["кофе", "кафе", "ресторан", "обед", "ужин", "завтрак", "пицц", "бургер", "суши", "шаурм",
                         "кофейн", "starbucks", "доставк", "фастфуд", "ланч", "чай"],
    "Продукты": ["продукт", "магнум", "magnum", "small", "смолл", "супермаркет", "молок", "хлеб", "мясо", "овощ",
                 "фрукт", "рынок", "базар", "вода", "galmart", "галмарт", "арбуз"],
    "Транспорт": ["такси", "яндекс", "yandex", "uber", "автобус", "метро", "бензин", "заправк", "топлив", "парковк",
                  "проезд", "onay", "онай", "самокат", "мойк"],
    "Дом": ["аренд", "квартир", "коммунал", "свет", "газ", "интернет", "ремонт", "мебел"],
    "Связь и подписки": ["телефон", "связь", "мобильн", "beeline", "kcell", "tele2", "activ", "подписк", "netflix",
                         "spotify", "youtube", "icloud", "chatgpt", "яндекс плюс"],
    "Здоровье": ["аптек", "лекарств", "врач", "клиник", "стоматолог", "анализ", "витамин"],
    "Спорт": ["спортзал", "зал", "фитнес", "тренировк", "абонемент", "бассейн", "кроссовк"],
    "Одежда": ["одежд", "куртк", "обув", "джинс", "футболк", "платье", "кофт"],
    "Образование": ["курс", "книг", "учеб", "репетитор", "урок", "udemy", "coursera"],
    "Развлечения": ["кино", "концерт", "игр", "steam", "театр", "бар", "клуб", "боулинг"],
    "Подарки": ["подар", "цвет", "букет"],
    "Красота": ["стрижк", "барбер", "парикмахер", "маникюр", "космет"],
}
INCOME_CATEGORIES = {"Зарплата": ["зарплат", "зп", "аванс", "оклад"], "Фриланс": ["фриланс", "заказ", "проект"],
                     "Подарки": ["подар"], "Кэшбэк": ["кэшбэк", "кешбек", "cashback"], "Стипендия": ["стипенд"]}
INCOME_WORDS = ("доход", "зарплат", "зп", "получил", "получила", "пришл", "аванс", "стипенд", "кэшбэк", "кешбек",
                "премия", "фриланс")
EXPENSE_WORDS = ("потратил", "потратила", "заплатил", "заплатила", "купил", "купила", "оплатил", "оплатила",
                 "расход", "трата")
CURRENCY = {"тг": "KZT", "₸": "KZT", "тенге": "KZT", "kzt": "KZT", "руб": "RUB", "₽": "RUB", "rub": "RUB",
            "$": "USD", "usd": "USD", "долл": "USD", "€": "EUR", "eur": "EUR", "евро": "EUR"}

BOOK_RE = re.compile(r"^(?:/book|книга|книгу|прочитать книгу|читать книгу|book)[:\s]+(.+)$", re.I)
NOTE_RE = re.compile(r"^(?:/note|заметка|заметку|note|идея)[:\s]+(.+)$", re.I | re.S)
AMOUNT_RE = re.compile(
    r"(?<![\w.:])([+-]?)(\d{1,3}(?:[  ]\d{3})+|\d+(?:[.,]\d{1,2})?)\s*(к|k|тыс\.?|млн)?\s*"
    r"(тг|₸|тенге|kzt|руб\.?|₽|rub|\$|usd|долл\w*|€|eur|евро)?(?![\w:])", re.I)


@dataclass
class Parsed:
    kind: str  # task | expense | income | book | note
    title: str
    due_at: datetime | None = None
    has_time: bool = False
    amount: Decimal | None = None
    currency: str | None = None
    category: str | None = None
    occurred_on: date | None = None
    priority: int = 2
    tags: list[str] = field(default_factory=list)
    content: str = ""

    def public(self) -> dict:
        d = {"kind": self.kind, "title": self.title}
        if self.kind == "task":
            d |= {"due_at": self.due_at.isoformat() if self.due_at else None, "has_time": self.has_time,
                  "priority": self.priority, "tags": self.tags}
        elif self.kind in ("expense", "income"):
            d |= {"amount": str(self.amount), "currency": self.currency, "category": self.category,
                  "occurred_on": self.occurred_on.isoformat() if self.occurred_on else None}
        return d


def _guess_category(text: str, table: dict[str, list[str]]) -> str | None:
    words = re.findall(r"[\wа-яё]+", text.lower())
    joined = " ".join(words)
    for cat, stems in table.items():
        for s in stems:
            if " " in s and s in joined:
                return cat
            if any(w.startswith(s) for w in words):
                return cat
    return None


def _extract_when(text: str, now: datetime) -> tuple[str, date | None, time | None]:
    """Removes date/time expressions from text and returns (rest, day, time)."""
    today = now.date()
    day: date | None = None
    at: time | None = None
    s = f" {text} "

    def cut(m):
        nonlocal s
        s = s[:m.start()] + " " + s[m.end():]

    # time: "в 15:30", "в 9", "в 9 утра", "в 7 вечера", "15:30", "к 18:00"
    m = re.search(r"\s(?:в|к|до|at|by)\s+(\d{1,2})(?:[:.](\d{2}))?\s*(утра|дня|вечера|ночи|am|pm)?(?=\s)", s, re.I) \
        or re.search(r"\s(\d{1,2}):(\d{2})\s*(утра|дня|вечера|ночи|am|pm)?(?=\s)", s, re.I)
    if m:
        h, mi, part = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower()
        if part in ("вечера", "дня", "pm") and h < 12:
            h += 12
        if part in ("ночи",) and h == 12:
            h = 0
        if h < 24 and mi < 60:
            at = time(h, mi)
            cut(m)
    rel = {"сегодня": 0, "today": 0, "бүгін": 0, "завтра": 1, "tomorrow": 1, "ертең": 1, "послезавтра": 2,
           "вчера": -1, "yesterday": -1, "позавчера": -2}
    m = re.search(r"\s(" + "|".join(rel) + r")(?=\s)", s, re.I)
    if m:
        day = today + timedelta(days=rel[m.group(1).lower()])
        cut(m)
    if day is None:
        m = re.search(r"\sчерез\s+(\d+|неделю|месяц|день|час)\s*(дн\w*|недел\w*|час\w*|минут\w*)?(?=\s)", s, re.I)
        if m:
            n_raw, unit = m.group(1).lower(), (m.group(2) or "").lower()
            n = int(n_raw) if n_raw.isdigit() else 1
            unit = unit or n_raw
            if unit.startswith("недел"):
                day = today + timedelta(weeks=n)
            elif unit.startswith("месяц"):
                day = today + timedelta(days=30 * n)
            elif unit.startswith("час") or unit.startswith("минут"):
                delta = timedelta(hours=n) if unit.startswith("час") else timedelta(minutes=n)
                target = now + delta
                day, at = target.date() if target.date() >= today else today, target.time().replace(second=0,
                                                                                                   microsecond=0)
            else:
                day = today + timedelta(days=n)
            cut(m)
    if day is None:
        m = re.search(r"\s(?:в|во|on)?\s*(" + "|".join(WEEKDAYS) + r")(?=\s)", s, re.I)
        if m:
            wd = WEEKDAYS[m.group(1).lower()]
            ahead = (wd - today.weekday()) % 7 or 7
            day = today + timedelta(days=ahead)
            cut(m)
    if day is None:
        m = re.search(r"\s(\d{1,2})\s+(" + "|".join(MONTHS) + r")(?=\s)", s, re.I)
        if m:
            try:
                day = date(today.year, MONTHS[m.group(2).lower()], int(m.group(1)))
                if day < today - timedelta(days=60):
                    day = day.replace(year=today.year + 1)
                cut(m)
            except ValueError:
                pass
    if day is None:
        m = re.search(r"\s(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4}))?(?=\s)", s)
        if m:
            y = int(m.group(3)) if m.group(3) else today.year
            y = y + 2000 if y < 100 else y
            try:
                day = date(y, int(m.group(2)), int(m.group(1)))
                cut(m)
            except ValueError:
                pass
    if at and day is None:
        day = today if at > now.time().replace(tzinfo=None) else today + timedelta(days=1)
    return re.sub(r"\s+", " ", s).strip(), day, at


def _extract_amount(text: str):
    best = None
    for m in AMOUNT_RE.finditer(text):
        raw = re.sub(r"[  ]", "", m.group(2)).replace(",", ".")
        value = Decimal(raw)
        mult = (m.group(3) or "").lower()
        if mult in ("к", "k") or mult.startswith("тыс"):
            value *= 1000
        elif mult == "млн":
            value *= 1_000_000
        cur = m.group(4)
        # a bare 1-digit number is a count ("купить 2 хлеба"), not money
        if not cur and not mult and value < 10:
            continue
        if best is None or cur:
            best = (m, value, cur, m.group(1))
    if not best:
        return None
    m, value, cur, sign = best
    code = None
    if cur:
        cl = cur.lower().rstrip(".")
        code = next((v for k, v in CURRENCY.items() if cl.startswith(k)), None)
    rest = (text[:m.start()] + " " + text[m.end():]).strip()
    return value, code, sign, re.sub(r"\s+", " ", rest)


def _looks_like_task(words: list[str]) -> bool:
    first = words[0].lower() if words else ""
    return bool(re.search(r"(ть|ться|ти)$", first)) and first not in ("заплатить",)


def parse(text: str, user, now: datetime | None = None) -> Parsed:
    text = text.strip()
    tz = user_tz(user)
    now = now or datetime.now(tz)
    today = now.date()
    if m := BOOK_RE.match(text):
        return Parsed(kind="book", title=m.group(1).strip()[:300])
    if m := NOTE_RE.match(text):
        body = m.group(1).strip()
        return Parsed(kind="note", title=body.splitlines()[0][:120], content=body)

    tags = [w[1:][:60] for w in text.split() if w.startswith("#") and len(w) > 1]
    prio = 2
    words = []
    for w in text.split():
        lw = w.lower()
        if w.startswith("#") and len(w) > 1:
            continue
        if len(w) == 2 and w[0] == "!" and w[1] in "123":
            prio = int(w[1])
            continue
        if lw in ("срочно", "важно", "!!!", "!!"):
            prio = 1
            continue
        words.append(w)
    clean = " ".join(words)
    rest, day, at = _extract_when(clean, now)

    money = _extract_amount(rest)
    if money:
        value, code, sign, label = money
        lw = label.lower()
        is_income = sign == "+" or any(re.search(rf"(^|\s){w}", lw) for w in INCOME_WORDS)
        label_words = label.split()
        explicit = any(re.search(rf"(^|\s){w}", lw) for w in EXPENSE_WORDS)
        # "купить билеты 15000 тг" is a plan (task); "купил билеты 15000" / "кофе 1500 тг" is spending
        is_expense = sign == "-" or explicit or (code and not _looks_like_task(label_words))
        # "кофе 1500", "такси 2000 вчера": short label + amount = money; "купить 3 билета в 15" stays a task
        if value > 0 and (is_income or is_expense or (len(label_words) <= 5 and not _looks_like_task(label_words)
                                                       and not at)):
            kind = "income" if is_income and not sign == "-" else "expense"
            for w in (*INCOME_WORDS, *EXPENSE_WORDS, "на"):
                label = re.sub(rf"(?i)(^|\s){w}\w*(?=\s|$)", " ", label) if w != "на" else re.sub(
                    r"(?i)^\s*на\s+", "", label.strip())
            label = re.sub(r"\s+", " ", label).strip(" ,.-")
            table = INCOME_CATEGORIES if kind == "income" else EXPENSE_CATEGORIES
            cat = _guess_category(f"{label} {text}", table) or ("Другое" if kind == "expense" else "Доход")
            label = label[:1].upper() + label[1:]
            return Parsed(kind=kind, title=(label or cat)[:300], amount=value.quantize(Decimal("0.01")),
                          currency=code, category=cat, occurred_on=day or today)

    due = None
    if day:
        due = datetime.combine(day, at or time(23, 59), tzinfo=tz)
    title = rest or text
    title = title[:1].upper() + title[1:]
    return Parsed(kind="task", title=title[:300], due_at=due, has_time=bool(at), priority=prio, tags=tags)


def apply(db, user, p: Parsed) -> dict:
    """Creates the record through the regular API code paths. Returns {kind, id, title, ...}."""
    from app.models import Note, Reminder, Transaction

    out = p.public()
    if p.kind == "task":
        from app.api.v1.tasks import create_task
        from app.schemas import TaskCreate

        t = create_task(TaskCreate(title=p.title, due_at=p.due_at, priority=p.priority, tags=p.tags,
                                   category="quick"), db, user)
        out["id"] = str(t.id)
        if p.has_time and p.due_at and p.due_at > datetime.now(p.due_at.tzinfo):
            from sqlalchemy import select

            from app.core.time import utcnow
            from app.models import ConnectedAccount
            from app.services.reminders import compute_initial_next

            channels = ["in_app", "browser"]
            if db.scalar(select(ConnectedAccount.id).where(ConnectedAccount.user_id == user.id,
                                                           ConnectedAccount.provider == "telegram")):
                channels.append("telegram")
            r = Reminder(user_id=user.id, title=p.title, entity_type="task", entity_id=t.id, channels=channels,
                         first_fire_at=p.due_at - timedelta(minutes=15), timezone=user.profile.timezone)
            r.next_fire_at = compute_initial_next(r, utcnow())
            db.add(r)
            db.commit()
            out["reminder"] = True
        return out
    if p.kind in ("expense", "income"):
        tx = Transaction(user_id=user.id, kind=p.kind, amount=p.amount,
                         currency=p.currency or user.settings.currency or "KZT", category=p.category,
                         description=p.title, occurred_on=p.occurred_on)
        db.add(tx)
        db.commit()
        out |= {"id": str(tx.id), "currency": tx.currency}
        return out
    if p.kind == "book":
        from app.api.v1.learning import _book_read, quick_add_book

        b, created = quick_add_book(db, user, p.title)
        db.commit()
        r = _book_read(b)
        out |= {"id": str(b.id), "title": r.title, "author": r.author, "total_pages": r.total_pages,
                "cover_url": r.cover_url and str(r.cover_url), "created": created}
        return out
    if p.kind == "note":
        n = Note(user_id=user.id, title=p.title, content=p.content)
        db.add(n)
        db.commit()
        out["id"] = str(n.id)
        return out
    raise ValueError(p.kind)


def summary(r: dict, preview: bool = False) -> str:
    k = r["kind"]
    if preview and k == "book":
        return f"📚 Книга: {r['title']} — найду автора, обложку и число страниц"
    if preview and k == "task" and r.get("has_time"):
        r = {**r, "reminder": datetime.fromisoformat(r["due_at"]) > datetime.now(datetime.fromisoformat(
            r["due_at"]).tzinfo)}
    if k == "task":
        when = ""
        if r.get("due_at"):
            d = datetime.fromisoformat(r["due_at"])
            when = " · " + d.strftime("%d.%m") + (d.strftime(" %H:%M") if r.get("has_time") else "")
        return f"✅ Задача: {r['title']}{when}" + (" · напомню за 15 мин" if r.get("reminder") else "")
    if k in ("expense", "income"):
        sign = "−" if k == "expense" else "+"
        amount = f"{Decimal(r['amount']):,.0f}".replace(",", " ")
        return f"{'💸 Расход' if k == 'expense' else '💰 Доход'}: {sign}{amount} {r.get('currency') or ''} · " \
               f"{r['category']} · {r['title']}"
    if k == "book":
        extra = ", ".join(x for x in (r.get("author"), r.get("total_pages") and f"{r['total_pages']} стр.") if x)
        return ("📚 Книга добавлена: " if r.get("created", True) else "📚 Книга уже есть: ") + r["title"] + (
            f" ({extra})" if extra else "")
    return f"📝 Заметка: {r['title']}"
