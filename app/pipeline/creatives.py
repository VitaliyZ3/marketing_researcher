from typing import Any

from pydantic import BaseModel

from app.pipeline.base import Step
from app.schemas import CreativesResult


class CreativesStep(Step):
    name = "creatives"
    title = "Промпти креативів"
    output_schema = CreativesResult
    research = False
    task = (
        "Для кожної позиції контент-плану з needs_creative=true склади промпт для генерації фото-креативу "
        "з урахуванням персони, рубрики, тону, кольорів бренду (brief.brand_colors) і візуального стилю "
        "(brief.visual_style). Рекомендуй формат: 1:1 для постів і каруселей, 9:16 для сторіс і рілс."
    )

    def postprocess(self, output: BaseModel, input_data: dict[str, Any]) -> BaseModel:
        """Залишає лише промпти для позицій плану, яким потрібен креатив."""
        assert isinstance(output, CreativesResult)
        wanted = {i["ref"] for i in input_data["content_plan"]["items"] if i.get("needs_creative")}
        if wanted:
            output.creatives = [c for c in output.creatives if c.plan_item_ref in wanted]
        return output
