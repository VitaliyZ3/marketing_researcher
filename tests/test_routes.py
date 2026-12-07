import json

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from app.main import app
from app.models import Project, StepRun
from tests.conftest import add_run, login


@pytest.fixture
def client(monkeypatch, session, user):
    """Клієнт, залогований як `user` (власник фікстури `project`)."""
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
        login(c, session, user)
        yield c


def test_index_and_new_project_pages(client):
    assert client.get("/").status_code == 200
    assert "Опис бізнесу" in client.get("/projects/new").text


def test_create_project_starts_brief(client, session, user):
    r = client.post("/projects", data={"name": "Тест", "raw_input": "Кав'ярня"}, follow_redirects=False)
    assert r.status_code == 303
    created = session.exec(select(Project)).one()
    pid = created.id
    assert created.user_id == user.id
    assert r.headers["location"] == f"/projects/{pid}/brief"
    assert client.started == [(pid, "brief", None)]
    page = client.get(f"/projects/{pid}/brief")
    assert f"/runs/" in page.text and "sse-connect" in page.text


def test_brief_questions_then_confirm(client, session, user):
    p = Project(user_id=user.id, name="Тест", raw_input="x")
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
    empty = Project(user_id=project.user_id, name="Порожній", raw_input="x", brief_json=project.brief_json)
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


# ---------- Генерація зображень креативів ----------


@pytest.fixture
def creatives(session, project):
    from app.models import Creative

    add_run(session, project.id, "content_plan")
    run = add_run(session, project.id, "creatives")
    rows = [Creative(project_id=project.id, step_run_id=run.id, plan_item_ref=ref, prompt=f"prompt {ref}", format="1:1")
            for ref in ("D1-1", "D3-1", "D5-1")]
    session.add_all(rows)
    session.commit()
    for r in rows:
        session.refresh(r)
    return rows


@pytest.fixture
def started_images(monkeypatch):
    """Підміняє runner.start_images: лише ставить generating, без фонової задачі."""
    from app.models import Creative

    queued: list[list[int]] = []

    def fake_start_images(session, ids):
        ids = [i for i in ids if session.get(Creative, i).image_status != "generating"]
        for i in ids:
            session.get(Creative, i).image_status = "generating"
        session.commit()
        queued.append(ids)
        return ids

    monkeypatch.setattr("app.services.runner.start_images", fake_start_images)
    return queued


def test_no_openai_key_disables_generation(client, settings, project, creatives, started_images):
    settings.openai_api_key = None
    page = client.get(f"/projects/{project.id}/creatives").text
    assert "Генерація зображень вимкнена" in page and "OPENAI_API_KEY" in page
    assert "test-openai-key" not in page
    assert f'hx-post="/creatives/{creatives[0].id}/image"' not in page
    r = client.post(f"/creatives/{creatives[0].id}/image")
    assert r.status_code == 400 and "OPENAI_API_KEY" in r.json()["detail"]
    assert client.post(f"/projects/{project.id}/creatives/images").status_code == 400
    assert started_images == []


def test_generate_single_image_shows_progress(client, session, project, creatives, started_images):
    c = creatives[0]
    page = client.get(f"/projects/{project.id}/creatives").text
    assert "Згенерувати зображення" in page and "Згенерувати всі (до 4)" in page
    r = client.post(f"/creatives/{c.id}/image")
    assert r.status_code == 200 and started_images == [[c.id]]
    assert "Генерую зображення" in r.text and "every 3s" in r.text


def test_generate_all_respects_limit(client, session, settings, project, creatives, started_images):
    settings.max_images_per_run = 2
    r = client.post(f"/projects/{project.id}/creatives/images")
    assert r.status_code == 200 and r.headers["HX-Trigger"] == "images-queued"
    assert started_images == [[creatives[0].id, creatives[1].id]]
    client.post(f"/projects/{project.id}/creatives/images")
    assert started_images[-1] == [creatives[2].id]
    r = client.post(f"/projects/{project.id}/creatives/images")
    assert "Усі креативи вже мають зображення" in r.text


def test_done_image_panel_download_and_outdated_badge(client, session, settings, project, creatives):
    from tests.conftest import PNG_1PX

    c = creatives[0]
    path = settings.data_dir / "images" / str(project.id) / f"{c.id}.png"
    path.parent.mkdir(parents=True)
    path.write_bytes(PNG_1PX)
    c.image_status, c.image_path = "done", f"images/{project.id}/{c.id}.png"
    c.image_prompt, c.image_format, c.image_cost_usd = c.prompt, c.format, 0.031
    session.add(c)
    session.commit()

    panel = client.get(f"/creatives/{c.id}/image-panel").text
    assert "Зображення готове" in panel and "Завантажити PNG" in panel and "Перегенерувати" in panel
    assert "test-openai-key" not in panel and "test-openai-key" not in client.get(f"/projects/{project.id}/creatives").text
    assert "every 3s" not in panel and "Промпт змінено після генерації" not in panel and "$0.0310" in panel

    img = client.get(f"/creatives/{c.id}/image.png")
    assert img.status_code == 200 and img.headers["content-type"] == "image/png" and img.content == PNG_1PX
    assert "attachment" in client.get(f"/creatives/{c.id}/image.png?download=1").headers["content-disposition"]
    assert client.get(f"/creatives/{creatives[1].id}/image.png").status_code == 404

    r = client.post(f"/creatives/{c.id}", data={"prompt": "changed", "format": "1:1"})
    assert r.headers["HX-Trigger"] == f"creative-saved-{c.id}"
    assert "Промпт змінено після генерації" in client.get(f"/creatives/{c.id}/image-panel").text


def test_failed_image_shows_error_and_retry(client, session, project, creatives):
    c = creatives[0]
    c.image_status, c.image_error = "failed", "OpenAI не відповів вчасно. Спробуйте ще раз."
    session.add(c)
    session.commit()
    panel = client.get(f"/creatives/{c.id}/image-panel").text
    assert "Не вдалося згенерувати зображення" in panel and "OpenAI не відповів вчасно" in panel
    assert "Спробувати ще раз" in panel


def test_usage_block_shows_openai_row(client, session, project):
    from app.models import UsageLog

    session.add(UsageLog(project_id=project.id, provider="claude", step="trends", cost_usd=0.5))
    session.add(UsageLog(project_id=project.id, provider="openai", step="images", cost_usd=0.03))
    session.commit()
    html = client.get(f"/projects/{project.id}/usage").text
    assert "Витрати:" in html and "Витрати Claude" not in html
    assert "Зображення (OpenAI)" in html and "$0.5300" in html


def test_generate_image_end_to_end_with_real_runner(client, session, settings, project, creatives, mock_openai):
    """Справжній runner.start_images у маршруті: фонова задача стартує в циклі подій застосунку."""
    import time

    c = creatives[0]
    r = client.post(f"/creatives/{c.id}/image")
    assert r.status_code == 200 and "Генерую зображення" in r.text
    for _ in range(50):
        panel = client.get(f"/creatives/{c.id}/image-panel").text
        if "Зображення готове" in panel:
            break
        time.sleep(0.02)
    assert "Зображення готове" in panel
    assert (settings.data_dir / "images" / str(project.id) / f"{c.id}.png").is_file()
