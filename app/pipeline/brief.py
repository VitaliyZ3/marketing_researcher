from typing import Any

from pydantic import BaseModel
from sqlmodel import Session

from app.models import Project
from app.pipeline.base import Step
from app.schemas import BriefDraft


class BriefStep(Step):
    """Крок 0: витягнути структурований бриф з вільного тексту й сформулювати уточнювальні питання.

    Перший прохід — лише raw_input. Другий (після відповідей користувача) — raw_input + answers;
    у ньому питань бути не може (один раунд уточнень).
    """

    name = "brief"
    title = "Бриф"
    output_schema = BriefDraft
    research = False

    def build_input(self, project: Project, session: Session) -> dict[str, Any]:
        return {"raw_input": project.raw_input}

    @property
    def task(self) -> str:  # type: ignore[override]
        return (
            "Витягни зі вхідного опису бізнесу (raw_input) структурований бриф. "
            "Якщо у вхідних даних є answers — це відповіді користувача на уточнювальні питання: "
            "врахуй їх у брифі й поверни questions порожнім списком. "
            "Інакше сформулюй до 5 уточнювальних питань лише щодо відсутніх КРИТИЧНИХ полів."
        )

    def postprocess(self, output: BaseModel, input_data: dict[str, Any]) -> BaseModel:
        assert isinstance(output, BriefDraft)
        if input_data.get("answers") is not None:
            output.questions = []
        return output
