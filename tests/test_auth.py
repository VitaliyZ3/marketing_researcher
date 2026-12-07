import hashlib
import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app import db
from app.main import app
from app.models import Creative, Project, StepRun, User, UserSession, utcnow
from app.routes.auth import safe_next
from app.services import auth
from tests.conftest import add_run, login


@pytest.fixture
def anon(monkeypatch):
    """Клієнт без сесії; запуск кроків підмінено, щоб не чіпати справжній runner."""
    started: list[tuple] = []

    def fake_start_step(session, project_id, step, extra_input=None):
        run = StepRun(project_id=project_id, step=step, status="running", input_json="{}")
        session.add(run)
        session.commit()
        session.refresh(run)
        started.append((project_id, step))
        return run

    images: list[list[int]] = []
    monkeypatch.setattr("app.services.runner.start_step", fake_start_step)
    monkeypatch.setattr("app.services.runner.start_images", lambda session, ids: images.append(ids) or ids)
    with TestClient(app) as c:
        c.started, c.images = started, images
        yield c


def _register(client, email="a@b.c", password="root"):
    return client.post("/register", data={"email": email, "password": password}, follow_redirects=False)


def _orphan(session, name="Старий") -> Project:
    p = Project(name=name, raw_input="x")
    session.add(p)
    session.commit()
    session.refresh(p)
    return p


# ---------- Паролі й валідація ----------


def test_hash_and_verify_password():
    h1, h2 = auth.hash_password("root"), auth.hash_password("root")
    assert h1.startswith("scrypt$") and h1 != h2  # різна сіль — різні хеші
    assert auth.verify_password("root", h1) and auth.verify_password("root", h2)
    assert not auth.verify_password("Root", h1)
    assert not auth.verify_password("root", "зіпсований-хеш")


def test_validate_registration():
    assert auth.validate_registration(" A@B.c ", "root") == []
    assert auth.validate_registration("ab.c", "root") == ["Вкажіть коректну пошту"]
    assert auth.validate_registration("@b.c", "x") == ["Вкажіть коректну пошту"]
    assert auth.validate_registration("a@", "x") == ["Вкажіть коректну пошту"]
    assert auth.validate_registration("a@b.c", "") == ["Вкажіть пароль"]


def test_safe_next():
    assert safe_next("/projects/1?x=1") == "/projects/1?x=1"
    for bad in ("//evil.com", "https://evil.com", "/\\evil.com", "", None, "evil"):
        assert safe_next(bad) == "/"


# ---------- Реєстрація, вхід, вихід ----------


def test_register_success_logs_in(anon, session):
    r = _register(anon)
    assert r.status_code == 303 and r.headers["location"] == "/welcome"
    assert auth.SESSION_COOKIE in r.cookies
    welcome = anon.get("/welcome")
    assert welcome.status_code == 200 and "Вітаємо в MarketingResearcher" in welcome.text
    assert "Перевірте бриф" in welcome.text and "Контент-план (14 днів)" in welcome.text
    assert 'href="/projects/new"' in welcome.text
    page = anon.get("/")
    assert page.status_code == 200 and "a@b.c" in page.text and "Вийти" in page.text
    user = session.exec(select(User)).one()
    assert user.email == "a@b.c"
    # У БД — лише scrypt-хеш пароля і SHA-256 токена.
    assert user.password_hash.startswith("scrypt$") and "root" not in user.password_hash
    token = anon.cookies.get(auth.SESSION_COOKIE)
    row = session.exec(select(UserSession)).one()
    assert row.token_hash == hashlib.sha256(token.encode()).hexdigest() and token not in row.token_hash


@pytest.mark.parametrize("email,password,message", [
    ("ab.c", "root", "Вкажіть коректну пошту"),
    ("a@b.c", "", "Вкажіть пароль"),
])
def test_register_validation_errors(anon, session, email, password, message):
    r = _register(anon, email, password)
    assert r.status_code == 422 and message in r.text
    assert session.exec(select(User)).all() == []


def test_register_duplicate_email_case_insensitive(anon, session):
    _register(anon, "a@b.c")
    anon.cookies.clear()
    r = _register(anon, "  A@B.C ")
    assert r.status_code == 422 and "Акаунт з такою поштою вже існує. Увійдіть" in r.text
    assert 'value="A@B.C"' in r.text  # введена пошта лишається в полі
    assert len(session.exec(select(User)).all()) == 1


def test_login_wrong_password_and_success_with_next(anon, session):
    auth.create_user(session, "a@b.c", "root")
    r = anon.post("/login", data={"email": "a@b.c", "password": "nope"}, follow_redirects=False)
    assert r.status_code == 401 and "Неправильна пошта або пароль" in r.text
    r = anon.post("/login", data={"email": "x@y.z", "password": "root"}, follow_redirects=False)
    assert "Неправильна пошта або пароль" in r.text
    r = anon.post("/login", data={"email": "A@B.C", "password": "root", "next": "/profile"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/profile"


@pytest.mark.parametrize("payload", [
    "' OR '1'='1",
    "' OR '1'='1' -- ",
    "x' UNION SELECT id, email, password_hash, name, created_at FROM user -- ",
    "'; DROP TABLE user; -- ",
    "a@b.c' --",
])
def test_login_email_field_rejects_sql_injection(anon, session, payload):
    """Форма логіну параметризує запит — ін'єкція в полі email не обходить вхід і не чіпає БД."""
    auth.create_user(session, "a@b.c", "root")
    r = anon.post("/login", data={"email": payload, "password": "root"}, follow_redirects=False)
    assert r.status_code == 401 and "Неправильна пошта або пароль" in r.text
    # Таблиця user ціла, і зловмисник не отримав сесію.
    assert session.exec(select(User)).all() != []
    assert auth.SESSION_COOKIE not in r.cookies


@pytest.mark.parametrize("next_url", ["//evil.com", "https://evil.com/x"])
def test_login_ignores_external_next(anon, session, next_url):
    auth.create_user(session, "a@b.c", "root")
    r = anon.post("/login", data={"email": "a@b.c", "password": "root", "next": next_url}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"


def test_login_page_keeps_next_and_redirects_logged_in(anon, session, user):
    assert 'value="/projects/5"' in anon.get("/login?next=/projects/5").text
    assert 'value="/"' in anon.get("/login?next=//evil.com").text
    login(anon, session, user)
    for url in ("/login", "/register"):
        r = anon.get(url, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/"


def test_logout_deletes_session(anon, session, user):
    token = login(anon, session, user)
    r = anon.post("/logout", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"
    session.expire_all()
    assert session.exec(select(UserSession)).all() == []
    anon.cookies.set(auth.SESSION_COOKIE, token)  # той самий cookie після виходу
    r = anon.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login")


def test_expired_session_is_ignored(anon, session, user):
    login(anon, session, user)
    row = session.exec(select(UserSession)).one()
    row.expires_at = utcnow() - timedelta(minutes=1)
    session.add(row)
    session.commit()
    r = anon.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login")
    assert auth.user_by_token(session, anon.cookies.get(auth.SESSION_COOKIE)) is None


# ---------- Неавторизований доступ ----------


def test_anonymous_is_redirected_to_login(anon, project):
    for url in ("/", f"/projects/{project.id}", f"/projects/{project.id}/export.md", "/profile", "/projects/new",
                "/welcome"):
        r = anon.get(url, follow_redirects=False)
        assert r.status_code == 303, url
        assert r.headers["location"].startswith("/login?next=%2F"), url
    r = anon.get(f"/projects/{project.id}?x=1", follow_redirects=False)
    assert r.headers["location"] == f"/login?next=%2Fprojects%2F{project.id}%3Fx%3D1"
    r = anon.post("/projects", data={"name": "x", "raw_input": "y"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"  # без next: GET /projects не існує
    assert anon.started == []


def test_anonymous_htmx_and_sse_get_401(anon, session, project):
    r = anon.get(f"/projects/{project.id}/steps/trends/card", headers={"HX-Request": "true"})
    assert r.status_code == 401 and r.headers["HX-Redirect"] == "/login"
    run = add_run(session, project.id, "trends")
    assert anon.get(f"/runs/{run.id}/events").status_code == 401


def test_public_pages_without_session(anon):
    assert "Увійти" in anon.get("/login").text
    assert "Створити акаунт" in anon.get("/register").text
    assert anon.get("/static/app.css").status_code == 200
    page = anon.get("/login").text
    assert "Вийти" not in page and 'href="/profile"' not in page  # на сторінці входу — лише логотип


# ---------- Ізоляція між користувачами ----------


@pytest.fixture
def foreign(session, project):
    """Проєкт користувача B (власник фікстури `project`) з запуском і креативом."""
    add_run(session, project.id, "content_plan")
    run = add_run(session, project.id, "creatives")
    c = Creative(project_id=project.id, step_run_id=run.id, plan_item_ref="D1-1", prompt="p", format="1:1",
                 image_status="done", image_path=f"images/{project.id}/1.png")
    session.add(c)
    session.commit()
    session.refresh(c)
    return {"pid": project.id, "run": run.id, "creative": c.id}


def test_user_cannot_access_foreign_project(anon, session, foreign, settings):
    path = settings.data_dir / "images" / str(foreign["pid"]) / "1.png"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"png")
    other = auth.create_user(session, "other@example.com", "root")
    login(anon, session, other)

    pid, cid, rid = foreign["pid"], foreign["creative"], foreign["run"]
    gets = [
        f"/projects/{pid}", f"/projects/{pid}/brief", f"/projects/{pid}/brief/panel",
        f"/projects/{pid}/steps/trends/card", f"/projects/{pid}/usage", f"/projects/{pid}/creatives",
        f"/projects/{pid}/export.md", f"/creatives/{cid}/image-panel", f"/creatives/{cid}/image.png",
        f"/runs/{rid}/events",
    ]
    posts = [
        (f"/projects/{pid}/brief/answers", {"question": "q", "answer": "a"}),
        (f"/projects/{pid}/brief/regenerate", {"raw_input": "x"}),
        (f"/projects/{pid}/brief", {"product": "x"}),
        (f"/projects/{pid}/steps/trends/run", {}),
        (f"/projects/{pid}/run-all", {}),
        (f"/projects/{pid}/creatives/images", {}),
        (f"/creatives/{cid}", {"prompt": "hacked", "format": "1:1"}),
        (f"/creatives/{cid}/image", {}),
    ]
    for url in gets:
        r = anon.get(url)
        assert r.status_code == 404, url
        assert r.json()["detail"] == "Проєкт не знайдено", url
    for url, data in posts:
        assert anon.post(url, data=data).status_code == 404, url

    assert anon.started == [] and anon.images == []
    session.expire_all()
    assert session.get(Creative, cid).prompt == "p"
    assert session.get(Project, pid).raw_input == "Кав'ярня у Львові…"
    assert "«Зерно»" not in anon.get("/").text  # апостроф у назві екранується в HTML
    assert "«Зерно»" not in anon.get("/profile").text


# ---------- Профіль ----------


def test_profile_shows_email_saves_name_and_lists_own_projects(anon, session, project):
    other = auth.create_user(session, "other@example.com", "root")
    session.add(Project(user_id=other.id, name="Чужий проєкт", raw_input="x"))
    session.commit()
    owner = session.get(User, project.user_id)
    login(anon, session, owner)

    page = anon.get("/profile").text
    assert "Профіль" in page and "owner@example.com" in page and "Мої проєкти" in page
    assert 'href="/welcome"' in page
    assert "«Зерно»" in page and "0 з 5 кроків" in page and "Чужий проєкт" not in page

    r = anon.post("/profile", data={"name": "  Олена  "}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/profile")
    page = anon.get(r.headers["location"]).text
    assert "Збережено" in page and 'value="Олена"' in page
    session.expire_all()
    assert session.get(User, owner.id).name == "Олена"
    assert "Олена" in anon.get("/").text  # ім'я в шапці

    anon.post("/profile", data={"name": "  "})
    session.expire_all()
    assert session.get(User, owner.id).name == ""


def test_profile_empty_state(anon, session, user):
    login(anon, session, user)
    page = anon.get("/profile").text
    assert "Проєктів ще немає" in page and "Створити проєкт" in page


# ---------- Наявні проєкти й перехід зі старої схеми ----------


def test_first_registered_user_gets_orphan_projects(anon, session):
    # Проєкти без власника створюються після старту клієнта, щоб їх не забрав init_db.
    a, b = _orphan(session, "Старий 1"), _orphan(session, "Старий 2")
    _register(anon, "first@example.com")
    page = anon.get("/").text
    assert "Старий 1" in page and "Старий 2" in page
    first = session.exec(select(User).where(User.email == "first@example.com")).one()
    session.expire_all()
    assert session.get(Project, a.id).user_id == first.id and session.get(Project, b.id).user_id == first.id

    anon.cookies.clear()
    late = _orphan(session, "Ще один без власника")
    _register(anon, "second@example.com")
    page = anon.get("/").text
    assert "Старий 1" not in page and "Ще один без власника" not in page
    assert "Створити перший проєкт" in page
    session.expire_all()
    assert session.get(Project, late.id).user_id is None


def test_assign_orphans_on_startup_to_lowest_user_id(session):
    first = auth.create_user(session, "a@example.com", "root")
    auth.create_user(session, "b@example.com", "root")
    p = _orphan(session)
    db.init_db()
    session.expire_all()
    assert session.get(Project, p.id).user_id == first.id


def test_init_db_migrates_old_project_table(settings):
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    with eng.begin() as conn:
        conn.execute(text(
            "CREATE TABLE project (id INTEGER PRIMARY KEY, name VARCHAR NOT NULL, raw_input VARCHAR NOT NULL, "
            "brief_json VARCHAR, content_language VARCHAR NOT NULL, created_at DATETIME NOT NULL, "
            "updated_at DATETIME NOT NULL)"
        ))
        conn.execute(text(
            "INSERT INTO project (id, name, raw_input, brief_json, content_language, created_at, updated_at) "
            "VALUES (7, 'Старий проєкт', 'опис', NULL, 'українська', '2026-01-01 00:00:00', '2026-01-01 00:00:00')"
        ))
    SQLModel.metadata.create_all(eng, tables=[StepRun.__table__, Creative.__table__])
    with Session(eng) as s:
        s.add(StepRun(id=3, project_id=7, step="creatives", status="done", output_json=json.dumps({})))
        s.add(Creative(id=5, project_id=7, step_run_id=3, plan_item_ref="D1-1", prompt="старий промпт"))
        s.commit()
    db.set_engine(eng)

    db.init_db()
    with eng.connect() as conn:
        assert "user_id" in {row[1] for row in conn.execute(text("PRAGMA table_info(project)"))}
        assert "ix_project_user_id" in {row[1] for row in conn.execute(text("PRAGMA index_list(project)"))}
    with Session(eng) as s:
        old = s.get(Project, 7)
        assert (old.name, old.raw_input, old.user_id) == ("Старий проєкт", "опис", None)

    db.init_db()  # повторний виклик нічого не ламає
    with Session(eng) as s:
        assert s.get(Project, 7).name == "Старий проєкт"
        assert s.get(StepRun, 3).status == "done"
        assert s.get(Creative, 5).prompt == "старий промпт"
        user = auth.create_user(s, "first@example.com", "root")
        assert s.get(Project, 7).user_id == user.id
