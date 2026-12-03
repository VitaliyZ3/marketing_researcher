import os

import httpx2
import openai
import pytest

from app.services import openai_images
from app.services.openai_images import _call_openai as REAL_CALL_OPENAI  # до підміни no_network
from app.services.openai_images import IMAGE_SIZES, OpenAIImageError, _friendly_error, _usage_from, generate_image

REQUEST = httpx2.Request("POST", "https://api.openai.com/v1/images/generations")


def _status_error(cls, status: int, body: dict | None = None):
    return cls("помилка", response=httpx2.Response(status, request=REQUEST), body=body)


async def test_sizes_and_model_per_format(settings, mock_openai):
    calls, _ = mock_openai
    await generate_image("square", "1:1", settings)
    await generate_image("story", "9:16", settings)
    assert IMAGE_SIZES == {"1:1": "1024x1024", "9:16": "1008x1792"}
    assert [(c["size"], c["model"]) for c in calls] == [
        ("1024x1024", "gpt-image-2.5-sunburst"), ("1008x1792", "gpt-image-2.5-sunburst"),
    ]


async def test_result_has_png_and_cost(settings, mock_openai):
    result = await generate_image("p", "1:1", settings)
    assert result.png.startswith(b"\x89PNG")
    # 50 текстових токенів × $5/1M + 1000 вихідних × $30/1M
    assert result.usage.cost_usd == pytest.approx(0.03025)
    assert result.usage.meta["size"] == "1024x1024"


def test_usage_without_details_and_missing(settings):
    u = _usage_from({"input_tokens": 100, "output_tokens": 2000}, settings)
    assert u.cost_usd == pytest.approx((100 * 5 + 2000 * 30) / 1_000_000)
    missing = _usage_from(None, settings)
    assert missing.cost_usd == 0 and missing.meta["usage_missing"] is True


async def test_missing_key_fails_without_call(settings, mock_openai):
    calls, _ = mock_openai
    settings.openai_api_key = None
    with pytest.raises(OpenAIImageError, match="OPENAI_API_KEY"):
        await generate_image("p", "1:1", settings)
    assert calls == []


@pytest.mark.parametrize("exc, expected", [
    (_status_error(openai.AuthenticationError, 401), "Ключ OPENAI_API_KEY відсутній або недійсний"),
    (_status_error(openai.RateLimitError, 429), "Перевищено ліміт запитів"),
    (_status_error(openai.BadRequestError, 400, {"code": "moderation_blocked"}), "правила безпеки контенту"),
    (_status_error(openai.BadRequestError, 400, {"code": "invalid_value", "param": "size"}), "не підтримує потрібний розмір"),
    (openai.APITimeoutError(request=REQUEST), "не відповів вчасно"),
    (_status_error(openai.InternalServerError, 500), "Помилка OpenAI"),
])
def test_friendly_error(settings, exc, expected):
    assert expected in _friendly_error(exc, settings)


async def test_openai_error_is_wrapped(settings, mock_openai):
    _, failures = mock_openai
    failures["bad"] = _status_error(openai.RateLimitError, 429)
    with pytest.raises(OpenAIImageError) as e:
        await generate_image("bad", "9:16", settings)
    assert "Перевищено ліміт" in e.value.user_message


async def test_key_is_passed_explicitly_not_via_env(settings, monkeypatch):
    seen: dict = {}

    class FakeImages:
        async def generate(self, **kwargs):
            seen["kwargs"] = kwargs
            raise openai.APITimeoutError(request=REQUEST)

    class FakeClient:
        def __init__(self, **kwargs):
            seen["client"] = kwargs
            self.images = FakeImages()

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(openai_images, "_call_openai", REAL_CALL_OPENAI)
    monkeypatch.setattr(openai, "AsyncOpenAI", FakeClient)
    with pytest.raises(OpenAIImageError):
        await openai_images.generate_image("p", "9:16", settings)
    assert seen["client"]["api_key"] == "test-openai-key"
    assert seen["kwargs"]["size"] == "1008x1792" and seen["kwargs"]["output_format"] == "png"
    assert "OPENAI_API_KEY" not in os.environ
