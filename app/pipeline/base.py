import json
from datetime import date
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel
from sqlmodel import Session, col, select

from app.config import Settings, get_settings
from app.models import Project, StepRun
from app.services import claude_agent
from app.services.claude_agent import AgentResult, ProgressCallback

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"

# Пряма залежність: крок → кроки, результати яких він бере на вхід (§5.4).
DEPENDENCIES: dict[str, tuple[str, ...]] = {
    "brief": (),
    "trends": ("brief",),
    "audience": ("brief", "trends"),
    "strategy": ("brief", "trends", "audience"),
    "content_plan": ("strategy", "audience"),
    "creatives": ("content_plan", "strategy", "audience"),
}
PIPELINE_ORDER = ("trends", "audience", "strategy", "content_plan", "creatives")
USABLE_STATUSES = ("done", "stale")


class StepInputError(Exception):
    """Вхідних даних для кроку недостатньо (немає брифу або результатів попередніх кроків)."""


def downstream_steps(step: str) -> list[str]:
    """Усі кроки, що транзитивно залежать від step, у порядку пайплайну."""
    affected: set[str] = set()
    frontier = {step}
    while frontier:
        nxt = {s for s, deps in DEPENDENCIES.items() if frontier & set(deps)} - affected
        affected |= nxt
        frontier = nxt
    return [s for s in PIPELINE_ORDER if s in affected]


def latest_run(session: Session, project_id: int, step: str) -> StepRun | None:
    return session.exec(
        select(StepRun)
        .where(StepRun.project_id == project_id, StepRun.step == step)
        .order_by(col(StepRun.id).desc())
    ).first()


def latest_usable_run(session: Session, project_id: int, step: str) -> StepRun | None:
    """Останній успішний запуск (у т.ч. позначений як застарілий)."""
    return session.exec(
        select(StepRun)
        .where(
            StepRun.project_id == project_id,
            StepRun.step == step,
            col(StepRun.status).in_(USABLE_STATUSES),
        )
        .order_by(col(StepRun.id).desc())
    ).first()


def latest_output(session: Session, project_id: int, step: str) -> dict | None:
    run = latest_usable_run(session, project_id, step)
    return json.loads(run.output_json) if run and run.output_json else None


def mark_downstream_stale(session: Session, project_id: int, step: str) -> list[str]:
    """Позначає успішні результати залежних кроків як застарілі. Повертає список зачеплених кроків."""
    steps = downstream_steps(step)
    touched: list[str] = []
    for s in steps:
        runs = session.exec(
            select(StepRun).where(
                StepRun.project_id == project_id, StepRun.step == s, StepRun.status == "done"
            )
        ).all()
        for run in runs:
            run.status = "stale"
            session.add(run)
        if runs:
            touched.append(s)
    return touched


class Step:
    name: ClassVar[str]
    title: ClassVar[str]
    output_schema: ClassVar[type[BaseModel]]
    research: ClassVar[bool] = False
    task: ClassVar[str] = ""

    @property
    def depends_on(self) -> tuple[str, ...]:
        return DEPENDENCIES[self.name]

    @property
    def system_prompt(self) -> str:
        return (PROMPTS_DIR / f"{self.name}.md").read_text(encoding="utf-8")

    def max_turns(self, settings: Settings) -> int:
        return settings.claude_max_turns_research if self.research else settings.claude_max_turns_simple

    def build_input(self, project: Project, session: Session) -> dict[str, Any]:
        """Бриф + останні успішні результати кроків, від яких залежить цей крок."""
        if not project.brief_json:
            raise StepInputError("Спочатку підтвердіть бриф проєкту.")
        data: dict[str, Any] = {"brief": json.loads(project.brief_json)}
        for dep in self.depends_on:
            if dep == "brief":
                continue
            out = latest_output(session, project.id, dep)
            if out is None:
                raise StepInputError(f"Спочатку виконайте крок «{STEP_TITLES[dep]}».")
            data[dep] = out
        return data

    def build_prompt(self, input_data: dict[str, Any]) -> str:
        return (
            f"Сьогодні: {date.today().isoformat()}.\n\n"
            f"ЗАВДАННЯ:\n{self.task}\n\n"
            "ВХІДНІ ДАНІ (JSON):\n```json\n"
            + json.dumps(input_data, ensure_ascii=False, indent=2)
            + "\n```"
        )

    async def run(self, input_data: dict[str, Any], on_event: ProgressCallback | None = None) -> AgentResult:
        settings = get_settings()
        return await claude_agent.run_structured(
            prompt=self.build_prompt(input_data),
            system_prompt=self.system_prompt,
            schema_model=self.output_schema,
            max_turns=self.max_turns(settings),
            on_event=on_event,
            settings=settings,
        )

    def postprocess(self, output: BaseModel, input_data: dict[str, Any]) -> BaseModel:
        return output


STEP_TITLES = {
    "brief": "Бриф",
    "trends": "Тренди домену",
    "audience": "Цільова аудиторія",
    "strategy": "Маркетингова стратегія",
    "content_plan": "Контент-план (14 днів)",
    "creatives": "Промпти креативів",
}
