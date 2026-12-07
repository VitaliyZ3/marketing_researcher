import json

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError
from sqlmodel import Session, col, select

from app.db import get_session
from app.models import Project, User, utcnow
from app.pipeline.base import PIPELINE_ORDER, latest_run, mark_downstream_stale
from app.routes import current_user, get_project_or_404, templates
from app.routes.steps import steps_context
from app.schemas import Brief, BriefDraft
from app.services import runner
from app.services.usage import project_usage

router = APIRouter(dependencies=[Depends(current_user)])

LIST_FIELDS = ("competitors", "channels", "audience_hypotheses", "goals", "brand_colors")


def user_projects(session: Session, user: User) -> list[dict]:
    """Проєкти користувача (свіжі першими) з прогресом — для головної й профілю."""
    projects = session.exec(
        select(Project).where(Project.user_id == user.id).order_by(col(Project.updated_at).desc())
    ).all()
    items = []
    for p in projects:
        statuses = [(r.status if (r := latest_run(session, p.id, s)) else None) for s in PIPELINE_ORDER]
        items.append({
            "project": p,
            "brief": json.loads(p.brief_json) if p.brief_json else None,
            "done": statuses.count("done"),
            "total": len(PIPELINE_ORDER),
            "has_stale": "stale" in statuses,
        })
    return items


@router.get("/", response_class=HTMLResponse)
def index(request: Request, session: Session = Depends(get_session), user: User = Depends(current_user)):
    return templates.TemplateResponse(request, "index.html", {"items": user_projects(session, user)})


@router.get("/projects/new", response_class=HTMLResponse)
def new_project(request: Request):
    return templates.TemplateResponse(request, "new_project.html", {})


@router.post("/projects")
async def create_project(
    name: str = Form(...),
    raw_input: str = Form(...),
    session: Session = Depends(get_session),
    user: User = Depends(current_user),
):
    project = Project(user_id=user.id, name=name.strip() or "Без назви", raw_input=raw_input.strip())
    session.add(project)
    session.commit()
    session.refresh(project)
    runner.start_step(session, project.id, "brief")
    return RedirectResponse(f"/projects/{project.id}/brief", status_code=303)


def brief_context(session: Session, project: Project, skip: bool = False) -> dict:
    """Стан екрана брифу: running → questions → confirm (або edit для вже підтвердженого)."""
    run = latest_run(session, project.id, "brief")
    ctx: dict = {"project": project, "run": run, "list_fields": LIST_FIELDS}
    if project.brief_json and (run is None or run.status in ("done", "stale", "failed")) and not skip:
        ctx.update(state="edit", brief=json.loads(project.brief_json))
        return ctx
    if run is None or run.status == "failed":
        ctx["state"] = "failed"
        return ctx
    if run.status in ("pending", "running"):
        ctx["state"] = "running"
        return ctx
    draft = BriefDraft.model_validate_json(run.output_json)
    answered = "answers" in json.loads(run.input_json or "{}")
    if draft.questions and not answered and not skip:
        ctx.update(state="questions", questions=draft.questions)
    else:
        ctx.update(state="confirm", brief=draft.brief.model_dump())
    return ctx


@router.get("/projects/{project_id}/brief", response_class=HTMLResponse)
def brief_page(
    request: Request, project_id: int, skip: bool = False,
    session: Session = Depends(get_session), user: User = Depends(current_user),
):
    project = get_project_or_404(session, project_id, user)
    return templates.TemplateResponse(request, "brief.html", brief_context(session, project, skip))


@router.get("/projects/{project_id}/brief/panel", response_class=HTMLResponse)
def brief_panel(
    request: Request, project_id: int, session: Session = Depends(get_session), user: User = Depends(current_user)
):
    project = get_project_or_404(session, project_id, user)
    return templates.TemplateResponse(request, "partials/brief_panel.html", brief_context(session, project))


@router.post("/projects/{project_id}/brief/answers")
async def brief_answers(
    request: Request, project_id: int, session: Session = Depends(get_session), user: User = Depends(current_user)
):
    project = get_project_or_404(session, project_id, user)
    form = await request.form()
    questions = form.getlist("question")
    answers = form.getlist("answer")
    qa = [{"question": q, "answer": a.strip()} for q, a in zip(questions, answers) if a.strip()]
    if not qa:
        return RedirectResponse(f"/projects/{project_id}/brief?skip=true", status_code=303)
    runner.start_step(session, project.id, "brief", extra_input={"answers": qa})
    return RedirectResponse(f"/projects/{project_id}/brief", status_code=303)


@router.post("/projects/{project_id}/brief/regenerate")
async def brief_regenerate(
    project_id: int, raw_input: str = Form(...),
    session: Session = Depends(get_session), user: User = Depends(current_user),
):
    """Повторне витягнення брифу з (відредагованого) опису. Підтверджений бриф лишається до нового підтвердження."""
    project = get_project_or_404(session, project_id, user)
    project.raw_input = raw_input.strip()
    project.updated_at = utcnow()
    project.brief_json = None
    session.add(project)
    session.commit()
    runner.start_step(session, project.id, "brief")
    return RedirectResponse(f"/projects/{project_id}/brief", status_code=303)


@router.post("/projects/{project_id}/brief")
async def save_brief(
    request: Request, project_id: int, session: Session = Depends(get_session), user: User = Depends(current_user)
):
    """Підтвердження або редагування брифу. Залежні кроки стають застарілими."""
    project = get_project_or_404(session, project_id, user)
    form = await request.form()
    data: dict = {}
    for key, value in form.items():
        if key in LIST_FIELDS:
            data[key] = [line.strip() for line in str(value).splitlines() if line.strip()]
        else:
            data[key] = str(value).strip()
    data["budget"] = data.get("budget") or None
    try:
        brief = Brief.model_validate(data)
    except ValidationError as e:
        ctx = brief_context(session, project, skip=True)
        ctx.update(state="confirm", brief=data, error=str(e))
        return templates.TemplateResponse(request, "brief.html", ctx, status_code=422)
    project.brief_json = brief.model_dump_json()
    project.content_language = brief.content_language
    project.updated_at = utcnow()
    session.add(project)
    mark_downstream_stale(session, project.id, "brief")
    session.commit()
    return RedirectResponse(f"/projects/{project_id}", status_code=303)


@router.get("/projects/{project_id}", response_class=HTMLResponse)
def project_page(
    request: Request, project_id: int, session: Session = Depends(get_session), user: User = Depends(current_user)
):
    project = get_project_or_404(session, project_id, user)
    if not project.brief_json:
        return RedirectResponse(f"/projects/{project_id}/brief", status_code=303)
    ctx = {
        "project": project,
        "brief": json.loads(project.brief_json),
        "usage": project_usage(session, project.id),
        **steps_context(session, project),
    }
    return templates.TemplateResponse(request, "project.html", ctx)
