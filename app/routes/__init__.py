from datetime import timezone
from pathlib import Path

from fastapi import HTTPException
from fastapi.templating import Jinja2Templates
from sqlmodel import Session

from app.config import get_settings
from app.models import Project

templates = Jinja2Templates(directory=Path(__file__).resolve().parent.parent / "templates")

STATUS_LABELS = {
    None: "Ще не запускали",
    "pending": "У черзі",
    "running": "Працюю…",
    "done": "Готово",
    "failed": "Не вдалося",
    "stale": "Варто оновити",
}
# Одне речення для маркетолога: що дає крок.
STEP_BLURBS = {
    "trends": "Що зараз відбувається у вашій ніші — з джерелами й датами.",
    "audience": "Хто ваші клієнти: сегменти, портрети покупців і що ними рухає.",
    "strategy": "Як говорити з аудиторією: позиціонування, меседжі, канали й цілі.",
    "content_plan": "Що й де публікувати наступні 14 днів — з темами, текстами й закликами.",
    "creatives": "Готові описи зображень для публікацій, які можна відредагувати й скопіювати.",
}
templates.env.globals["STATUS_LABELS"] = STATUS_LABELS
templates.env.globals["STEP_BLURBS"] = STEP_BLURBS
templates.env.globals["has_token"] = lambda: get_settings().has_token
templates.env.globals["has_openai_key"] = lambda: get_settings().has_openai_key
templates.env.globals["max_images_per_run"] = lambda: get_settings().max_images_per_run


def _local_dt(value):
    """Дати зберігаються в UTC; SQLite повертає їх без tzinfo."""
    if not value:
        return ""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone().strftime("%d.%m.%Y %H:%M")


templates.env.filters["dt"] = _local_dt


def get_project_or_404(session: Session, project_id: int) -> Project:
    project = session.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Проєкт не знайдено")
    return project
