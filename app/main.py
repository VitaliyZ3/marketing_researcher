import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.config import get_settings
from app.db import init_db
from app.routes import creatives, export, projects, steps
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
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
app.include_router(projects.router)
app.include_router(steps.router)
app.include_router(creatives.router)
app.include_router(export.router)
