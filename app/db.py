from collections.abc import Iterator
from datetime import datetime, timezone

from sqlalchemy.engine import Engine
from sqlmodel import Session, SQLModel, create_engine, select

from app.config import get_settings

_engine: Engine | None = None


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        settings = get_settings()
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        _engine = create_engine(
            f"sqlite:///{settings.db_path}", connect_args={"check_same_thread": False}
        )
    return _engine


def set_engine(engine: Engine) -> None:
    """Підміна engine (використовується в тестах)."""
    global _engine
    _engine = engine


def init_db() -> None:
    from app import models  # noqa: F401  — реєстрація таблиць

    SQLModel.metadata.create_all(get_engine())
    _fail_interrupted_runs()
    _fail_interrupted_images()


def _fail_interrupted_runs() -> None:
    """Після перезапуску сервера in-memory задачі втрачено — позначаємо їх як failed."""
    from app.models import StepRun

    with Session(get_engine()) as session:
        runs = session.exec(select(StepRun).where(StepRun.status.in_(["running", "pending"]))).all()
        for run in runs:
            run.status = "failed"
            run.error = "Запуск перервано перезапуском сервера. Запустіть крок ще раз."
            run.finished_at = datetime.now(timezone.utc)
            session.add(run)
        session.commit()


def _fail_interrupted_images() -> None:
    """Генерація зображень теж живе в пам'яті процесу — перервані позначаємо як failed."""
    from app.models import Creative

    with Session(get_engine()) as session:
        creatives = session.exec(select(Creative).where(Creative.image_status == "generating")).all()
        for creative in creatives:
            creative.image_status = "failed"
            creative.image_error = "Генерацію перервано перезапуском застосунку."
            session.add(creative)
        session.commit()


def get_session() -> Iterator[Session]:
    with Session(get_engine()) as session:
        yield session
