from sqlmodel import select

from app.models import Creative
from app.routes.export import build_markdown
from tests.conftest import add_run, load_fixture


def test_markdown_export_contains_all_sections(session, project):
    for step in ("trends", "audience", "strategy", "content_plan"):
        add_run(session, project.id, step)
    run = add_run(session, project.id, "creatives")
    for c in load_fixture("creatives")["creatives"][:2]:
        session.add(Creative(project_id=project.id, step_run_id=run.id, plan_item_ref=c["plan_item_ref"], prompt=c["prompt"], format=c["format"]))
    session.commit()

    md = build_markdown(session, project)
    for heading in ("## Бриф", "## Тренди домену", "## Цільова аудиторія", "## Маркетингова стратегія",
                    "## Контент-план (14 днів)", "## Промпти креативів"):
        assert heading in md
    assert "https://example.com/coworking-cafe" in md  # джерела трендів
    assert "Андрій-ремоутер" in md
    assert "Твій новий офіс \\| з кавою" in md  # екранування | у таблиці
    assert "D3-1 · 9:16" in md and "Еспресо чи фільтр?" in md


def test_markdown_export_uses_edited_prompt_and_marks_stale(session, project):
    add_run(session, project.id, "content_plan")
    run = add_run(session, project.id, "creatives", status="stale")
    session.add(Creative(project_id=project.id, step_run_id=run.id, plan_item_ref="D1-1", prompt="EDITED PROMPT", format="1:1", status="edited"))
    session.commit()
    md = build_markdown(session, project)
    assert "EDITED PROMPT" in md
    assert "Результат застарів" in md
    assert "_Крок не виконано._" in md  # тренди не запускались


def test_markdown_export_without_brief(session):
    from app.models import Project

    p = Project(name="Порожній", raw_input="x")
    session.add(p)
    session.commit()
    md = build_markdown(session, p)
    assert "Бриф ще не підтверджено" in md
    assert session.exec(select(Creative)).all() == []


def test_markdown_export_lists_image_paths(session, project, settings):
    add_run(session, project.id, "content_plan")
    run = add_run(session, project.id, "creatives")
    session.add(Creative(project_id=project.id, step_run_id=run.id, plan_item_ref="D1-1", prompt="a", format="1:1",
                         image_status="done", image_path=f"images/{project.id}/1.png"))
    session.add(Creative(project_id=project.id, step_run_id=run.id, plan_item_ref="D3-1", prompt="b", format="9:16"))
    session.commit()
    md = build_markdown(session, project)
    assert md.count("Зображення: `") == 1
    assert f"images/{project.id}/1.png`" in md
