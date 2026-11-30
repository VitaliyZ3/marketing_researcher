import pytest
from pydantic import BaseModel

from app.config import Settings
from app.services import claude_agent
from app.services.claude_agent import (
    ALLOWED_TOOLS,
    CallUsage,
    ClaudeAgentError,
    _build_options,
    _friendly_error,
    extract_json,
    run_structured,
    scrub_conflicting_env,
)


class Out(BaseModel):
    answer: str


def test_extract_json_variants():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('Ось результат: {"a": {"b": 2}} — готово') == {"a": {"b": 2}}
    with pytest.raises(ValueError):
        extract_json("без json")


def test_options_restrict_tools_and_isolate(settings, tmp_path):
    opts = _build_options(settings, "sys", 5, Out.model_json_schema(), str(tmp_path))
    assert opts.tools == ALLOWED_TOOLS
    assert opts.allowed_tools == ALLOWED_TOOLS
    for forbidden in ("Bash", "Edit", "Write", "Read", "Glob", "Grep"):
        assert forbidden in opts.disallowed_tools
    assert opts.setting_sources == []
    assert opts.strict_mcp_config is True
    assert opts.cwd == str(tmp_path)
    assert opts.model == settings.claude_model
    assert opts.output_format["type"] == "json_schema"
    assert opts.env["CLAUDE_CODE_OAUTH_TOKEN"] == "test-token"


def test_scrub_removes_api_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-be-used")
    assert "ANTHROPIC_API_KEY" in scrub_conflicting_env()
    import os

    assert "ANTHROPIC_API_KEY" not in os.environ


@pytest.mark.parametrize(
    ("subtype", "status", "text", "needle"),
    [
        ("success", 429, "", "ліміту"),
        (None, None, "Rate limit reached", "ліміту"),
        ("success", 401, "", "CLAUDE_CODE_OAUTH_TOKEN"),
        ("success", 529, "", "перевантажений"),
        ("error_max_turns", None, "", "max_turns"),
        ("error_during_execution", None, "щось зламалось", "щось зламалось"),
    ],
)
def test_friendly_errors(subtype, status, text, needle):
    assert needle in _friendly_error(subtype, status, text)


async def test_missing_token_gives_clear_error():
    s = Settings(_env_file=None, claude_code_oauth_token=None)
    with pytest.raises(ClaudeAgentError, match="CLAUDE_CODE_OAUTH_TOKEN"):
        await run_structured("p", "s", Out, 3, settings=s)


async def test_structured_output_is_validated(monkeypatch, settings):
    async def fake(*args, **kwargs):
        return {"answer": "pong"}, CallUsage(10, 5, 0.001)

    monkeypatch.setattr(claude_agent, "_query_once", fake)
    result = await run_structured("p", "s", Out, 3, settings=settings)
    assert result.output.answer == "pong"
    assert len(result.usages) == 1


async def test_text_fallback_then_retry_on_validation_error(monkeypatch, settings):
    prompts: list[str] = []
    responses = iter([("```json\n{\"wrong\": 1}\n```", CallUsage(1, 1, 0.01)), ('{"answer": "ok"}', CallUsage(1, 1, 0.02))])

    async def fake(_settings, prompt, *args, **kwargs):
        prompts.append(prompt)
        return next(responses)

    monkeypatch.setattr(claude_agent, "_query_once", fake)
    result = await run_structured("p", "s", Out, 3, settings=settings)
    assert result.output.answer == "ok"
    assert len(result.usages) == 2
    assert "не пройшла валідацію" in prompts[1]


async def test_gives_up_after_one_retry(monkeypatch, settings):
    calls = 0

    async def fake(*args, **kwargs):
        nonlocal calls
        calls += 1
        return "немає json", CallUsage(1, 1, 0.01)

    monkeypatch.setattr(claude_agent, "_query_once", fake)
    with pytest.raises(ClaudeAgentError) as exc:
        await run_structured("p", "s", Out, 3, settings=settings)
    assert calls == 2
    assert len(exc.value.usages) == 2
