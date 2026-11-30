from app.pipeline.base import Step
from app.schemas import StrategyResult


class StrategyStep(Step):
    name = "strategy"
    title = "Маркетингова стратегія"
    output_schema = StrategyResult
    research = False
    task = (
        "На основі брифу, трендів (trends) і аналізу ЦА (audience) сформуй маркетингову стратегію: "
        "позиціонування, ключові меседжі для кожної персони, канали з обґрунтуванням, 3–6 контент-рубрик, "
        "тон голосу і 3–6 KPI з цільовими орієнтирами."
    )
