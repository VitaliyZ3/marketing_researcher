import asyncio
import json

from sqlmodel import select

from app.models import Creative, StepRun, UsageLog
from app.pipeline.base import latest_run
from app.services import runner
from app.services.claude_agent import CallUsage, ClaudeAgentError
from tests.conftest import add_run


async def _collect(run_id: int) -> list[dict]:
    return [e async for e in runner.subscribe(run_id, finished_in_db=False)]


async def test_execute_run_success(session, project, mock_step_run):
    for step in ("trends", "audience", "strategy", "content_plan"):
        add_run(session, project.id, step)
    add_run(session, project.id, "creatives")  # має стати застарілим після нового content_plan
    run = runner.create_run(session, project.id, "content_plan")

    ok = await runner.execute_run(run.id)
    assert ok
    session.expire_all()
    done = session.get(StepRun, run.id)
    assert done.status == "done"
    assert json.loads(done.output_json)["items"][0]["ref"] == "D1-1"
    assert json.loads(done.input_json).keys() == {"brief", "strategy", "audience"}
    assert latest_run(session, project.id, "creatives").status == "stale"
    usage = session.exec(select(UsageLog)).all()
    assert [(u.step, u.cost_usd) for u in usage] == [("content_plan", 0.01)]

    events = await _collect(run.id)
    assert events[-1]["event"] == "done"
    assert any("запит для content_plan" in e["data"] for e in events if e["event"] == "log")


async def test_creatives_run_creates_creative_rows(session, project, mock_step_run):
    for step in ("trends", "audience", "strategy", "content_plan"):
        add_run(session, project.id, step)
    run = runner.create_run(session, project.id, "creatives")
    assert await runner.execute_run(run.id)
    rows = session.exec(select(Creative).where(Creative.step_run_id == run.id)).all()
    assert [(c.plan_item_ref, c.format) for c in rows] == [("D1-1", "1:1"), ("D3-1", "9:16")]


async def test_execute_run_failure_is_reported(session, project, mock_step_run):
    _, failures = mock_step_run
    failures["trends"] = ClaudeAgentError("Досягнуто ліміту запитів підписки Claude.", [CallUsage(5, 0, 0.002)])
    run = runner.create_run(session, project.id, "trends")

    assert not await runner.execute_run(run.id)
    session.expire_all()
    failed = session.get(StepRun, run.id)
    assert failed.status == "failed"
    assert "ліміту" in failed.error
    assert session.exec(select(UsageLog)).one().cost_usd == 0.002
    events = await _collect(run.id)
    assert events[-1]["event"] == "done"


async def test_missing_dependency_fails_without_calling_claude(session, project, mock_step_run):
    calls, _ = mock_step_run
    run = runner.create_run(session, project.id, "strategy")
    assert not await runner.execute_run(run.id)
    session.expire_all()
    assert session.get(StepRun, run.id).status == "failed"
    assert "Спочатку виконайте" in session.get(StepRun, run.id).error
    assert calls == []


async def test_start_all_runs_sequentially(session, project, mock_step_run):
    calls, _ = mock_step_run
    runs = runner.start_all(session, project.id)
    assert [r.status for r in runs] == ["pending"] * 5
    await asyncio.gather(*runner._tasks)
    assert [c[0] for c in calls] == ["trends", "audience", "strategy", "content_plan", "creatives"]
    session.expire_all()
    assert [session.get(StepRun, r.id).status for r in runs] == ["done"] * 5


async def test_start_all_cancels_rest_after_failure(session, project, mock_step_run):
    calls, failures = mock_step_run
    failures["audience"] = ClaudeAgentError("Помилка")
    runs = runner.start_all(session, project.id)
    await asyncio.gather(*runner._tasks)
    session.expire_all()
    statuses = [session.get(StepRun, r.id).status for r in runs]
    assert statuses == ["done", "failed", "failed", "failed", "failed"]
    assert "Скасовано" in session.get(StepRun, runs[2].id).error
    assert [c[0] for c in calls] == ["trends", "audience"]


async def test_subscribe_to_finished_run_without_bus_returns_done():
    events = [e async for e in runner.subscribe(999999, finished_in_db=True)]
    assert events == [{"event": "done", "data": "done"}]


async def test_publish_log_human_label_and_escaping():
    runner.publish_log(424242, "search", "<script>alert(1)</script>")
    runner.publish_done(424242)
    html = (await _collect(424242))[0]["data"]
    assert '<li class="log-search">' in html and '<span class="log-label">Шукаю</span>' in html
    assert "<script>" not in html and "&lt;script&gt;" in html


# ---------- Генерація зображень ----------


def _creative(session, project_id, prompt="p", fmt="1:1", **kw):
    run = add_run(session, project_id, "creatives")
    c = Creative(project_id=project_id, step_run_id=run.id, plan_item_ref="D1-1", prompt=prompt, format=fmt, **kw)
    session.add(c)
    session.commit()
    session.refresh(c)
    return c


async def test_images_success_writes_file_and_usage(session, project, settings, mock_openai):
    c = _creative(session, project.id, prompt="story", fmt="9:16")
    assert runner.start_images(session, [c.id]) == [c.id]
    session.expire_all()
    assert session.get(Creative, c.id).image_status == "generating"
    await asyncio.gather(*runner._tasks)

    session.expire_all()
    done = session.get(Creative, c.id)
    assert done.image_status == "done" and done.image_error is None
    assert done.image_path == f"images/{project.id}/{c.id}.png"
    assert (settings.data_dir / done.image_path).read_bytes().startswith(b"\x89PNG")
    assert (done.image_prompt, done.image_format) == ("story", "9:16")
    assert done.image_cost_usd > 0 and done.image_generated_at is not None
    usage = session.exec(select(UsageLog)).all()
    assert [(u.provider, u.step) for u in usage] == [("openai", "images")]
    assert usage[0].cost_usd == done.image_cost_usd
    assert "test-openai-key" not in (usage[0].meta_json or "")


async def test_regeneration_overwrites(session, project, settings, mock_openai):
    c = _creative(session, project.id)
    runner.start_images(session, [c.id])
    await asyncio.gather(*runner._tasks)
    session.expire_all()
    c = session.get(Creative, c.id)
    c.prompt = "new"
    session.add(c)
    session.commit()
    runner.start_images(session, [c.id])
    await asyncio.gather(*runner._tasks)
    session.expire_all()
    assert session.get(Creative, c.id).image_prompt == "new"
    assert len(session.exec(select(Creative)).all()) == 1
    assert len(list((settings.data_dir / "images" / str(project.id)).iterdir())) == 1


async def test_image_failure_keeps_previous_image(session, project, mock_openai):
    import openai
    from tests.test_openai_images import _status_error

    _, failures = mock_openai
    c = _creative(session, project.id, prompt="ok")
    runner.start_images(session, [c.id])
    await asyncio.gather(*runner._tasks)
    session.expire_all()
    c = session.get(Creative, c.id)
    c.prompt = "blocked"
    session.add(c)
    session.commit()
    failures["blocked"] = _status_error(openai.BadRequestError, 400, {"code": "moderation_blocked"})
    runner.start_images(session, [c.id])
    await asyncio.gather(*runner._tasks)

    session.expire_all()
    failed = session.get(Creative, c.id)
    assert failed.image_status == "failed"
    assert "правила безпеки контенту" in failed.image_error
    assert failed.image_path and failed.image_prompt == "ok"


async def test_start_images_skips_generating(session, project, mock_openai):
    calls, _ = mock_openai
    busy = _creative(session, project.id, image_status="generating")
    free = _creative(session, project.id)
    assert runner.start_images(session, [busy.id, free.id]) == [free.id]
    await asyncio.gather(*runner._tasks)
    assert len(calls) == 1
