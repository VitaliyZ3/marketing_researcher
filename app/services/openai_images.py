"""Генерація зображень креативів через OpenAI Images API.

- Єдина точка виклику OpenAI в застосунку. Ключ — лише OPENAI_API_KEY з налаштувань,
  передається клієнту явно й не потрапляє в os.environ чи логи.
- Обидва формати генеруються нативно: моделі сімейств gpt-image-2/2.5 приймають
  довільний WIDTHxHEIGHT (сторони кратні 16), тож 9:16 = 1008x1792 без постобробки.
- OpenAI повертає токени, а не суму: вартість рахується за цінами з налаштувань.
"""

from __future__ import annotations

import base64
import logging
from dataclasses import dataclass, field
from typing import Any

from app.config import Settings

logger = logging.getLogger(__name__)

IMAGE_SIZES = {"1:1": "1024x1024", "9:16": "1008x1792"}
MODERATION_CODES = ("moderation_blocked", "content_policy_violation")


@dataclass
class ImageUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class ImageResult:
    png: bytes
    usage: ImageUsage


class OpenAIImageError(Exception):
    """Помилка з повідомленням, придатним для показу користувачу."""

    def __init__(self, user_message: str, usage: ImageUsage | None = None):
        super().__init__(user_message)
        self.user_message = user_message
        self.usage = usage


def _usage_from(raw: Any, settings: Settings) -> ImageUsage:
    """`usage` відповіді OpenAI → токени й оцінка вартості."""
    meta = {"model": settings.openai_image_model}
    if raw is None:
        return ImageUsage(meta={**meta, "usage_missing": True})

    def get(obj: Any, key: str) -> Any:
        return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)

    input_tokens = get(raw, "input_tokens") or 0
    output_tokens = get(raw, "output_tokens") or 0
    details = get(raw, "input_tokens_details")
    text_tokens = (get(details, "text_tokens") if details is not None else None)
    if text_tokens is None:
        text_tokens = input_tokens
    cost = (
        text_tokens * settings.openai_price_text_input_per_m
        + output_tokens * settings.openai_price_image_output_per_m
    ) / 1_000_000
    return ImageUsage(input_tokens=input_tokens, output_tokens=output_tokens, cost_usd=cost, meta=meta)


def _friendly_error(exc: Exception, settings: Settings) -> str:
    import openai

    if isinstance(exc, openai.APITimeoutError):
        return "OpenAI не відповів вчасно. Спробуйте ще раз."
    status = getattr(exc, "status_code", None)
    code = getattr(exc, "code", None)
    param = getattr(exc, "param", None)
    if status in (401, 403):
        return "Ключ OPENAI_API_KEY відсутній або недійсний. Перевірте його в .env."
    if status == 429:
        return "Перевищено ліміт запитів або вичерпано баланс OpenAI. Спробуйте пізніше або перевірте білінг."
    if code in MODERATION_CODES:
        return "OpenAI відхилив промпт через правила безпеки контенту. Змініть промпт і спробуйте ще раз."
    if status in (400, 404) and param in ("size", "model"):
        return (
            f"Модель {settings.openai_image_model} не підтримує потрібний розмір зображення. "
            "Вкажіть у .env модель з довільними розмірами, наприклад gpt-image-2.5-sunburst."
        )
    detail = (getattr(exc, "message", None) or str(exc) or type(exc).__name__).strip()
    return f"Помилка OpenAI: {detail[:300]}. Спробуйте ще раз."


async def _call_openai(prompt: str, size: str, settings: Settings) -> tuple[bytes, Any]:
    """Один виклик Images API. Повертає (PNG, usage). Точка підміни в тестах."""
    import openai

    client = openai.AsyncOpenAI(
        api_key=settings.openai_api_key.get_secret_value(),
        timeout=settings.openai_timeout_seconds,
        max_retries=0,
    )
    response = await client.images.generate(
        model=settings.openai_image_model,
        prompt=prompt,
        size=size,
        quality=settings.openai_image_quality,
        output_format="png",
        n=1,
    )
    return base64.b64decode(response.data[0].b64_json), response.usage


async def generate_image(prompt: str, format: str, settings: Settings) -> ImageResult:
    """Генерує PNG для креативу. Будь-яка помилка → OpenAIImageError."""
    if not settings.has_openai_key:
        raise OpenAIImageError("Ключ OPENAI_API_KEY не задано. Додайте його у файл .env і перезапустіть застосунок.")
    size = IMAGE_SIZES.get(format)
    if size is None:
        raise OpenAIImageError(f"Невідомий формат зображення: {format}")
    try:
        png, raw_usage = await _call_openai(prompt, size, settings)
    except OpenAIImageError:
        raise
    except Exception as e:
        logger.warning("Помилка OpenAI Images: %s", type(e).__name__)
        raise OpenAIImageError(_friendly_error(e, settings)) from e
    if not png:
        raise OpenAIImageError("OpenAI не повернув зображення. Спробуйте ще раз.", _usage_from(raw_usage, settings))
    usage = _usage_from(raw_usage, settings)
    usage.meta["size"] = size
    return ImageResult(png=png, usage=usage)
