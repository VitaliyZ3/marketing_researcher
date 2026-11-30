"""Обгортка над claude-agent-sdk.

- Агент бачить лише WebSearch і WebFetch, працює в порожній тимчасовій директорії
  й не завантажує налаштування/MCP/хуки користувача.
- Автентифікація — лише CLAUDE_CODE_OAUTH_TOKEN; ANTHROPIC_API_KEY прибирається з env.
- Структурований вихід через output_format (JSON Schema); якщо його немає або він невалідний —
  розбір JSON з тексту й один повтор з текстом помилки.

Пробний виклик: python -m app.services.claude_agent "ping"
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal, TypeVar

from pydantic import BaseModel, ValidationError

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

ALLOWED_TOOLS = ["WebSearch", "WebFetch"]
DISALLOWED_TOOLS = [
    "Bash", "BashOutput", "KillShell", "Edit", "MultiEdit", "Write", "Read", "Glob", "Grep",
    "NotebookEdit", "Task", "Agent", "TodoWrite", "Skill", "SlashCommand", "ExitPlanMode",
    "EnterPlanMode", "ListMcpResourcesTool", "ReadMcpResourceTool", "Monitor", "CronCreate",
]
# Змінні, що мають пріоритет над OAuth-токеном або перенаправляють запити.
CONFLICTING_ENV_VARS = ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"]

# kind: system | text | search | fetch | tool | warning | error
ProgressCallback = Callable[[str, str], Awaitable[None]]


@dataclass
class CallUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class AgentResult:
    output: BaseModel
    usages: list[CallUsage]


class ClaudeAgentError(Exception):
    """Помилка з повідомленням, придатним для показу користувачу."""

    def __init__(self, user_message: str, usages: list[CallUsage] | None = None):
        super().__init__(user_message)
        self.user_message = user_message
        self.usages = usages or []


def scrub_conflicting_env() -> list[str]:
    """Видаляє з env процесу змінні, які перекрили б OAuth-токен у підпроцесі CLI."""
    removed = [name for name in CONFLICTING_ENV_VARS if os.environ.pop(name, None) is not None]
    for name in removed:
        logger.warning("%s видалено з оточення: застосунок використовує лише CLAUDE_CODE_OAUTH_TOKEN.", name)
    return removed


def _build_options(settings: Settings, system_prompt: str, max_turns: int, schema: dict | None, cwd: str):
    from claude_agent_sdk import ClaudeAgentOptions

    return ClaudeAgentOptions(
        tools=list(ALLOWED_TOOLS),
        allowed_tools=list(ALLOWED_TOOLS),
        disallowed_tools=list(DISALLOWED_TOOLS),
        permission_mode="dontAsk",
        setting_sources=[],
        mcp_servers={},
        strict_mcp_config=True,
        cwd=cwd,
        system_prompt=system_prompt,
        max_turns=max_turns,
        model=settings.claude_model,
        cli_path=settings.claude_cli_path or None,
        output_format={"type": "json_schema", "schema": schema} if schema else None,
        env={"CLAUDE_CODE_OAUTH_TOKEN": settings.claude_code_oauth_token.get_secret_value()},
    )


def _usage_from(result: Any) -> CallUsage:
    """CallUsage з ResultMessage або з raw-словника результату (для ResultError)."""
    get = (lambda k: result.get(k)) if isinstance(result, dict) else (lambda k: getattr(result, k, None))
    usage = get("usage") or {}
    input_tokens = sum(
        int(usage.get(k) or 0)
        for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
    )
    return CallUsage(
        input_tokens=input_tokens,
        output_tokens=int(usage.get("output_tokens") or 0),
        cost_usd=float(get("total_cost_usd") or 0.0),
        meta={
            "num_turns": get("num_turns"),
            "duration_ms": get("duration_ms"),
            "subtype": get("subtype"),
            "is_error": get("is_error"),
            "usage": usage,
        },
    )


def _friendly_error(subtype: str | None, status: int | None, text: str) -> str:
    low = (text or "").lower()
    if status == 429 or "rate limit" in low or "rate_limit" in low or "usage limit" in low:
        return "Досягнуто ліміту запитів підписки Claude. Зачекайте й спробуйте пізніше."
    if status in (401, 403) or "invalid api key" in low or "authentication" in low or "oauth" in low or "/login" in low:
        return "Токен CLAUDE_CODE_OAUTH_TOKEN відсутній, недійсний або прострочений. Згенеруйте новий через `claude setup-token` і оновіть .env."
    if status in (500, 502, 503, 529) or "overloaded" in low:
        return "Сервіс Claude тимчасово перевантажений або недоступний. Спробуйте пізніше."
    if subtype == "error_max_turns":
        return "Агент вичерпав ліміт ходів (max_turns), не завершивши відповідь. Збільште CLAUDE_MAX_TURNS_* у .env або перезапустіть крок."
    detail = (text or subtype or "невідома помилка").strip()
    return f"Помилка виконання Claude: {detail[:400]}"


def _format_reset(ts: int | None) -> str:
    if not ts:
        return ""
    return " Ліміт скинеться о " + datetime.fromtimestamp(ts, tz=timezone.utc).astimezone().strftime("%H:%M %d.%m") + "."


def extract_json(text: str) -> Any:
    """Витягує JSON з тексту відповіді: блок ```json``` або перший {...} / [...]."""
    if not text:
        raise ValueError("Порожня відповідь")
    fenced = re.findall(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    for candidate in reversed(fenced):
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    start = min((i for i in (text.find("{"), text.find("[")) if i != -1), default=-1)
    if start == -1:
        raise ValueError("У відповіді немає JSON")
    end = max(text.rfind("}"), text.rfind("]"))
    return json.loads(text[start : end + 1])


async def _emit(on_event: ProgressCallback | None, kind: str, text: str) -> None:
    if on_event is not None:
        await on_event(kind, text)


async def _query_once(
    settings: Settings,
    prompt: str,
    system_prompt: str,
    max_turns: int,
    schema: dict | None,
    on_event: ProgressCallback | None,
) -> tuple[Any, CallUsage]:
    """Один виклик агента. Повертає (structured_output або текст результату, usage)."""
    from claude_agent_sdk import (
        AssistantMessage,
        CLINotFoundError,
        ClaudeSDKError,
        RateLimitEvent,
        ResultError,
        ResultMessage,
        SystemMessage,
        TextBlock,
        ToolUseBlock,
        query,
    )

    cwd = tempfile.mkdtemp(prefix="mr-agent-")
    usage: CallUsage | None = None
    result_msg: ResultMessage | None = None
    try:
        options = _build_options(settings, system_prompt, max_turns, schema, cwd)
        async with asyncio.timeout(settings.claude_timeout_seconds):
            async for message in query(prompt=prompt, options=options):
                if isinstance(message, SystemMessage) and message.subtype == "init":
                    tools = message.data.get("tools", [])
                    unexpected = [t for t in tools if t not in ALLOWED_TOOLS and t != "StructuredOutput"]
                    await _emit(on_event, "system", f"Агент запущено (модель {message.data.get('model')}), інструменти: {', '.join(tools)}")
                    if unexpected:
                        await _emit(on_event, "warning", f"Неочікувані інструменти в сесії: {', '.join(unexpected)}")
                elif isinstance(message, AssistantMessage):
                    if message.error:
                        await _emit(on_event, "warning", f"Помилка API: {message.error}")
                    for block in message.content:
                        if isinstance(block, TextBlock) and block.text.strip():
                            await _emit(on_event, "text", block.text.strip()[:600])
                        elif isinstance(block, ToolUseBlock):
                            if block.name == "WebSearch":
                                await _emit(on_event, "search", str(block.input.get("query", "")))
                            elif block.name == "WebFetch":
                                await _emit(on_event, "fetch", str(block.input.get("url", "")))
                            elif block.name == "StructuredOutput":
                                await _emit(on_event, "tool", "Формування структурованої відповіді…")
                            else:
                                await _emit(on_event, "tool", block.name)
                elif isinstance(message, RateLimitEvent):
                    info = message.rate_limit_info
                    if info.status == "rejected":
                        raise ClaudeAgentError(
                            "Досягнуто ліміту запитів підписки Claude." + _format_reset(info.resets_at)
                        )
                    if info.status == "allowed_warning":
                        await _emit(on_event, "warning", "Наближаєтесь до ліміту підписки Claude." + _format_reset(info.resets_at))
                elif isinstance(message, ResultMessage):
                    result_msg = message
                    usage = _usage_from(message)
                    if message.permission_denials:
                        denied = ", ".join(str(d.get("tool_name", d)) if isinstance(d, dict) else str(d) for d in message.permission_denials)
                        await _emit(on_event, "warning", f"Агенту відмовлено в доступі до інструментів: {denied}")
    except ClaudeAgentError as e:
        if usage:
            e.usages.append(usage)
        raise
    except TimeoutError:
        raise ClaudeAgentError(
            f"Перевищено таймаут виклику Claude ({settings.claude_timeout_seconds} с).",
            [usage] if usage else [],
        ) from None
    except ResultError as e:
        err_usage = usage or _usage_from(e.data)
        text = " ".join([e.result or "", *e.errors])
        raise ClaudeAgentError(_friendly_error(e.subtype, e.api_error_status, text), [err_usage]) from None
    except CLINotFoundError:
        raise ClaudeAgentError("Claude Code CLI не знайдено. Встановіть його або задайте CLAUDE_CLI_PATH у .env.") from None
    except ClaudeSDKError as e:
        raise ClaudeAgentError(_friendly_error(None, None, str(e)), [usage] if usage else []) from None
    finally:
        shutil.rmtree(cwd, ignore_errors=True)

    if result_msg is None or usage is None:
        raise ClaudeAgentError("Claude не повернув результат виконання.")
    if result_msg.is_error:
        text = " ".join([result_msg.result or "", *(result_msg.errors or [])])
        raise ClaudeAgentError(_friendly_error(result_msg.subtype, result_msg.api_error_status, text), [usage])

    if result_msg.structured_output is not None:
        return result_msg.structured_output, usage
    return result_msg.result or "", usage


def _schema_instruction(schema: dict) -> str:
    return (
        "\n\n---\nФІНАЛЬНА ВІДПОВІДЬ: один JSON-об'єкт, що відповідає цій JSON Schema "
        "(без пояснень поза JSON):\n```json\n" + json.dumps(schema, ensure_ascii=False) + "\n```"
    )


async def run_structured(
    prompt: str,
    system_prompt: str,
    schema_model: type[T],
    max_turns: int,
    on_event: ProgressCallback | None = None,
    settings: Settings | None = None,
) -> AgentResult:
    """Запускає агента й повертає валідований екземпляр schema_model.

    При невалідній відповіді робить один повтор із текстом помилки валідації.
    """
    settings = settings or get_settings()
    if not settings.has_token:
        raise ClaudeAgentError(
            "CLAUDE_CODE_OAUTH_TOKEN не задано. Виконайте `claude setup-token` і додайте токен у файл .env."
        )
    scrub_conflicting_env()

    schema = schema_model.model_json_schema()
    full_prompt = prompt + _schema_instruction(schema)
    usages: list[CallUsage] = []
    last_error = ""

    for attempt in range(2):
        if attempt == 1:
            await _emit(on_event, "warning", "Відповідь не пройшла валідацію — повторний запит.")
            full_prompt = (
                prompt
                + "\n\nПопередня відповідь не пройшла валідацію схеми. Помилка:\n"
                + last_error[:2000]
                + "\nВиправ і поверни коректний JSON."
                + _schema_instruction(schema)
            )
        try:
            raw, usage = await _query_once(settings, full_prompt, system_prompt, max_turns, schema, on_event)
        except ClaudeAgentError as e:
            e.usages = usages + e.usages
            raise
        usages.append(usage)
        try:
            data = raw if not isinstance(raw, str) else extract_json(raw)
            return AgentResult(output=schema_model.model_validate(data), usages=usages)
        except (ValidationError, ValueError, json.JSONDecodeError) as e:
            last_error = str(e)
            logger.info("Валідація відповіді не пройшла (спроба %s): %s", attempt + 1, last_error[:300])

    raise ClaudeAgentError(f"Claude повернув відповідь, що не відповідає схемі: {last_error[:400]}", usages)


# ---------- CLI: пробний виклик ----------


class _PingTool(BaseModel):
    name: str
    kind: Literal["search", "fetch", "other"]


class _PingResult(BaseModel):
    """Вкладена модель, Literal і опційне поле — ті ж конструкції JSON Schema, що й у схемах кроків."""

    answer: str
    tools_available: list[_PingTool]
    note: str | None = None


async def _ping(text: str) -> int:
    async def printer(kind: str, msg: str) -> None:
        print(f"[{kind}] {msg}")

    try:
        result = await run_structured(
            prompt=f"Відповідай коротко на повідомлення: «{text}». Перелічи інструменти, які тобі доступні в цій сесії.",
            system_prompt="Ти — тестовий агент. Не використовуй інструменти, просто відповідай.",
            schema_model=_PingResult,
            max_turns=3,
            on_event=printer,
        )
    except ClaudeAgentError as e:
        print(f"ПОМИЛКА: {e.user_message}")
        return 1
    print("Результат:", result.output.model_dump_json(indent=2))
    for u in result.usages:
        print(f"Токени: in={u.input_tokens} out={u.output_tokens}, вартість ${u.cost_usd:.4f}")
    return 0


if __name__ == "__main__":
    import sys

    logging.basicConfig(level=logging.INFO)
    raise SystemExit(asyncio.run(_ping(" ".join(sys.argv[1:]) or "ping")))
