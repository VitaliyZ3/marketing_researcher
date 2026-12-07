from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from sqlmodel import Session, select

from app.config import get_settings
from app.db import get_session
from app.models import Creative, User
from app.pipeline.base import latest_output, latest_usable_run
from app.routes import current_user, get_project_or_404, templates
from app.services import runner

router = APIRouter(dependencies=[Depends(current_user)])

NO_OPENAI_KEY = "Щоб генерувати зображення, додайте OPENAI_API_KEY у файл .env і перезапустіть застосунок."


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


def images_to_generate(items: list[dict]) -> list[Creative]:
    """Креативи без зображення, які ще не генеруються, — кандидати для «Згенерувати всі»."""
    return [
        it["creative"] for it in items
        if it["creative"].image_path is None and it["creative"].image_status != "generating"
    ]


def _get_creative_or_404(session: Session, creative_id: int, user: User) -> Creative:
    creative = session.get(Creative, creative_id)
    if creative is None:
        raise HTTPException(status_code=404, detail="Креатив не знайдено")
    get_project_or_404(session, creative.project_id, user)  # чужий креатив — 404
    return creative


def _require_openai_key() -> None:
    if not get_settings().has_openai_key:
        raise HTTPException(status_code=400, detail=NO_OPENAI_KEY)


def _image_panel(request: Request, creative: Creative) -> HTMLResponse:
    return templates.TemplateResponse(request, "partials/creative_image.html", {"c": creative})


@router.get("/projects/{project_id}/creatives", response_class=HTMLResponse)
def creatives_page(
    request: Request, project_id: int, session: Session = Depends(get_session), user: User = Depends(current_user)
):
    project = get_project_or_404(session, project_id, user)
    items, run = creatives_with_context(session, project_id)
    return templates.TemplateResponse(
        request, "creatives.html",
        {"project": project, "items": items, "run": run, "pending": images_to_generate(items)},
    )


@router.post("/creatives/{creative_id}", response_class=HTMLResponse)
def update_creative(
    request: Request,
    creative_id: int,
    prompt: str = Form(...),
    format: str = Form(...),
    session: Session = Depends(get_session),
    user: User = Depends(current_user),
):
    creative = _get_creative_or_404(session, creative_id, user)
    if format not in ("1:1", "9:16"):
        raise HTTPException(status_code=422, detail="Формат має бути 1:1 або 9:16")
    creative.prompt = prompt.strip()
    creative.format = format
    creative.status = "edited"
    session.add(creative)
    session.commit()
    # Блок зображення перезапитує себе й показує, що промпт змінено після генерації.
    return HTMLResponse(
        '<span class="saved text-sm font-medium text-mr-done">Збережено</span>',
        headers={"HX-Trigger": f"creative-saved-{creative_id}"},
    )


@router.post("/creatives/{creative_id}/image", response_class=HTMLResponse)
async def generate_creative_image(
    request: Request, creative_id: int, session: Session = Depends(get_session), user: User = Depends(current_user)
):
    creative = _get_creative_or_404(session, creative_id, user)
    _require_openai_key()
    runner.start_images(session, [creative_id])
    session.refresh(creative)
    return _image_panel(request, creative)


@router.post("/projects/{project_id}/creatives/images", response_class=HTMLResponse)
async def generate_all_images(
    request: Request, project_id: int, session: Session = Depends(get_session), user: User = Depends(current_user)
):
    project = get_project_or_404(session, project_id, user)
    _require_openai_key()
    items, _ = creatives_with_context(session, project_id)
    batch = images_to_generate(items)[: get_settings().max_images_per_run]
    runner.start_images(session, [c.id for c in batch])
    items, _ = creatives_with_context(session, project_id)
    response = templates.TemplateResponse(
        request, "partials/creatives_toolbar.html", {"project": project, "pending": images_to_generate(items)}
    )
    response.headers["HX-Trigger"] = "images-queued"  # блоки зображень перезапитують свій стан
    return response


@router.get("/creatives/{creative_id}/image-panel", response_class=HTMLResponse)
def creative_image_panel(
    request: Request, creative_id: int, session: Session = Depends(get_session), user: User = Depends(current_user)
):
    return _image_panel(request, _get_creative_or_404(session, creative_id, user))


@router.get("/creatives/{creative_id}/image.png")
def creative_image_file(
    creative_id: int, download: bool = False,
    session: Session = Depends(get_session), user: User = Depends(current_user),
):
    creative = _get_creative_or_404(session, creative_id, user)
    path = get_settings().data_dir / creative.image_path if creative.image_path else None
    if path is None or not path.is_file():
        raise HTTPException(status_code=404, detail="Зображення ще не згенеровано")
    filename = f"{creative.plan_item_ref}-{creative.format.replace(':', 'x')}.png"
    return FileResponse(path, media_type="image/png", filename=filename if download else None)
