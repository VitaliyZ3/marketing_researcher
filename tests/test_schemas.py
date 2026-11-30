import pytest
from pydantic import ValidationError

from app.pipeline import STEPS
from app.schemas import Brief, BriefDraft, ContentPlanResult, CreativesResult, TrendsResult
from tests.conftest import load_fixture


@pytest.mark.parametrize("step", list(STEPS))
def test_fixtures_match_schemas(step):
    STEPS[step].output_schema.model_validate(load_fixture(step))


@pytest.mark.parametrize("step", list(STEPS))
def test_json_schema_is_generated(step):
    schema = STEPS[step].output_schema.model_json_schema()
    assert schema["type"] == "object"
    assert schema["properties"]


def test_brief_defaults_geo_and_language():
    brief = Brief(product="Кава", niche="HoReCa", geo="", content_language="  ")
    assert brief.geo == "Україна"
    assert brief.content_language == "українська"
    assert Brief(product="x", niche="y").geo == "Україна"


def test_brief_draft_limits_questions_to_five():
    draft = BriefDraft(brief=Brief(product="x", niche="y"), questions=[f"Питання {i}" for i in range(8)] + ["  "])
    assert len(draft.questions) == 5


def test_trend_rejects_unknown_relevance():
    data = load_fixture("trends")
    data["trends"][0]["relevance"] = "critical"
    with pytest.raises(ValidationError):
        TrendsResult.model_validate(data)


def test_content_plan_rejects_unknown_format():
    data = load_fixture("content_plan")
    data["items"][0]["format"] = "подкаст"
    with pytest.raises(ValidationError):
        ContentPlanResult.model_validate(data)


def test_creative_format_is_restricted():
    data = load_fixture("creatives")
    data["creatives"][0]["format"] = "16:9"
    with pytest.raises(ValidationError):
        CreativesResult.model_validate(data)
