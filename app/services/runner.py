"""Запуск кроків у фоні (asyncio.create_task) та in-memory шина подій прогресу для SSE."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from typing import Any

from sqlmodel import Session

from app.config import get_settings
from app.db import get_engine
from app.models import Creative, Project, StepRun, utcnow
from app.pipeline import STEPS
from app.pipeline.base import PIPELINE_ORDER, StepInputError, mark_downstream_stale
from app.schemas import CreativesResult
from app.services.claude_agent import ClaudeAgentError
from app.services.openai_images import OpenAIImageError, generate_image
from app.services.usage import log_claude_usage, log_openai_usage

logger = logging.getLogger(__name__)

LOG_LABELS = {
    "system": "Готуюсь", "text": "Думаю", "search": "Шукаю", "fetch": "Читаю сторінку",
    "tool": "Працюю з даними", "warning": "Увага", "error": "Помилка", "info": "Етап",
}


@dataclass
class RunBus:
    """Події одного запуску: історія для пізніх підписників + черги активних підписників."""

    history: list[dict[str, str]] = field(default_factory=list)
    subscribers: set[asyncio.Queue] = field(default_factory=set)
    finished: bool = False

    def publish(self, event: str, data: str) -> None:
        item = {"event": event, "data": data}
        self.history.append(item)
        for q in self.subscribers:
            q.put_nowait(item)


_buses: dict[int, RunBus] = {}
_tasks: set[asyncio.Task] = set()  # сильні посилання, щоб задачі не зібрав GC


def _bus(run_id: int) -> RunBus:
    return _buses.setdefault(run_id, RunBus())


def publish_log(run_id: int, kind: str, text: str) -> None:
    time = datetime.now().strftime("%H:%M:%S")
    label = LOG_LABELS.get(kind, "Подія")
    html = f'<li class="log-{kind}"><time>{time}</time> <span class="log-label">{label}</span> {escape(text)}</li>'
    _bus(run_id).publish("log", html)


BUS_TTL_SECONDS = 600


def publish_done(run_id: int) -> None:
    bus = _bus(run_id)
    bus.publish("done", "done")
    bus.finished = True
    # Історію тримаємо недовго — після цього SSE віддає `done` за статусом у БД.
    asyncio.get_running_loop().call_later(BUS_TTL_SECONDS, _buses.pop, run_id, None)


async def subscribe(run_id: int, finished_in_db: bool) -> AsyncIterator[dict[str, str]]:
    """Події запуску: спершу історія, потім нові до `done`."""
    bus = _buses.get(run_id)
    if bus is None:
        if finished_in_db:
            yield {"event": "done", "data": "done"}
            return
        bus = _bus(run_id)
    queue: asyncio.Queue = asyncio.Queue()
    for item in bus.history:
        queue.put_nowait(item)
    if not bus.finished:
        bus.subscribers.add(queue)
    try:
        while True:
            item = await queue.get()
            yield item
            if item["event"] == "done":
                return
    finally:
        bus.subscribers.discard(queue)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def create_run(session: Session, project_id: int, step: str) -> StepRun:
    run = StepRun(project_id=project_id, step=step, status="pending")
    session.add(run)
    session.commit()
    session.refresh(run)
    _bus(run.id)
    return run


def _spawn(coro) -> asyncio.Task:
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return task


def start_step(session: Session, project_id: int, step: str, extra_input: dict[str, Any] | None = None) -> StepRun:
    run = create_run(session, project_id, step)
    _spawn(execute_run(run.id, extra_input))
    return run


def start_all(session: Session, project_id: int) -> list[StepRun]:
    """Кроки 1–5 послідовно; усі запуски створюються одразу зі статусом pending."""
    runs = [create_run(session, project_id, step) for step in PIPELINE_ORDER]
    _spawn(_execute_chain([r.id for r in runs]))
    return runs


async def _execute_chain(run_ids: list[int]) -> None:
    for i, run_id in enumerate(run_ids):
        ok = await execute_run(run_id)
        if not ok:
            for rest in run_ids[i + 1 :]:
                _fail(rest, "Скасовано: попередній крок завершився з помилкою.")
            return


def _fail(run_id: int, message: str) -> None:
    with Session(get_engine()) as session:
        run = session.get(StepRun, run_id)
        run.status = "failed"
        run.error = message
        run.finished_at = _now()
        session.add(run)
        session.commit()
    publish_log(run_id, "error", message)
    publish_done(run_id)


async def execute_run(run_id: int, extra_input: dict[str, Any] | None = None) -> bool:
    """Виконує запуск кроку. Повертає True при успіху. Ніколи не кидає винятків."""
    try:
        return await _execute(run_id, extra_input)
    except Exception:  # остання лінія оборони: крок не повинен «зависнути» в running
        logger.exception("Неочікувана помилка запуску %s", run_id)
        _fail(run_id, "Внутрішня помилка застосунку. Подробиці — у логах сервера.")
        return False


async def _execute(run_id: int, extra_input: dict[str, Any] | None) -> bool:
    with Session(get_engine()) as session:
        run = session.get(StepRun, run_id)
        project = session.get(Project, run.project_id)
        step = STEPS[run.step]
        try:
            input_data = step.build_input(project, session)
        except StepInputError as e:
            session.close()
            _fail(run_id, str(e))
            return False
        if extra_input:
            input_data.update(extra_input)
        run.status = "running"
        run.started_at = _now()
        run.input_json = json.dumps(input_data, ensure_ascii=False)
        session.add(run)
        session.commit()
        project_id, step_name = project.id, run.step

    publish_log(run_id, "info", f"Запуск кроку «{step.title}»…")

    async def on_event(kind: str, text: str) -> None:
        publish_log(run_id, kind, text)

    try:
        result = await step.run(input_data, on_event)
    except ClaudeAgentError as e:
        with Session(get_engine()) as session:
            log_claude_usage(session, project_id, step_name, e.usages)
            session.commit()
        _fail(run_id, e.user_message)
        return False

    output = step.postprocess(result.output, input_data)
    with Session(get_engine()) as session:
        run = session.get(StepRun, run_id)
        run.status = "done"
        run.output_json = output.model_dump_json()
        run.finished_at = _now()
        session.add(run)
        log_claude_usage(session, project_id, step_name, result.usages)
        if step_name != "brief":  # бриф стає «чинним» лише після підтвердження користувачем
            stale = mark_downstream_stale(session, project_id, step_name)
            if stale:
                publish_log(run_id, "info", "Позначено як застарілі: " + ", ".join(STEPS[s].title for s in stale))
        if isinstance(output, CreativesResult):
            for c in output.creatives:
                session.add(Creative(
                    project_id=project_id, step_run_id=run_id,
                    plan_item_ref=c.plan_item_ref, prompt=c.prompt, format=c.format,
                ))
        session.commit()

    cost = sum(u.cost_usd for u in result.usages)
    publish_log(run_id, "info", f"Готово. Вартість виклику: ${cost:.4f}")
    publish_done(run_id)
    return True


# ---------- Генерація зображень креативів (OpenAI) ----------


def start_images(session: Session, creative_ids: list[int]) -> list[int]:
    """Ставить креативи в чергу генерації. Ті, що вже генеруються, пропускає."""
    queued = []
    for cid in creative_ids:
        creative = session.get(Creative, cid)
        if creative is None or creative.image_status == "generating":
            continue
        creative.image_status = "generating"
        creative.image_error = None
        session.add(creative)
        queued.append(cid)
    session.commit()
    if queued:
        _spawn(_execute_images(queued))
    return queued


async def _execute_images(creative_ids: list[int]) -> None:
    """Генерує зображення послідовно. Ніколи не кидає винятків."""
    for cid in creative_ids:
        try:
            await _execute_image(cid)
        except Exception:  # остання лінія оборони: креатив не повинен «зависнути» в generating
            logger.exception("Неочікувана помилка генерації зображення %s", cid)
            _fail_image(cid, "Внутрішня помилка застосунку. Подробиці — у логах сервера.")


def _fail_image(creative_id: int, message: str) -> None:
    with Session(get_engine()) as session:
        creative = session.get(Creative, creative_id)
        creative.image_status = "failed"
        creative.image_error = message
        session.add(creative)
        session.commit()


async def _execute_image(creative_id: int) -> None:
    settings = get_settings()
    with Session(get_engine()) as session:
        creative = session.get(Creative, creative_id)
        prompt, fmt, project_id = creative.prompt, creative.format, creative.project_id

    try:
        result = await generate_image(prompt, fmt, settings)
    except OpenAIImageError as e:
        if e.usage is not None:
            with Session(get_engine()) as session:
                log_openai_usage(session, project_id, e.usage)
                session.commit()
        _fail_image(creative_id, e.user_message)
        return

    rel_path = Path("images") / str(project_id) / f"{creative_id}.png"
    target = settings.data_dir / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(result.png)

    with Session(get_engine()) as session:
        creative = session.get(Creative, creative_id)
        creative.image_status = "done"
        creative.image_path = rel_path.as_posix()
        creative.image_error = None
        creative.image_prompt = prompt
        creative.image_format = fmt
        creative.image_cost_usd = result.usage.cost_usd
        creative.image_generated_at = utcnow()
        session.add(creative)
        log_openai_usage(session, project_id, result.usage)
        session.commit()
