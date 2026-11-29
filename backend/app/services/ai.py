"""LLM integration (server side only). Providers: Anthropic, OpenAI or Google Gemini.

The model never writes to the database. It can only *propose* actions through tools; each proposal is stored
as ai_tool_actions(status='pending') and executed only after the user confirms it in the UI.
Context sent to the model is limited to modules the user allowed in settings.ai_context.
"""
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import timedelta

import httpx
from sqlalchemy import select

from app.core.config import settings
from app.core.time import local_today, user_tz, utcnow

log = logging.getLogger("lifeos.ai")


class AINotConfigured(RuntimeError):
    pass


class AIProviderError(RuntimeError):
    pass


TOOLS = [
    {"name": "create_task", "description": "Предложить создать задачу (требует подтверждения пользователя).",
     "input_schema": {"type": "object", "properties": {
         "title": {"type": "string"}, "description": {"type": "string"},
         "priority": {"type": "integer", "minimum": 1, "maximum": 4},
         "due_at": {"type": "string", "description": "ISO 8601 с часовым поясом"},
         "goal_id": {"type": "string"}}, "required": ["title"]}},
    {"name": "create_habit", "description": "Предложить создать привычку.",
     "input_schema": {"type": "object", "properties": {
         "title": {"type": "string"}, "description": {"type": "string"},
         "frequency": {"type": "string", "enum": ["daily", "weekly", "selected_days", "monthly"]},
         "kind": {"type": "string", "enum": ["boolean", "numeric", "duration"]},
         "target": {"type": "number"}, "unit": {"type": "string"}}, "required": ["title"]}},
    {"name": "create_goal", "description": "Предложить создать цель с этапами.",
     "input_schema": {"type": "object", "properties": {
         "title": {"type": "string"}, "description": {"type": "string"},
         "category": {"type": "string"}, "deadline": {"type": "string", "description": "YYYY-MM-DD"},
         "milestones": {"type": "array", "items": {"type": "string"}}}, "required": ["title"]}},
    {"name": "create_event", "description": "Предложить добавить событие в календарь.",
     "input_schema": {"type": "object", "properties": {
         "title": {"type": "string"}, "starts_at": {"type": "string"}, "ends_at": {"type": "string"},
         "description": {"type": "string"}}, "required": ["title", "starts_at", "ends_at"]}},
    {"name": "create_study_plan", "description": "Предложить учебный план: курс с уроками.",
     "input_schema": {"type": "object", "properties": {
         "course_title": {"type": "string"}, "description": {"type": "string"},
         "weekly_minutes_goal": {"type": "integer"},
         "lessons": {"type": "array", "items": {"type": "string"}}}, "required": ["course_title", "lessons"]}},
    {"name": "create_flashcards", "description": "Предложить создать колоду карточек.",
     "input_schema": {"type": "object", "properties": {
         "deck_title": {"type": "string"},
         "cards": {"type": "array", "items": {"type": "object", "properties": {
             "front": {"type": "string"}, "back": {"type": "string"}}, "required": ["front", "back"]}}},
         "required": ["deck_title", "cards"]}},
]
TOOL_NAMES = {t["name"] for t in TOOLS}

MODE_PROMPTS = {
    "chat": "",
    "plan_day": "Составь реалистичный план на сегодня на основе задач, событий и привычек пользователя.",
    "plan_week": "Составь план на неделю на основе целей, задач и календаря.",
    "analyze_goals": "Проанализируй цели пользователя и их прогресс, укажи риски и следующие шаги.",
    "decompose_goal": "Разбей цель на этапы и конкретные задачи; предложи их через инструменты.",
    "suggest_habits": "Предложи 3-5 привычек, поддерживающих цели пользователя.",
    "analyze_tasks": "Проанализируй задачи: приоритеты, просрочки, перегрузку.",
    "study_plan": "Создай учебный план и предложи его через create_study_plan.",
    "flashcards": "Сгенерируй учебные карточки по теме и предложи их через create_flashcards.",
    "quiz": "Составь тест с вариантами ответов по теме, ответы в конце.",
    "weekly_report": "Сделай еженедельный отчёт строго по предоставленным данным.",
    "monthly_report": "Сделай ежемесячный отчёт строго по предоставленным данным.",
    "journal_help": "Помоги с рефлексией: задай вопросы, предложи структуру записи.",
}

SYSTEM = (
    "Ты — AI-ассистент LIFE OS, персональной системы саморазвития. Отвечай на языке пользователя ({lang}). "
    "Используй ТОЛЬКО данные из блока CONTEXT; если данных нет — так и скажи, не выдумывай статистику и факты. "
    "Изменять данные ты не можешь: чтобы что-то создать, вызови инструмент — пользователь подтвердит. "
    "Не ставь медицинских диагнозов и не давай опасных рекомендаций. Сегодня {today}, часовой пояс {tz}."
)


@dataclass
class LLMResult:
    text: str
    tool_calls: list[dict] = field(default_factory=list)


def build_context(db, user) -> dict:
    from app.api.v1.goals import goal_progress
    from app.models import CalendarEvent, Course, Goal, Habit, JournalEntry, Task, Workout

    allow = user.settings.ai_context or {}
    today = local_today(user)
    ctx: dict = {"today": today.isoformat(), "timezone": user.profile.timezone}
    if allow.get("goals"):
        ctx["goals"] = [{"id": str(g.id), "title": g.title, "category": g.category, "deadline": str(g.deadline),
                         "progress": goal_progress(db, g)} for g in db.scalars(select(Goal).where(
                            Goal.user_id == user.id, Goal.deleted_at.is_(None), Goal.status == "active").limit(20))]
    if allow.get("tasks"):
        ctx["open_tasks"] = [{"title": t.title, "priority": t.priority, "status": t.status,
                              "due_at": t.due_at.astimezone(user_tz(user)).isoformat() if t.due_at else None} for t in db.scalars(
            select(Task).where(Task.user_id == user.id, Task.deleted_at.is_(None), Task.is_template.is_(False),
                               Task.status.notin_(("done", "cancelled"))).order_by(Task.due_at.asc().nulls_last())
            .limit(40))]
    if allow.get("habits"):
        from app.api.v1.habits import _read

        ctx["habits"] = [{"title": h.title, "frequency": h.frequency, "streak": r.current_streak,
                          "today": r.today_status} for h in db.scalars(select(Habit).where(
                            Habit.user_id == user.id, Habit.deleted_at.is_(None), Habit.is_active.is_(True)).limit(30))
                         for r in [_read(db, user, h, today)]]
    if allow.get("calendar"):
        now = utcnow()
        ctx["events_next_7_days"] = [{"title": e.title, "starts_at": e.starts_at.astimezone(user_tz(user)).isoformat()}
                                     for e in db.scalars(select(CalendarEvent).where(
                                         CalendarEvent.user_id == user.id, CalendarEvent.deleted_at.is_(None),
                                         CalendarEvent.starts_at >= now,
                                         CalendarEvent.starts_at < now + timedelta(days=7)).limit(30))]
    if allow.get("learning"):
        ctx["courses"] = [c.title for c in db.scalars(select(Course).where(
            Course.user_id == user.id, Course.deleted_at.is_(None), Course.status == "active").limit(20))]
    if allow.get("journal"):
        ctx["recent_journal"] = [{"date": e.entry_date.isoformat(), "kind": e.kind, "mood": e.mood,
                                  "text": e.body[:500]} for e in db.scalars(select(JournalEntry).where(
                                    JournalEntry.user_id == user.id, JournalEntry.deleted_at.is_(None))
                                    .order_by(JournalEntry.entry_date.desc()).limit(5))]
    if allow.get("finance"):
        from app.api.v1.life import finance_report

        r = finance_report(db, user)
        ctx["finance_this_month"] = {k: r[k] for k in ("currency", "income", "expense", "balance", "by_category")}
    if allow.get("health"):
        ctx["workouts_last_30_days"] = len(db.scalars(select(Workout.id).where(
            Workout.user_id == user.id, Workout.performed_on >= today - timedelta(days=30))).all())
    if any(k in allow for k in ("tasks", "habits")):
        from app.services.analytics import compute

        a = compute(db, user, today - timedelta(days=6), today)
        ctx["last_7_days_metrics"] = {k: a[k] for k in ("task_completion_rate", "habit_completion_rate",
                                                        "focus_hours", "learning_hours", "productivity_score")}
    return ctx


class Provider:
    def complete(self, system: str, messages: list[dict], tools: bool = True) -> LLMResult:  # pragma: no cover
        raise NotImplementedError


class AnthropicProvider(Provider):
    def complete(self, system, messages, tools=True):
        if not settings.anthropic_api_key:
            raise AINotConfigured("ANTHROPIC_API_KEY не задан на сервере")
        import anthropic

        client = anthropic.Anthropic(api_key=settings.anthropic_api_key, timeout=60)
        try:
            resp = client.messages.create(model=settings.anthropic_model, max_tokens=2000, system=system,
                                          messages=messages, **({"tools": TOOLS} if tools else {}))
        except anthropic.APIError as e:
            raise AIProviderError(f"Ошибка провайдера AI: {getattr(e, 'message', str(e))}") from e
        text = "".join(b.text for b in resp.content if b.type == "text")
        calls = [{"name": b.name, "arguments": b.input} for b in resp.content if b.type == "tool_use"]
        return LLMResult(text=text, tool_calls=calls)


class OpenAIProvider(Provider):
    def complete(self, system, messages, tools=True):
        if not settings.openai_api_key:
            raise AINotConfigured("OPENAI_API_KEY не задан на сервере")
        fns = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                 "parameters": t["input_schema"]}} for t in TOOLS] if tools else []
        try:
            r = httpx.post("https://api.openai.com/v1/chat/completions", timeout=60,
                           headers={"Authorization": f"Bearer {settings.openai_api_key}"},
                           json={"model": settings.openai_model, **({"tools": fns} if fns else {}),
                                 "messages": [{"role": "system", "content": system}, *messages]})
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise AIProviderError(f"Ошибка провайдера AI: {e}") from e
        msg = r.json()["choices"][0]["message"]
        calls = [{"name": c["function"]["name"], "arguments": json.loads(c["function"]["arguments"] or "{}")}
                 for c in msg.get("tool_calls") or []]
        return LLMResult(text=msg.get("content") or "", tool_calls=calls)


GEMINI_SCHEMA_KEYS = {"type", "properties", "required", "items", "enum", "description", "format", "nullable"}


def _gemini_schema(schema: dict) -> dict:
    """Gemini accepts an OpenAPI subset: drop keywords it rejects (minimum/maximum...)."""
    out = {k: v for k, v in schema.items() if k in GEMINI_SCHEMA_KEYS}
    if "properties" in out:
        out["properties"] = {k: _gemini_schema(v) for k, v in out["properties"].items()}
    if "items" in out:
        out["items"] = _gemini_schema(out["items"])
    return out


class GeminiProvider(Provider):
    """Google Gemini via the Generative Language API; falls back to Vertex AI (express mode) for keys
    that only work there. The key is sent in a header, never in the URL."""

    ENDPOINTS = ("https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                 "https://aiplatform.googleapis.com/v1/publishers/google/models/{model}:generateContent")

    # Free-tier Gemini models are often overloaded (503) or rate-limited (429): walk this chain until one answers.
    # Google retires model ids for new keys (e.g. gemini-2.5-flash-lite), so the "-latest" alias goes first.
    FALLBACK_MODELS = ("gemini-2.5-flash", "gemini-flash-lite-latest", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite")
    TRANSIENT = (408, 429, 500, 502, 503, 504)
    BUDGET_SECONDS = 90  # whole request; the web proxy allows 120 s

    def _post(self, model, body, timeout):
        """Generative Language API first; Vertex express only for keys that the first endpoint rejects.
        If both refuse, the first answer wins (a 404 there means 'model retired', not 'bad key')."""
        first = None
        for url in self.ENDPOINTS:
            r = httpx.post(url.format(model=model), json=body, timeout=timeout,
                           headers={"x-goog-api-key": settings.gemini_api_key})
            key_rejected = r.status_code in (401, 403, 404) or (r.status_code == 400 and "API_KEY" in r.text)
            if not key_rejected:
                return r
            first = first or r
        return first if first.status_code == 404 else r

    @staticmethod
    def _error_text(r) -> str:
        try:
            return r.json().get("error", {}).get("message", "")
        except ValueError:
            return r.text[:200]

    def complete(self, system, messages, tools=True):
        if not settings.gemini_api_key:
            raise AINotConfigured("GEMINI_API_KEY не задан на сервере")
        # Gemini rejects empty parts and two turns of the same role in a row: clean the history first
        contents: list[dict] = []
        for m in messages:
            if not (m.get("content") or "").strip():
                continue
            role = "model" if m["role"] == "assistant" else "user"
            if contents and contents[-1]["role"] == role:
                contents[-1]["parts"][0]["text"] += "\n\n" + m["content"]
            else:
                contents.append({"role": role, "parts": [{"text": m["content"]}]})
        while contents and contents[0]["role"] != "user":
            contents.pop(0)
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": contents,
            "tools": [{"functionDeclarations": [{"name": t["name"], "description": t["description"],
                                                 "parameters": _gemini_schema(t["input_schema"])} for t in TOOLS]}],
            "generationConfig": {"maxOutputTokens": 8192},
        }
        if not tools:
            body.pop("tools")
        if tools:
            models = list(dict.fromkeys((settings.gemini_model, *self.FALLBACK_MODELS)))
            deadline = time.monotonic() + self.BUDGET_SECONDS
        else:  # short one-shot helpers (book lookup, quick add): fast lite models, small budget
            models = ["gemini-flash-lite-latest", "gemini-2.5-flash", "gemini-3.5-flash-lite"]
            deadline = time.monotonic() + 30
        last = ""
        for i, model in enumerate(models):
            left = deadline - time.monotonic()
            if left < 5:
                break
            # leave time for the fallbacks: the first models get a share, the last one gets the rest
            timeout = left if i == len(models) - 1 else min(20.0, max(10.0, left / 2))
            try:
                r = self._post(model, body, timeout)
            except httpx.TimeoutException:
                last = "timeout"
                log.warning("gemini %s timed out", model)
                continue
            except httpx.HTTPError as e:
                last = "network"
                log.warning("gemini %s network error: %s", model, e)
                continue
            if r.status_code == 404:  # model not available for this key: try the next one
                last = f"404 {self._error_text(r)}"
                continue
            if r.status_code in self.TRANSIENT:
                last = str(r.status_code)
                log.warning("gemini %s -> %s %s", model, r.status_code, self._error_text(r)[:120])
                continue
            if r.status_code != 200:
                raise AIProviderError(f"Ошибка Gemini ({r.status_code}): {self._error_text(r)}")
            result = self._parse(r.json())
            if result.text.strip() or result.tool_calls:
                return result
            last = "empty"
        if last == "429":
            raise AIProviderError("Лимит бесплатных запросов к Gemini исчерпан. Подождите минуту и повторите.")
        if last == "empty":
            raise AIProviderError("ИИ вернул пустой ответ. Попробуйте переформулировать вопрос.")
        raise AIProviderError("Серверы Gemini сейчас перегружены. Подождите немного и нажмите «Повторить».")

    @staticmethod
    def _parse(data: dict) -> LLMResult:
        cands = data.get("candidates") or []
        if not cands:
            reason = (data.get("promptFeedback") or {}).get("blockReason")
            if reason:
                raise AIProviderError(f"Gemini отклонил запрос: {reason}")
            return LLMResult(text="")
        parts = (cands[0].get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        calls = [{"name": p["functionCall"]["name"], "arguments": p["functionCall"].get("args") or {}}
                 for p in parts if "functionCall" in p]
        return LLMResult(text=text, tool_calls=calls)


PROVIDERS = {"anthropic": (AnthropicProvider, "anthropic_api_key"), "openai": (OpenAIProvider, "openai_api_key"),
             "gemini": (GeminiProvider, "gemini_api_key")}


def provider_name() -> str:
    """Explicit AI_PROVIDER wins; 'auto' picks the first provider whose key is set."""
    if settings.ai_provider in PROVIDERS:
        return settings.ai_provider
    for name, (_, key) in PROVIDERS.items():
        if getattr(settings, key):
            return name
    return "anthropic"


def get_provider() -> Provider:
    return PROVIDERS[provider_name()][0]()


def is_configured() -> bool:
    return bool(getattr(settings, PROVIDERS[provider_name()][1]))


def ask_json(prompt: str):
    """One-shot question that must be answered with JSON (no tools). Returns parsed JSON or None."""
    if not is_configured():
        return None
    res = get_provider().complete("Отвечай только валидным JSON без пояснений и без markdown.",
                                  [{"role": "user", "content": prompt}], tools=False)
    text = res.text.strip()
    if text.startswith("```"):
        text = text.strip("`").removeprefix("json").strip()
    try:
        return json.loads(text)
    except ValueError:
        start, end = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=-1), max(
            text.rfind("}"), text.rfind("]"))
        if start >= 0 and end > start:
            try:
                return json.loads(text[start:end + 1])
            except ValueError:
                return None
    return None
