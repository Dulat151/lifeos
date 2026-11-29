"""Overdue date-only tasks move to today by themselves (preference auto_rollover, on by default).
Tasks with a concrete time (meetings, calls) and recurring tasks are left alone."""
from datetime import datetime, time

from sqlalchemy import select

from app.core.time import local_today, user_tz


def rollover(db, user) -> int:
    from app.models import Task

    prefs = dict(user.settings.preferences or {})
    if prefs.get("auto_rollover") is False:
        return 0
    today = local_today(user)
    if prefs.get("last_rollover") == today.isoformat():
        return 0
    tz = user_tz(user)
    start = datetime.combine(today, time.min, tzinfo=tz)
    moved = 0
    for t in db.scalars(select(Task).where(
            Task.user_id == user.id, Task.deleted_at.is_(None), Task.archived.is_(False), Task.is_template.is_(False),
            Task.status.notin_(("done", "cancelled")), Task.recurrence_rule.is_(None),
            Task.due_at.is_not(None), Task.due_at < start)):
        local = t.due_at.astimezone(tz)
        if (local.hour, local.minute) != (23, 59):  # has a real time -> keep it overdue, it's an appointment
            continue
        t.due_at = datetime.combine(today, time(23, 59), tzinfo=tz)
        moved += 1
    prefs["last_rollover"] = today.isoformat()
    prefs["last_rollover_moved"] = moved
    user.settings.preferences = prefs
    db.commit()
    return moved
