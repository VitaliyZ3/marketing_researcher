from datetime import timezone
from pathlib import Path

from fastapi import HTTPException
from fastapi.templating import Jinja2Templates
from sqlmodel import Session

from app.config import get_settings
from app.models import Project

templates = Jinja2Templates(directory=Path(__file__).resolve().parent.parent / "templates")

STATUS_LABELS = {
    None: "не запускався",
    "pending": "в черзі",
    "running": "виконується",
    "done": "готово",
    "failed": "помилка",
    "stale": "застаріло",
}
templates.env.globals["STATUS_LABELS"] = STATUS_LABELS
templates.env.globals["has_token"] = lambda: get_settings().has_token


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
