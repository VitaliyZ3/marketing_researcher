import logging
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from app.config import get_settings
from app.db import init_db
from app.routes import LoginRequired, auth, creatives, export, projects, steps
from app.services.claude_agent import scrub_conflicting_env

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.exports_dir.mkdir(parents=True, exist_ok=True)
    scrub_conflicting_env()
    if not settings.has_token:
        logger.warning("CLAUDE_CODE_OAUTH_TOKEN не задано — кроки з Claude не запускатимуться. Див. .env.example.")
    init_db()
    yield


app = FastAPI(title="MarketingResearcher", lifespan=lifespan)


@app.exception_handler(LoginRequired)
async def login_required_handler(request: Request, exc: LoginRequired) -> Response:
    """Без сесії: сторінки → на вхід; HTMX → 401 + HX-Redirect (перехід усією сторінкою); SSE → 401."""
    if request.headers.get("HX-Request"):
        return Response(status_code=401, headers={"HX-Redirect": "/login"})
    if "text/event-stream" in request.headers.get("accept", "") or request.url.path.endswith("/events"):
        return Response(status_code=401)
    if request.method != "GET":  # після входу браузер зробить GET — для POST-маршрутів це був би 405
        return RedirectResponse("/login", status_code=303)
    target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    return RedirectResponse(f"/login?next={quote(target, safe='')}", status_code=303)


app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
app.include_router(auth.router)
app.include_router(projects.router)
app.include_router(steps.router)
app.include_router(creatives.router)
app.include_router(export.router)
