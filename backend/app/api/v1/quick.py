"""One input for everything: a phrase becomes a task, expense, income, book or note."""
from typing import Annotated

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.core.deps import DB, CurrentUser
from app.services import quick_add as qa

router = APIRouter(prefix="/quick-add", tags=["quick-add"])


class QuickIn(BaseModel):
    text: Annotated[str, Field(min_length=1, max_length=2000)]
    preview: bool = False  # only parse: show what will be created


@router.post("")
def quick(payload: QuickIn, db: DB, user: CurrentUser):
    p = qa.parse(payload.text, user)
    if payload.preview:
        r = p.public()
        if r["kind"] in ("expense", "income") and not r.get("currency"):
            r["currency"] = user.settings.currency or "KZT"
        return {**r, "summary": qa.summary(r, preview=True), "created": False}
    r = qa.apply(db, user, p)
    return {**r, "summary": qa.summary(r), "created": True}
