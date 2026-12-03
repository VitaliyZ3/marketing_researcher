import re
from pathlib import Path

import pytest

from app.pipeline.base import PIPELINE_ORDER
from app.routes import STEP_BLURBS
from app.routes.steps import next_action, steps_context
from tests.conftest import add_run

ROOT = Path(__file__).resolve().parent.parent
EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿⭐⏳✅❌▶️]")


def _ui_files() -> list[Path]:
    files = [*ROOT.glob("app/templates/**/*.html"), *ROOT.glob("app/static/*")]
    return files + [ROOT / "app/services/runner.py", ROOT / "app/routes/creatives.py"]


def test_no_emoji_in_ui():
    found = [
        f"{path.relative_to(ROOT)}:{n}: {line.strip()}"
        for path in _ui_files()
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if EMOJI.search(line)
    ]
    assert not found, "Емодзі в інтерфейсі:\n" + "\n".join(found)


def test_step_blurbs_cover_pipeline():
    assert set(STEP_BLURBS) == set(PIPELINE_ORDER)


def _next(session, project) -> dict:
    return next_action(steps_context(session, project)["cards"])


def test_next_action_nothing_run(session, project):
    assert _next(session, project) == {"kind": "run_all", "step": None, "label": "Запустити все"}


def test_next_action_partially_done(session, project):
    add_run(session, project.id, "trends")
    na = _next(session, project)
    assert (na["kind"], na["step"]) == ("run_step", "audience")
    assert na["label"] == "Запустити: Цільова аудиторія"


def test_next_action_failed_step_needs_rerun(session, project):
    add_run(session, project.id, "trends", status="failed")
    assert (_next(session, project)["kind"], _next(session, project)["step"]) == ("run_step", "trends")


def test_next_action_stale_wins_over_unrun(session, project):
    add_run(session, project.id, "trends", status="stale")  # audience ще не запускали
    assert _next(session, project)["kind"] == "refresh_stale"


def test_next_action_all_done(session, project):
    for step in PIPELINE_ORDER:
        add_run(session, project.id, step)
    assert _next(session, project)["kind"] == "all_done"


@pytest.mark.parametrize("status", ["running", "pending"])
def test_next_action_busy(session, project, status):
    add_run(session, project.id, "trends")
    add_run(session, project.id, "audience", status=status)
    assert (_next(session, project)["kind"], _next(session, project)["step"]) == ("busy", "audience")
