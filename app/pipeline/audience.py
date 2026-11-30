from app.pipeline.base import Step
from app.schemas import AudienceResult


class AudienceStep(Step):
    name = "audience"
    title = "Цільова аудиторія"
    output_schema = AudienceResult
    research = True
    task = (
        "Проаналізуй і класифікуй цільову аудиторію бізнесу з брифу з урахуванням трендів (trends). "
        "За потреби шукай додаткові дані у вебі (форуми, відгуки, соцмережі, дослідження). "
        "Поверни сегменти з пріоритетом, 3–5 персон з JTBD і тренди ЦА з джерелами."
    )
