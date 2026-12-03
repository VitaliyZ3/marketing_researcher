from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlmodel import Session, select

from app.db import get_session
from app.models import Creative
from app.pipeline.base import latest_output, latest_usable_run
from app.routes import get_project_or_404, templates

router = APIRouter()


def creatives_with_context(session: Session, project_id: int) -> tuple[list[dict], object]:
    """Креативи останнього успішного запуску кроку creatives + відповідні позиції контент-плану."""
    run = latest_usable_run(session, project_id, "creatives")
    if run is None:
        return [], None
    rows = session.exec(select(Creative).where(Creative.step_run_id == run.id).order_by(Creative.id)).all()
    plan = {i["ref"]: i for i in (latest_output(session, project_id, "content_plan") or {}).get("items", [])}
    meta = {c["plan_item_ref"]: c for c in (latest_output(session, project_id, "creatives") or {}).get("creatives", [])}
    items = [{"creative": c, "plan_item": plan.get(c.plan_item_ref), "meta": meta.get(c.plan_item_ref, {})} for c in rows]
    return items, run


@router.get("/projects/{project_id}/creatives", response_class=HTMLResponse)
def creatives_page(request: Request, project_id: int, session: Session = Depends(get_session)):
    project = get_project_or_404(session, project_id)
    items, run = creatives_with_context(session, project_id)
    return templates.TemplateResponse(request, "creatives.html", {"project": project, "items": items, "run": run})


@router.post("/creatives/{creative_id}", response_class=HTMLResponse)
def update_creative(
    request: Request,
    creative_id: int,
    prompt: str = Form(...),
    format: str = Form(...),
    session: Session = Depends(get_session),
):
    creative = session.get(Creative, creative_id)
    if creative is None:
        raise HTTPException(status_code=404, detail="Креатив не знайдено")
    if format not in ("1:1", "9:16"):
        raise HTTPException(status_code=422, detail="Формат має бути 1:1 або 9:16")
    creative.prompt = prompt.strip()
    creative.format = format
    creative.status = "edited"
    session.add(creative)
    session.commit()
    return HTMLResponse('<span class="saved text-sm font-medium text-mr-done">Збережено</span>')
