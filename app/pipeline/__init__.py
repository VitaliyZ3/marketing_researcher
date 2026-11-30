from app.pipeline.audience import AudienceStep
from app.pipeline.base import STEP_TITLES, Step
from app.pipeline.brief import BriefStep
from app.pipeline.content_plan import ContentPlanStep
from app.pipeline.creatives import CreativesStep
from app.pipeline.strategy import StrategyStep
from app.pipeline.trends import TrendsStep

STEPS: dict[str, Step] = {
    s.name: s
    for s in (BriefStep(), TrendsStep(), AudienceStep(), StrategyStep(), ContentPlanStep(), CreativesStep())
}

__all__ = ["STEPS", "STEP_TITLES", "Step"]
