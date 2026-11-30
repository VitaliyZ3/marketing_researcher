from app.pipeline.base import Step
from app.schemas import ContentPlanResult


class ContentPlanStep(Step):
    name = "content_plan"
    title = "Контент-план (14 днів)"
    output_schema = ContentPlanResult
    research = False
    task = (
        "Склади контент-план на 14 днів, починаючи з завтрашньої дати, ЛИШЕ для каналів зі стратегії "
        "(strategy.channels; назву каналу пиши дослівно як у стратегії) і ЛИШЕ з рубриками зі strategy.rubrics. "
        "Цільова персона — ім'я персони з audience.personas."
    )
