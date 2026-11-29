"""Automatic habit check-ins from data the user already records elsewhere in LIFE OS.

A habit with auto_source gets a HabitLog for the day computed from that source: reading sessions (pages, or minutes
for duration habits), workouts (incl. Strava imports), focus timer, learning sessions, flashcard reviews, journal
entries, GitHub contributions, health logs (sleep/water/walking). A log the user set by hand is never overwritten:
auto logs are marked with note == AUTO_NOTE."""
from datetime import date, datetime, time, timedelta

from sqlalchemy import func, select

from app.core.time import local_today, user_tz

AUTO_NOTE = "auto"
SOURCES = {
    "reading": "Чтение книг", "workout": "Тренировки", "focus": "Фокус-таймер", "learning": "Обучение",
    "flashcards": "Повторение карточек", "journal": "Дневник", "github": "Коммиты в GitHub",
    "sleep": "Сон (часы)", "water": "Вода", "walking": "Шаги / ходьба",
}


def _bounds(user, d: date):
    tz = user_tz(user)
    return datetime.combine(d, time.min, tzinfo=tz), datetime.combine(d + timedelta(days=1), time.min, tzinfo=tz)


def source_value(db, user, source: str, d: date, duration: bool) -> float:
    from app.models import (ConnectedAccount, FlashcardReview, FocusSession, HealthLog, JournalEntry,
                            LearningSession, ReadingSession, Workout)

    start, end = _bounds(user, d)
    uid = user.id
    if source == "reading":
        col = ReadingSession.minutes if duration else ReadingSession.pages
        return float(db.scalar(select(func.coalesce(func.sum(col), 0)).where(
            ReadingSession.user_id == uid, ReadingSession.read_on == d)) or 0)
    if source == "workout":
        if duration:
            return float(db.scalar(select(func.coalesce(func.sum(Workout.duration_minutes), 0)).where(
                Workout.user_id == uid, Workout.performed_on == d)) or 0)
        return float(db.scalar(select(func.count()).where(Workout.user_id == uid, Workout.performed_on == d)) or 0)
    if source == "focus":
        secs = db.scalar(select(func.coalesce(func.sum(FocusSession.focused_seconds), 0)).where(
            FocusSession.user_id == uid, FocusSession.kind != "break", FocusSession.started_at >= start,
            FocusSession.started_at < end)) or 0
        return round(secs / 60, 1) if duration else float(secs > 0) * max(1, round(secs / 1500))
    if source == "learning":
        mins = db.scalar(select(func.coalesce(func.sum(LearningSession.duration_minutes), 0)).where(
            LearningSession.user_id == uid, LearningSession.started_at >= start,
            LearningSession.started_at < end)) or 0
        return float(mins) if duration else float(mins > 0)
    if source == "flashcards":
        return float(db.scalar(select(func.count()).where(
            FlashcardReview.user_id == uid, FlashcardReview.reviewed_at >= start,
            FlashcardReview.reviewed_at < end)) or 0)
    if source == "journal":
        return float(db.scalar(select(func.count()).where(
            JournalEntry.user_id == uid, JournalEntry.deleted_at.is_(None), JournalEntry.entry_date == d)) or 0)
    if source == "github":
        acc = db.scalar(select(ConnectedAccount).where(ConnectedAccount.user_id == uid,
                                                       ConnectedAccount.provider == "github"))
        days = dict(((acc.meta or {}).get("github") or {}).get("days") or []) if acc else {}
        return float(days.get(d.isoformat(), 0))
    if source in ("sleep", "water", "walking"):
        return float(db.scalar(select(func.coalesce(func.sum(HealthLog.value), 0)).where(
            HealthLog.user_id == uid, HealthLog.kind == source, HealthLog.log_date == d)) or 0)
    return 0.0


def sync_habits(db, user, days: int = 2) -> int:
    """Recompute auto habits for today and the previous days-1 days. Returns number of changed logs."""
    from app.models import Habit, HabitLog
    from app.services import gamification as gm
    from app.services.habits import is_scheduled_day

    habits = db.scalars(select(Habit).where(Habit.user_id == user.id, Habit.deleted_at.is_(None),
                                            Habit.is_active.is_(True), Habit.auto_source.is_not(None))).all()
    if not habits:
        return 0
    today = local_today(user)
    changed = 0
    for h in habits:
        target = 1 if h.kind == "boolean" else h.target
        for i in range(days):
            d = today - timedelta(days=i)
            if d < h.start_date or (h.end_date and d > h.end_date) or not is_scheduled_day(h, d):
                continue
            raw = source_value(db, user, h.auto_source, d, duration=h.kind == "duration")
            value = float(raw > 0) if h.kind == "boolean" else raw
            lg = db.scalar(select(HabitLog).where(HabitLog.habit_id == h.id, HabitLog.log_date == d))
            if lg and lg.note != AUTO_NOTE:
                continue  # manual check-in wins
            key = f"habit_check:{h.id}:{d.isoformat()}"
            if value <= 0:
                if lg:
                    db.delete(lg)
                    gm.revoke(db, user, "habit_check", "habit", h.id, key=key)
                    changed += 1
                continue
            status = "done" if value >= target else "partial"
            if lg is None:
                lg = HabitLog(user_id=user.id, habit_id=h.id, log_date=d, value=value, status=status, note=AUTO_NOTE)
                db.add(lg)
                changed += 1
            elif (lg.value, lg.status) != (value, status):
                lg.value, lg.status = value, status
                changed += 1
            else:
                continue
            db.flush()
            if status == "done":
                gm.award(db, user, "habit_check", "habit", h.id, key=key)
            else:
                gm.revoke(db, user, "habit_check", "habit", h.id, key=key)
    if changed:
        db.commit()
    return changed
