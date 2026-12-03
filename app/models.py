from datetime import datetime, timezone

from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


STEP_NAMES = ("brief", "trends", "audience", "strategy", "content_plan", "creatives")
RUN_STATUSES = ("pending", "running", "done", "failed", "stale")
IMAGE_STATUSES = ("none", "generating", "done", "failed")


class Project(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str
    raw_input: str
    brief_json: str | None = None  # підтверджений бриф; None — ще не підтверджено
    content_language: str = "українська"
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class StepRun(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    step: str = Field(index=True)
    status: str = "pending"
    input_json: str | None = None
    output_json: str | None = None
    error: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class Creative(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    step_run_id: int = Field(foreign_key="steprun.id", index=True)
    plan_item_ref: str
    prompt: str
    format: str = "1:1"
    status: str = "draft"  # draft | edited — лише редагування промпту
    image_status: str = "none"  # див. IMAGE_STATUSES
    image_path: str | None = None  # відносно data_dir
    image_error: str | None = None
    image_prompt: str | None = None  # промпт і формат, з яких зроблено зображення
    image_format: str | None = None
    image_cost_usd: float | None = None
    image_generated_at: datetime | None = None


class UsageLog(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    provider: str = "claude"
    step: str
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    meta_json: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
