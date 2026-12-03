import json

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from app.main import app
from app.models import Project, StepRun
from tests.conftest import add_run


@pytest.fixture
def client(monkeypatch):
    started: list[tuple] = []

    def fake_start_step(session, project_id, step, extra_input=None):
        run = StepRun(project_id=project_id, step=step, status="running",
                      input_json=json.dumps({"raw_input": "x", **(extra_input or {})}))
        session.add(run)
        session.commit()
        session.refresh(run)
        started.append((project_id, step, extra_input))
        return run

    monkeypatch.setattr("app.services.runner.start_step", fake_start_step)
    with TestClient(app) as c:
        c.started = started
        yield c


def test_index_and_new_project_pages(client):
    assert client.get("/").status_code == 200
    assert "Опис бізнесу" in client.get("/projects/new").text


def test_create_project_starts_brief(client, session):
    r = client.post("/projects", data={"name": "Тест", "raw_input": "Кав'ярня"}, follow_redirects=False)
    assert r.status_code == 303
    pid = session.exec(select(Project)).one().id
    assert r.headers["location"] == f"/projects/{pid}/brief"
    assert client.started == [(pid, "brief", None)]
    page = client.get(f"/projects/{pid}/brief")
    assert f"/runs/" in page.text and "sse-connect" in page.text


def test_brief_questions_then_confirm(client, session):
    p = Project(name="Тест", raw_input="x")
    session.add(p)
    session.commit()
    add_run(session, p.id, "brief")  # фікстура з 2 питаннями
    page = client.get(f"/projects/{p.id}/brief")
    assert "Який середній чек?" in page.text
    assert "Підтвердити бриф" in client.get(f"/projects/{p.id}/brief?skip=true").text

    r = client.post(f"/projects/{p.id}/brief/answers",
                    data={"question": ["Який середній чек?", "Чи є доставка?"], "answer": ["150 грн", ""]},
                    follow_redirects=False)
    assert r.status_code == 303
    assert client.started[-1][2] == {"answers": [{"question": "Який середній чек?", "answer": "150 грн"}]}

    assert "sse-connect" in client.get(f"/projects/{p.id}/brief").text  # уточнення виконується

    form = {"product": "Кава", "niche": "HoReCa", "geo": "", "content_language": "українська", "budget": "",
            "usp": "", "competitors": "A\nB\n", "channels": "Instagram", "audience_hypotheses": "",
            "goals": "", "brand_colors": "#000000", "visual_style": "мінімалізм"}
    r = client.post(f"/projects/{p.id}/brief", data=form, follow_redirects=False)
    assert r.status_code == 303
    session.expire_all()
    brief = json.loads(session.get(Project, p.id).brief_json)
    assert brief["competitors"] == ["A", "B"]
    assert brief["geo"] == "Україна"
    assert brief["budget"] is None


def test_editing_brief_marks_steps_stale(client, session, project):
    add_run(session, project.id, "trends")
    brief = json.loads(project.brief_json)
    form = {k: ("\n".join(v) if isinstance(v, list) else (v or "")) for k, v in brief.items()}
    form["usp"] = "Нове УТП"
    client.post(f"/projects/{project.id}/brief", data=form)
    session.expire_all()
    assert session.exec(select(StepRun).where(StepRun.step == "trends")).one().status == "stale"


def test_project_page_renders_all_results(client, session, project):
    for step in ("trends", "audience", "strategy", "content_plan", "creatives"):
        add_run(session, project.id, step)
    page = client.get(f"/projects/{project.id}")
    assert page.status_code == 200
    for text in ("Альтернативне молоко", "Андрій-ремоутер", "Позиціонування", "Як ми обсмажуємо зерно", "Підготовлено промптів:"):
        assert text in page.text


def test_run_step_returns_card(client, session, project):
    r = client.post(f"/projects/{project.id}/steps/trends/run")
    assert r.status_code == 200
    assert 'id="card-trends"' in r.text
    assert client.started[-1][:2] == (project.id, "trends")


def test_unknown_step_is_404(client, project):
    assert client.post(f"/projects/{project.id}/steps/nope/run").status_code == 404


def test_creatives_page_and_edit(client, session, project):
    from app.models import Creative

    add_run(session, project.id, "content_plan")
    run = add_run(session, project.id, "creatives")
    c = Creative(project_id=project.id, step_run_id=run.id, plan_item_ref="D1-1", prompt="old", format="1:1")
    session.add(c)
    session.commit()
    page = client.get(f"/projects/{project.id}/creatives")
    assert "Як ми обсмажуємо зерно" in page.text and "old" in page.text
    r = client.post(f"/creatives/{c.id}", data={"prompt": "new prompt", "format": "9:16"})
    assert r.status_code == 200
    session.expire_all()
    edited = session.get(Creative, c.id)
    assert (edited.prompt, edited.format, edited.status) == ("new prompt", "9:16", "edited")


def test_export_download(client, project, settings):
    r = client.get(f"/projects/{project.id}/export.md")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/markdown")
    assert "# Кав'ярня «Зерно»" in r.text
    assert list((settings.data_dir / "exports").glob("*.md"))


def test_events_for_finished_run(client, session, project):
    run = add_run(session, project.id, "trends")
    r = client.get(f"/runs/{run.id}/events")
    assert "event: done" in r.text


def test_index_shows_progress_or_empty_state(client, session, project):
    add_run(session, project.id, "trends")
    add_run(session, project.id, "audience", status="stale")
    page = client.get("/").text
    assert "1 з 5 кроків готово" in page and "Є застарілі результати" in page
    session.delete(session.get(Project, project.id))
    session.commit()
    assert "Створити перший проєкт" in client.get("/").text


def test_project_page_has_overview_and_tech_details(client, session, project):
    add_run(session, project.id, "trends")
    page = client.get(f"/projects/{project.id}").text
    assert 'id="overview"' in page and "stepper" in page and "next-action" in page
    assert "Що далі" in page and "Запустити: Цільова аудиторія" in page
    assert "Технічні деталі" in page and 'id="usage"' in page
    assert "cdn.tailwindcss.com" in page and "pico" not in page.lower()


def test_all_pages_render_for_empty_and_full_project(client, session, project):
    empty = Project(name="Порожній", raw_input="x", brief_json=project.brief_json)
    session.add(empty)
    session.commit()
    for step in ("trends", "audience", "strategy", "content_plan", "creatives"):
        add_run(session, project.id, step)
    for pid in (empty.id, project.id):
        for url in ("/", "/projects/new", f"/projects/{pid}/brief", f"/projects/{pid}", f"/projects/{pid}/creatives"):
            assert client.get(url).status_code == 200, url


def test_failed_step_shows_last_usable_result(client, session, project):
    add_run(session, project.id, "trends")
    failed = add_run(session, project.id, "trends", status="failed")
    failed.error = "Claude перевантажений."
    session.add(failed)
    session.commit()
    card = client.get(f"/projects/{project.id}/steps/trends/card").text
    assert "Claude перевантажений." in card and "Останній вдалий результат" in card
    assert "Альтернативне молоко" in card and "Спробувати ще раз" in card
