import json

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlmodel import Session, col, select
from sse_starlette.sse import EventSourceResponse

from app.db import get_session
from app.models import Project, StepRun, User
from app.pipeline import STEPS
from app.pipeline.base import DEPENDENCIES, PIPELINE_ORDER, USABLE_STATUSES
from app.routes import current_user, get_project_or_404, templates
from app.services import runner
from app.services.usage import project_usage

router = APIRouter(dependencies=[Depends(current_user)])

ACTIVE = ("pending", "running")


def card_context(session: Session, project: Project, step: str, run_id: int | None = None) -> dict:
    history = session.exec(
        select(StepRun)
        .where(StepRun.project_id == project.id, StepRun.step == step)
        .order_by(col(StepRun.id).desc())
    ).all()
    latest = history[0] if history else None
    run = next((r for r in history if r.id == run_id), latest) if run_id else latest
    # Поки актуальний запуск працює або впав — показуємо останній придатний результат.
    fallback = None
    if run is latest and latest and latest.status not in USABLE_STATUSES:
        fallback = next((r for r in history if r.status in USABLE_STATUSES and r.output_json), None)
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
        "fallback_run": fallback,
        "fallback_output": json.loads(fallback.output_json) if fallback else None,
    }


def next_action(cards: list[dict]) -> dict:
    """Одна рекомендація для блоку «Що далі» за станом карток кроків.

    Пріоритет: щось виконується → нічого не запускали → є застарілі (оновити все, бо незапущені
    кроки після них взяли б застарілий вхід) → перший незапущений або невдалий крок, чиї залежності
    готові → усе готово. Якщо жоден крок не можна запустити окремо — «Запустити все».
    Повертає {"kind": busy|run_all|refresh_stale|run_step|all_done, "step": назва | None, "label": текст}.
    """
    by_step = {c["step"]: c for c in cards}
    status = {c["step"]: (c["latest"].status if c["latest"] else None) for c in cards}

    busy = next((c for c in cards if status[c["step"]] == "running"), None) or next(
        (c for c in cards if c["busy"]), None
    )
    if busy:
        return {"kind": "busy", "step": busy["step"], "label": f"Працюю над кроком «{busy['title']}»…"}
    if all(v is None for v in status.values()):
        return {"kind": "run_all", "step": None, "label": "Запустити все"}
    if any(v == "stale" for v in status.values()):
        return {"kind": "refresh_stale", "step": None, "label": "Оновити застарілі кроки"}
    for step, st in status.items():
        if st in (None, "failed"):
            deps = [d for d in DEPENDENCIES[step] if d != "brief"]
            if all(status.get(d) in USABLE_STATUSES for d in deps):
                return {"kind": "run_step", "step": step, "label": f"Запустити: {by_step[step]['title']}"}
    if all(v == "done" for v in status.values()):
        return {"kind": "all_done", "step": None, "label": "Усе готово — перегляньте креативи або завантажте звіт"}
    return {"kind": "run_all", "step": None, "label": "Запустити все"}


def steps_context(session: Session, project: Project) -> dict:
    cards = [card_context(session, project, s) for s in PIPELINE_ORDER]
    return {"cards": cards, "any_busy": any(c["busy"] for c in cards), "next_action": next_action(cards)}


def _check_step(step: str) -> None:
    if step not in PIPELINE_ORDER:
        raise HTTPException(status_code=404, detail="Невідомий крок")


@router.post("/projects/{project_id}/steps/{step}/run", response_class=HTMLResponse)
async def run_step(
    request: Request, project_id: int, step: str,
    session: Session = Depends(get_session), user: User = Depends(current_user),
):
    _check_step(step)
    project = get_project_or_404(session, project_id, user)
    latest = card_context(session, project, step)["latest"]
    if not (latest and latest.status in ACTIVE):
        runner.start_step(session, project.id, step)
    return templates.TemplateResponse(request, "partials/step_card.html", card_context(session, project, step))


@router.post("/projects/{project_id}/run-all", response_class=HTMLResponse)
async def run_all(
    request: Request, project_id: int, session: Session = Depends(get_session), user: User = Depends(current_user)
):
    project = get_project_or_404(session, project_id, user)
    if not steps_context(session, project)["any_busy"]:
        runner.start_all(session, project.id)
    return templates.TemplateResponse(request, "partials/steps.html", steps_context(session, project))


@router.get("/projects/{project_id}/steps/{step}/card", response_class=HTMLResponse)
def step_card(
    request: Request, project_id: int, step: str, run_id: int | None = None,
    session: Session = Depends(get_session), user: User = Depends(current_user),
):
    _check_step(step)
    project = get_project_or_404(session, project_id, user)
    response = templates.TemplateResponse(
        request, "partials/step_card.html", card_context(session, project, step, run_id)
    )
    response.headers["HX-Trigger"] = "stepsChanged"
    return response


@router.get("/projects/{project_id}/usage", response_class=HTMLResponse)
def usage_block(
    request: Request, project_id: int, session: Session = Depends(get_session), user: User = Depends(current_user)
):
    project = get_project_or_404(session, project_id, user)
    return templates.TemplateResponse(
        request, "partials/usage.html", {"project": project, "usage": project_usage(session, project.id)}
    )


@router.get("/runs/{run_id}/events")
async def run_events(run_id: int, session: Session = Depends(get_session), user: User = Depends(current_user)):
    run = session.get(StepRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Запуск не знайдено")
    get_project_or_404(session, run.project_id, user)
    finished = run.status not in ACTIVE
    session.close()
    return EventSourceResponse(runner.subscribe(run_id, finished_in_db=finished))
