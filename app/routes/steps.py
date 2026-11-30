import json

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlmodel import Session, col, select
from sse_starlette.sse import EventSourceResponse

from app.db import get_session
from app.models import Project, StepRun
from app.pipeline import STEPS
from app.pipeline.base import DEPENDENCIES, PIPELINE_ORDER
from app.routes import get_project_or_404, templates
from app.services import runner
from app.services.usage import project_usage

router = APIRouter()

ACTIVE = ("pending", "running")


def card_context(session: Session, project: Project, step: str, run_id: int | None = None) -> dict:
    history = session.exec(
        select(StepRun)
        .where(StepRun.project_id == project.id, StepRun.step == step)
        .order_by(col(StepRun.id).desc())
    ).all()
    latest = history[0] if history else None
    run = next((r for r in history if r.id == run_id), latest) if run_id else latest
    return {
        "project": project,
        "step": step,
        "title": STEPS[step].title,
        "deps": [STEPS[d].title for d in DEPENDENCIES[step] if d != "brief"],
        "run": run,
        "latest": latest,
        "is_latest": run is latest,
        "output": json.loads(run.output_json) if run and run.output_json else None,
        "history": history,
        "busy": bool(latest and latest.status in ACTIVE),
    }


def steps_context(session: Session, project: Project) -> dict:
    cards = [card_context(session, project, s) for s in PIPELINE_ORDER]
    return {"cards": cards, "any_busy": any(c["busy"] for c in cards)}


def _check_step(step: str) -> None:
    if step not in PIPELINE_ORDER:
        raise HTTPException(status_code=404, detail="Невідомий крок")


@router.post("/projects/{project_id}/steps/{step}/run", response_class=HTMLResponse)
async def run_step(request: Request, project_id: int, step: str, session: Session = Depends(get_session)):
    _check_step(step)
    project = get_project_or_404(session, project_id)
    latest = card_context(session, project, step)["latest"]
    if not (latest and latest.status in ACTIVE):
        runner.start_step(session, project.id, step)
    return templates.TemplateResponse(request, "partials/step_card.html", card_context(session, project, step))


@router.post("/projects/{project_id}/run-all", response_class=HTMLResponse)
async def run_all(request: Request, project_id: int, session: Session = Depends(get_session)):
    project = get_project_or_404(session, project_id)
    if not steps_context(session, project)["any_busy"]:
        runner.start_all(session, project.id)
    return templates.TemplateResponse(request, "partials/steps.html", steps_context(session, project))


@router.get("/projects/{project_id}/steps/{step}/card", response_class=HTMLResponse)
def step_card(
    request: Request, project_id: int, step: str, run_id: int | None = None, session: Session = Depends(get_session)
):
    _check_step(step)
    project = get_project_or_404(session, project_id)
    response = templates.TemplateResponse(
        request, "partials/step_card.html", card_context(session, project, step, run_id)
    )
    response.headers["HX-Trigger"] = "stepsChanged"
    return response


@router.get("/projects/{project_id}/usage", response_class=HTMLResponse)
def usage_block(request: Request, project_id: int, session: Session = Depends(get_session)):
    project = get_project_or_404(session, project_id)
    return templates.TemplateResponse(
        request, "partials/usage.html", {"project": project, "usage": project_usage(session, project.id)}
    )


@router.get("/runs/{run_id}/events")
async def run_events(run_id: int, session: Session = Depends(get_session)):
    run = session.get(StepRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Запуск не знайдено")
    finished = run.status not in ACTIVE
    session.close()
    return EventSourceResponse(runner.subscribe(run_id, finished_in_db=finished))
