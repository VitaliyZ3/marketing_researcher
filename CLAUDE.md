# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

MarketingResearcher is a local FastAPI + Jinja2/HTMX webapp for marketers. Users register with email + password (`app/services/auth.py`, `app/routes/auth.py`); every page needs a session cookie, and each user sees only their own projects (`Project.user_id`). It runs one chain of steps: **brief → trends → audience → strategy → content_plan (14 days) → creatives (text prompts only)**. Claude does each step through `claude-agent-sdk`. `SPEC.md` is the full requirements document. It is written as a prompt-spec, so check it before changing behaviour.

The UI, prompts, user-facing error messages, code comments and docs are all in **Ukrainian**. Keep that when you add new text.

## Commands

```bash
source .venv/bin/activate            # Python 3.13, existing venv
pip install -r requirements.txt
uvicorn app.main:app --reload        # http://127.0.0.1:8000
python -m app.services.claude_agent "ping"   # real Claude call: checks the token and that only WebSearch/WebFetch are exposed

pytest                                # asyncio_mode=auto (pytest.ini)
pytest tests/test_runner.py::test_name -v

git config core.hooksPath .githooks   # одноразово: вмикає pre-commit, що оновлює CLAUDE.md за staged diff
SKIP_DOCS_UPDATE=1 git commit ...     # коміт без оновлення документації
```

## CI

`.github/workflows/pr-review.yml` запускається на PR у `main`:
- **`tests`** запускає `pytest` на кожен push. Якщо тести впали, вивід (`pytest.log`, `junit.xml`, `install.log`) іде в артефакт `test-results`.
- **`code-health`** запускається, якщо тести пройшли, лише при відкритті PR або за лейблом `claude-review` (лейбл знімається автоматично). Claude (Sonnet) запускає скіл `code-health-brief ci origin/<base> <head-branch>` і ставить inline-коментарі до рядків diff. Для гілок `task/<name>` (`task/<slug>`, старі — `task/<NNN>-<slug>`) після рефакторингу й безпеки він звіряє diff зі специфікацією `backlog/*/<name>.md` і коментує лише high-risk розбіжності (розділ «📋 Відповідність специфікації» у підсумковому коментарі).
- **`test-failure-analysis`** запускається, якщо тести впали. Claude (Opus) читає артефакт і коментує причини падіння.

Claude-jobs автентифікуються лише секретом `CLAUDE_CODE_OAUTH_TOKEN`, працюють read-only, без вебдоступу, і пропускають PR із форків. `claude-code-action` бере `.claude/` і `CLAUDE.md` з base-гілки, тому зміни скіла діють у CI лише після merge в `main`.

## Документація директорій

Детальний опис кожної директорії: файли, бізнес-логіка, залежності, контракти написання коду.

- @app/CLAUDE.md — застосунок: config, db, models, schemas, routes, services, prompts, templates
- @app/pipeline/CLAUDE.md — кроки ланцюга, DAG залежностей, «застарілість»
- @tests/CLAUDE.md — фікстури, точки підміни, правила написання тестів
- @backlog/CLAUDE.md — процес роботи з задачами: статуси, шаблони специфікації, правила для Claude

Хук `.githooks/pre-commit` зіставляє кожен staged-файл з найглибшим `CLAUDE.md` його директорії (файли з `backlog/` ігноруються). `app/schemas.py` і `app/prompts/` додатково зіставляються з `app/pipeline/CLAUDE.md`. Для кожного зачепленого документа хук запускає `claude -p` без інструментів і додає оновлений документ у коміт. Документи з нестейдженими правками він пропускає. Коміт хук не блокує ніколи. Якщо додаєш новий `CLAUDE.md` у піддиректорію, хук підхопить його автоматично, щойно файл стане tracked.

## Беклог задач

Задачі живуть у `backlog/`: один файл — одна задача, статус = директорія (`draft` → `review` → `development_ready` → `done`). Працюй з ними через скіл `/backlog` (`list`, `specify`, `update`, `approve`, `implement`). Ключові правила (повністю — у `backlog/CLAUDE.md`):
- `draft/` пише користувач; Claude перетворює драфт на специфікацію з питаннями в `review/`.
- На кожне питання Claude дає рівно 4 варіанти (`А`–`Г`), де `А` — поточний (рекомендований), під який уже написана специфікація. Користувач відповідає прямо у файлі: обирає варіант, пише `ок` або свій варіант; у `development_ready/` задача переходить **лише за явною командою** користувача й без відкритих питань.
- Файли задач без номера: `<slug>.md`, slug унікальний по всіх директоріях і гілках `task/*`. Старі задачі з номером (`001`–`003`) не перейменовуються.
- Перед `specify`/`update`/`approve`/`implement` Claude перевіряє відкриті PR і стан `main`. Якщо PR зачіпає файли задачі або `main` відстає від `origin/main`, Claude зупиняється й пропонує 3 варіанти наступних кроків.
- Реалізовувати можна **тільки** задачі з `development_ready/`, в окремому git worktree `.worktrees/<ім'я файлу без .md>` від `origin/main` (файл задачі переноситься туди). Гілка = `task/` + ім'я файлу задачі без `.md` (`export-pdf.md` → `task/export-pdf`), символ у символ. Після зеленого `pytest` Claude запускає застосунок з worktree на першому вільному порту від 8000 і чекає від користувача «продовжуй». Потім файл переїжджає в `done/`, а Claude комітить, пушить і створює PR (`<title>`). Далі Claude чекає завершення CI (без нових push у гілку) і повідомляє користувача про результат і коментарі CI; виправлення — лише після відповіді користувача. Якщо CI зелений і зауважень немає, worktree видаляється (гілка лишається).

## Hard constraints (from SPEC)

- Authentication uses **only `CLAUDE_CODE_OAUTH_TOKEN`**. Never use `ANTHROPIC_API_KEY`. `scrub_conflicting_env()` removes `ANTHROPIC_API_KEY`/`ANTHROPIC_AUTH_TOKEN`/`ANTHROPIC_BASE_URL` from the process env at startup and before every call.
- The agent may use **only `WebSearch` and `WebFetch`**. It runs in an empty temp `cwd` with `setting_sources=[]`, no MCP servers, and `permission_mode="dontAsk"` (see `_build_options` in `app/services/claude_agent.py`). Do not loosen any of this.
- Trend sources come only from Claude's web search. Don't add third-party APIs.
- Image generation goes **only** through `app/services/openai_images.py`, authenticated **only** with `OPENAI_API_KEY` (passed explicitly to the client, never written to `os.environ`). Both formats are generated natively (`1024x1024`, `1008x1792`), so there is no post-processing. The logo overlay is **⏸️ deferred**. Don't add `Pillow` until asked.
- There are no DB migrations. The schema comes from `SQLModel.metadata.create_all()`, so model changes need `data/app.db` deleted locally. The single exception is `_ensure_project_owner_column()` in `app/db.py`: a one-off, idempotent `ALTER TABLE project ADD COLUMN user_id` for databases created before auth. Don't add more `ALTER`s.

## Architecture

**Pipeline (`app/pipeline/`)**: each step is a `Step` subclass with `name`, `title`, `output_schema` (a Pydantic model from `app/schemas.py`), `research` (which picks the research or simple `max_turns` setting), and `task`. The step's system prompt is loaded from `app/prompts/<name>.md`. Steps are registered in `STEPS` in `app/pipeline/__init__.py`. Shared logic lives in `app/pipeline/base.py`:
- `DEPENDENCIES` is the step DAG. `build_input()` collects the confirmed brief plus the latest *usable* (`done` or `stale`) output of each dependency, and raises `StepInputError` if one is missing.
- `mark_downstream_stale()` sets transitive dependents from `done` to `stale` after a step reruns or the brief is edited. Stale steps are never rerun automatically.
- `PIPELINE_ORDER` is what "Run all" executes. `brief` isn't in it.
- Adding a step means a schema, a `Step` subclass, a prompt file, entries in `DEPENDENCIES`, `PIPELINE_ORDER` and `STEP_TITLES`, a `partials/result_<step>.html` template, export handling (`app/routes/export.py`), and a test fixture in `tests/fixtures/<step>.json`.

**Brief is special** (`app/pipeline/brief.py`, `app/routes/projects.py`): its input is `raw_input` (plus optional `answers`), not the DAG. The flow is extract → up to 5 clarifying questions (one round only) → user answers or skips → user confirms or edits the form → only then is it written to `Project.brief_json`. A brief run does *not* mark anything stale. Confirming or editing the brief does.

**Claude integration (`app/services/claude_agent.py`)**: `run_structured()` passes the Pydantic JSON Schema both as `output_format` and inline in the prompt. It falls back to `extract_json()` on the result text. On a validation failure it retries **once**, with the error text added to the prompt. Every failure becomes a `ClaudeAgentError` with a Ukrainian `user_message` (rate limit, auth, overload, `error_max_turns`, timeout, CLI not found). The error carries the `usages` collected so far, so cost is still logged.

**Background execution and SSE (`app/services/runner.py`)**: runs are `StepRun` rows that move through `pending → running → done|failed`, with `stale` set later. `start_step`/`start_all` start `asyncio.create_task`s, and the task set holds strong references to them. `execute_run` never raises. In a "Run all" chain, the first failure marks the rest failed. Progress events go to an in-memory `RunBus` per run, as pre-rendered `<li>` HTML. `/runs/{id}/events` streams them over SSE, replaying history to late subscribers. A bus is dropped 10 minutes after `done`. Because state lives in memory, `init_db()` marks any `pending`/`running` runs left from a previous process as failed.

**Persistence (`app/models.py`)**: SQLite at `DATA_DIR/app.db`. The tables are `Project` (with `raw_input` and the confirmed `brief_json`), `StepRun` (full history with input/output JSON; the UI can switch between past runs), `Creative` (prompts copied out of a creatives run so they can be edited), and `UsageLog` (tokens and `total_cost_usd` per call). Markdown exports are written to `DATA_DIR/exports/`.

**Settings**: `app/config.py`, a `pydantic-settings` class read from `.env` and cached with `lru_cache`. Modules import `get_settings` directly, which is why the test `settings` fixture monkeypatches it in each module.

## Tests

`tests/conftest.py` provides isolated settings (tmp `DATA_DIR`, fake token, no `.env`), an in-memory SQLite engine set with `db.set_engine`, and an autouse `no_network` fixture that makes `_query_once` raise. Use `mock_step_run` to make `Step.run` return `tests/fixtures/<step>.json`. Its `failures` dict injects errors per step. `add_run()` seeds `StepRun` rows. If you add a module that imports `get_settings`, add it to the patch list in the `settings` fixture.
