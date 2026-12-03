import pytest

from app.models import Project
from app.pipeline import STEPS
from app.pipeline.base import StepInputError, downstream_steps, latest_run, mark_downstream_stale
from tests.conftest import add_run, load_fixture


def test_downstream_is_transitive():
    assert downstream_steps("brief") == ["trends", "audience", "strategy", "content_plan", "creatives"]
    assert downstream_steps("trends") == ["audience", "strategy", "content_plan", "creatives"]
    assert downstream_steps("strategy") == ["content_plan", "creatives"]
    assert downstream_steps("content_plan") == ["creatives"]
    assert downstream_steps("creatives") == []


def test_build_input_requires_confirmed_brief(session):
    p = Project(name="x", raw_input="y")
    session.add(p)
    session.commit()
    with pytest.raises(StepInputError, match="бриф"):
        STEPS["trends"].build_input(p, session)


def test_build_input_requires_previous_steps(session, project):
    with pytest.raises(StepInputError, match="Тренди домену"):
        STEPS["audience"].build_input(project, session)


def test_build_input_uses_latest_usable_results(session, project):
    add_run(session, project.id, "trends", status="done", output={"trends": [], "summary": "старий"})
    add_run(session, project.id, "trends", status="stale", output={"trends": [], "summary": "новіший, застарілий"})
    add_run(session, project.id, "trends", status="failed", output={})
    data = STEPS["audience"].build_input(project, session)
    assert data["brief"]["product"] == load_fixture("brief")["brief"]["product"]
    assert data["trends"]["summary"] == "новіший, застарілий"


def test_content_plan_input_has_strategy_and_audience_not_trends(session, project):
    for step in ("trends", "audience", "strategy"):
        add_run(session, project.id, step)
    data = STEPS["content_plan"].build_input(project, session)
    assert set(data) == {"brief", "strategy", "audience"}


def test_brief_step_input_is_raw_text(session, project):
    assert STEPS["brief"].build_input(project, session) == {"raw_input": project.raw_input}


def test_mark_downstream_stale(session, project):
    for step in ("trends", "audience", "strategy", "content_plan", "creatives"):
        add_run(session, project.id, step)
    touched = mark_downstream_stale(session, project.id, "strategy")
    session.commit()
    assert touched == ["content_plan", "creatives"]
    statuses = {s: latest_run(session, project.id, s).status for s in STEPS if s != "brief"}
    assert statuses == {"trends": "done", "audience": "done", "strategy": "done", "content_plan": "stale", "creatives": "stale"}


def test_mark_stale_skips_failed_runs(session, project):
    add_run(session, project.id, "audience", status="failed", output={})
    assert mark_downstream_stale(session, project.id, "trends") == []
    assert latest_run(session, project.id, "audience").status == "failed"


def test_brief_postprocess_drops_questions_after_answers():
    step = STEPS["brief"]
    draft = step.output_schema.model_validate(load_fixture("brief"))
    out = step.postprocess(draft, {"raw_input": "x", "answers": [{"question": "q", "answer": "a"}]})
    assert out.questions == []


def test_creatives_postprocess_keeps_only_items_needing_creative():
    step = STEPS["creatives"]
    out = step.postprocess(
        step.output_schema.model_validate(load_fixture("creatives")),
        {"content_plan": load_fixture("content_plan")},
    )
    assert [c.plan_item_ref for c in out.creatives] == ["D1-1", "D3-1"]


def test_interrupted_image_generation_fails_on_init(session, project):
    from app.db import _fail_interrupted_images
    from app.models import Creative

    run = add_run(session, project.id, "creatives")
    c = Creative(project_id=project.id, step_run_id=run.id, plan_item_ref="D1-1", prompt="p", image_status="generating")
    session.add(c)
    session.commit()
    _fail_interrupted_images()
    session.expire_all()
    failed = session.get(Creative, c.id)
    assert (failed.image_status, failed.image_error) == ("failed", "Генерацію перервано перезапуском застосунку.")
