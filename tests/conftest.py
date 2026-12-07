import json
from pathlib import Path

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from app import db
from app.config import Settings, get_settings
from app.models import Project, StepRun, User
from app.services import auth
from app.services.claude_agent import AgentResult, CallUsage

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(step: str) -> dict:
    return json.loads((FIXTURES / f"{step}.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def settings(tmp_path, monkeypatch):
    """Ізольовані налаштування: тимчасовий DATA_DIR, фіктивний токен, без читання .env."""
    s = Settings(
        _env_file=None, data_dir=tmp_path, claude_code_oauth_token="test-token", openai_api_key="test-openai-key",
    )
    get_settings.cache_clear()
    monkeypatch.setattr("app.config.get_settings", lambda: s)
    for mod in ("app.db", "app.pipeline.base", "app.services.claude_agent", "app.routes", "app.routes.export", "app.routes.creatives",
                "app.services.runner", "app.main"):
        monkeypatch.setattr(f"{mod}.get_settings", lambda: s, raising=False)
    return s


@pytest.fixture(autouse=True)
def engine(monkeypatch):
    from app import models  # noqa: F401

    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(eng)
    db.set_engine(eng)
    yield eng
    db.set_engine(None)


@pytest.fixture
def session(engine):
    with Session(engine) as s:
        yield s


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Будь-яка спроба реального виклику Claude у тестах — помилка."""

    async def _forbidden(*args, **kwargs):
        raise AssertionError("Реальний виклик Claude у тестах заборонено")

    monkeypatch.setattr("app.services.claude_agent._query_once", _forbidden)

    async def _forbidden_openai(*args, **kwargs):
        raise AssertionError("Реальний виклик OpenAI у тестах заборонено")

    monkeypatch.setattr("app.services.openai_images._call_openai", _forbidden_openai)


@pytest.fixture
def user(session) -> User:
    return auth.create_user(session, "owner@example.com", "root")


def login(client, session: Session, user: User) -> str:
    """Створює сесію користувача й ставить її cookie на тестовий клієнт. Повертає сирий токен."""
    token = auth.create_session(session, user.id)
    client.cookies.set(auth.SESSION_COOKIE, token)
    return token


@pytest.fixture
def project(session, user) -> Project:
    brief = load_fixture("brief")["brief"]
    p = Project(user_id=user.id, name="Кав'ярня «Зерно»", raw_input="Кав'ярня у Львові…",
                brief_json=json.dumps(brief, ensure_ascii=False))
    session.add(p)
    session.commit()
    session.refresh(p)
    return p


def add_run(session: Session, project_id: int, step: str, status: str = "done", output: dict | None = None) -> StepRun:
    run = StepRun(
        project_id=project_id, step=step, status=status,
        output_json=json.dumps(output if output is not None else load_fixture(step), ensure_ascii=False),
    )
    session.add(run)
    session.commit()
    session.refresh(run)
    return run


@pytest.fixture
def mock_step_run(monkeypatch):
    """Підміняє Step.run: повертає фікстуру кроку замість виклику Claude."""
    calls: list[tuple[str, dict]] = []
    failures: dict[str, Exception] = {}

    async def fake_run(self, input_data, on_event=None):
        calls.append((self.name, input_data))
        if self.name in failures:
            raise failures[self.name]
        if on_event:
            await on_event("search", f"запит для {self.name}")
        output = self.output_schema.model_validate(load_fixture(self.name))
        return AgentResult(output=output, usages=[CallUsage(input_tokens=100, output_tokens=50, cost_usd=0.01)])

    monkeypatch.setattr("app.pipeline.base.Step.run", fake_run)
    return calls, failures


# Мінімальний валідний PNG 1×1 (Pillow у проєкті не використовується).
PNG_1PX = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)


@pytest.fixture
def mock_openai(monkeypatch):
    """Підміняє _call_openai: повертає PNG_1PX і фіктивний usage. failures[prompt] = Exception."""
    calls: list[dict] = []
    failures: dict[str, Exception] = {}

    async def fake_call(prompt, size, settings):
        calls.append({"prompt": prompt, "size": size, "model": settings.openai_image_model})
        if prompt in failures:
            raise failures[prompt]
        return PNG_1PX, {"input_tokens": 50, "input_tokens_details": {"text_tokens": 50}, "output_tokens": 1000}

    monkeypatch.setattr("app.services.openai_images._call_openai", fake_call)
    return calls, failures
