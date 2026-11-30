"""Pydantic-схеми результатів кроків.

Схеми навмисно без обмежень на зразок minItems/maxLength: їхній JSON Schema передається
у структурований вихід Claude, а кількісні обмеження перевіряємо/обрізаємо валідаторами.
"""

from typing import Literal

from pydantic import BaseModel, Field, field_validator

MAX_CLARIFY_QUESTIONS = 5


# ---------- Крок 0: бриф ----------


class Brief(BaseModel):
    product: str = Field(description="Продукт або послуга")
    niche: str = Field(description="Ніша / категорія ринку")
    geo: str = Field(default="Україна", description="Географія ринку")
    content_language: str = Field(default="українська", description="Мова контенту")
    usp: str = Field(default="", description="Унікальна торгова пропозиція")
    competitors: list[str] = Field(default_factory=list)
    channels: list[str] = Field(default_factory=list, description="Канали, які бізнес вже використовує або планує")
    audience_hypotheses: list[str] = Field(default_factory=list, description="Гіпотези про ЦА")
    goals: list[str] = Field(default_factory=list)
    budget: str | None = Field(default=None, description="Бюджет, якщо вказано")
    brand_colors: list[str] = Field(default_factory=list, description="Кольори бренду: HEX або назви")
    visual_style: str = Field(default="", description="Візуальний стиль бренду")

    @field_validator("geo", "content_language", mode="before")
    @classmethod
    def _defaults_for_empty(cls, v, info):
        if v is None or (isinstance(v, str) and not v.strip()):
            return {"geo": "Україна", "content_language": "українська"}[info.field_name]
        return v


class BriefDraft(BaseModel):
    brief: Brief
    questions: list[str] = Field(
        default_factory=list,
        description="До 5 уточнювальних питань щодо відсутніх критичних полів; порожньо, якщо все ясно",
    )

    @field_validator("questions")
    @classmethod
    def _limit_questions(cls, v: list[str]) -> list[str]:
        return [q.strip() for q in v if q and q.strip()][:MAX_CLARIFY_QUESTIONS]


# ---------- Крок 1: тренди ----------

Relevance = Literal["high", "med", "low"]


class Trend(BaseModel):
    name: str
    description: str
    evidence: str = Field(description="Доказ: факт, цифра або цитата з джерела")
    source_url: str
    source_date: str = Field(description="Дата публікації джерела (YYYY-MM або YYYY-MM-DD), або 'невідомо'")
    relevance: Relevance
    status: Literal["hypothesis", "confirmed"]


class TrendsResult(BaseModel):
    trends: list[Trend]
    summary: str = ""


# ---------- Крок 2: ЦА ----------


class Segment(BaseModel):
    name: str
    demographics: str
    geography: str
    psychographics: str
    behavior: str
    priority: Literal["high", "med", "low"]


class JTBD(BaseModel):
    job: str
    trigger: str
    barrier: str


class Persona(BaseModel):
    name: str = Field(description="Ім'я-архетип")
    segment: str = Field(default="", description="Назва сегмента, до якого належить персона")
    description: str
    pains: list[str]
    motivations: list[str]
    objections: list[str]
    jtbd: JTBD
    channels: list[str]
    content_formats: list[str]


class AudienceTrend(BaseModel):
    name: str
    description: str
    source_url: str
    source_date: str = ""


class AudienceResult(BaseModel):
    segments: list[Segment]
    personas: list[Persona]
    audience_trends: list[AudienceTrend]


# ---------- Крок 3: стратегія ----------


class PersonaMessage(BaseModel):
    persona: str
    messages: list[str]


class Channel(BaseModel):
    name: str
    rationale: str


class Rubric(BaseModel):
    name: str
    description: str


class KPI(BaseModel):
    metric: str
    target: str


class StrategyResult(BaseModel):
    positioning: str
    key_messages: list[PersonaMessage]
    channels: list[Channel]
    rubrics: list[Rubric]
    tone_of_voice: str
    kpis: list[KPI]


# ---------- Крок 4: контент-план ----------

ContentFormat = Literal["пост", "сторіс", "рілс", "карусель"]


class PlanItem(BaseModel):
    ref: str = Field(description="Унікальний ідентифікатор позиції, наприклад D1-1")
    day: int = Field(description="День від 1 до 14")
    date: str = Field(default="", description="Дата YYYY-MM-DD, якщо відома")
    channel: str
    rubric: str
    format: ContentFormat
    persona: str
    topic: str
    hook: str
    text: str = Field(description="Короткий текст або тези")
    cta: str
    needs_creative: bool


class ContentPlanResult(BaseModel):
    items: list[PlanItem]


# ---------- Крок 5: промпти креативів ----------


class CreativePrompt(BaseModel):
    plan_item_ref: str
    prompt: str = Field(description="Промпт для генерації зображення англійською")
    format: Literal["1:1", "9:16"]
    on_image_text: str = Field(default="", description="Текст на зображенні мовою контенту, або порожньо")
    rationale: str = ""


class CreativesResult(BaseModel):
    creatives: list[CreativePrompt]
