import json

from sqlmodel import Session, select

from app.models import UsageLog
from app.services.claude_agent import CallUsage
from app.services.openai_images import ImageUsage

# Підписи рядків блоку витрат для не-Claude викликів; кроки Claude підписуються своєю назвою.
USAGE_LABELS = {("openai", "images"): "Зображення (OpenAI)"}


def log_claude_usage(session: Session, project_id: int, step: str, usages: list[CallUsage]) -> None:
    for u in usages:
        session.add(
            UsageLog(
                project_id=project_id,
                provider="claude",
                step=step,
                input_tokens=u.input_tokens,
                output_tokens=u.output_tokens,
                cost_usd=u.cost_usd,
                meta_json=json.dumps(u.meta, ensure_ascii=False, default=str),
            )
        )


def log_openai_usage(session: Session, project_id: int, usage: ImageUsage) -> None:
    session.add(
        UsageLog(
            project_id=project_id,
            provider="openai",
            step="images",
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cost_usd=usage.cost_usd,
            meta_json=json.dumps(usage.meta, ensure_ascii=False, default=str),
        )
    )


def project_usage(session: Session, project_id: int) -> dict:
    """Сумарна статистика витрат проєкту: загалом і по кроках (окремо по провайдерах)."""
    logs = session.exec(select(UsageLog).where(UsageLog.project_id == project_id)).all()
    by_step: dict[str, dict] = {}
    for log in logs:
        key = USAGE_LABELS.get((log.provider, log.step), log.step)
        row = by_step.setdefault(key, {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0})
        row["calls"] += 1
        row["input_tokens"] += log.input_tokens
        row["output_tokens"] += log.output_tokens
        row["cost_usd"] += log.cost_usd
    total = {
        "calls": sum(r["calls"] for r in by_step.values()),
        "input_tokens": sum(r["input_tokens"] for r in by_step.values()),
        "output_tokens": sum(r["output_tokens"] for r in by_step.values()),
        "cost_usd": sum(r["cost_usd"] for r in by_step.values()),
    }
    return {"total": total, "by_step": by_step}
