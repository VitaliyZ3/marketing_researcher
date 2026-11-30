from app.pipeline.base import Step
from app.schemas import TrendsResult


class TrendsStep(Step):
    name = "trends"
    title = "Тренди домену"
    output_schema = TrendsResult
    research = True
    task = (
        "Досліди актуальні тренди ніші з брифу на заданому ринку (гео) за останні 6–12 місяців. "
        "Використовуй WebSearch і WebFetch. Поверни 5–10 трендів; кожен — з реальним URL джерела, "
        "датою джерела, доказом і релевантністю для цього бізнесу."
    )
