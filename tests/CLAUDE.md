# tests — набір тестів

## Опис

Тести pytest (`asyncio_mode=auto` у `pytest.ini`, тому `async def test_*` працюють без декораторів). Усе ізольовано: тимчасовий `DATA_DIR`, SQLite у пам'яті, фіктивний токен. **Реальні виклики Claude заборонені.** Перевірка справжнього Claude — лише вручну: `python -m app.services.claude_agent "ping"`.

## Файли та що вони перевіряють

| Файл | Покриття |
|---|---|
| `conftest.py` | Фікстури й хелпери (див. нижче). |
| `test_schemas.py` | Кожна фікстура проходить валідацію `output_schema` свого кроку; JSON Schema генерується; дефолти `Brief` (`geo`, `content_language`); обрізання питань до 5; `Literal`-поля відхиляють невідомі значення. |
| `test_pipeline.py` | `downstream_steps` (транзитивність), `build_input` (потрібен підтверджений бриф і результати залежностей, береться останній `done`/`stale`, `content_plan` не бере `trends`), `mark_downstream_stale` (лише `done → stale`), `postprocess` брифу й креативів, `_fail_interrupted_images` (креативи в `generating` → `failed`). |
| `test_claude_agent.py` | `extract_json`, ізоляція в `_build_options` (лише дозволені інструменти, `setting_sources=[]`, `strict_mcp_config`, токен в env), `scrub_conflicting_env`, `_friendly_error`, відсутній токен, структурований вихід, текстовий фолбек + один повтор, відмова після двох спроб з накопиченими `usages`. Тут `_query_once` підміняють локально. |
| `test_runner.py` | `execute_run` (успіх, `input_json`, застарівання залежних, `UsageLog`, SSE-події), створення `Creative`, невдача з логуванням витрат, відсутня залежність без виклику Claude, `start_all` послідовно й зі скасуванням решти після помилки, `subscribe` для завершеного запуску, `publish_log` (людська мітка події, напр. «Шукаю», і HTML-екранування тексту). Зображення (`mock_openai`): `start_images` + фонова генерація — файл, поля `Creative`, `UsageLog(provider="openai")`, перезапис при повторі, помилка модерації зберігає попереднє зображення, пропуск `generating`. |
| `test_routes.py` | HTTP-рівень через `TestClient(app)` (залогований як `user`) з підміненим `runner.start_step`: створення проєкту (з прив'язкою до `user_id`), повний флоу брифу (питання → відповіді → підтвердження), застарівання після редагування брифу, рендер результатів, запуск кроку, 404, редагування креативу, експорт, SSE завершеного запуску, прогрес і порожній стан на головній, огляд проєкту (stepper, «Що далі», «Технічні деталі», Tailwind CDN без Pico), рендер усіх сторінок для порожнього й повного проєкту, картка впалого кроку з останнім вдалим результатом і «Спробувати ще раз». Зображення (фікстури `creatives` і `started_images`, що підміняє `runner.start_images`): без ключа кнопки неактивні й POST → 400, одна генерація з опитуванням `every 3s`, «Згенерувати всі» з лімітом, панель готового зображення, `image.png` (200/404/вкладення), бейдж «Промпт змінено після генерації», помилка й «Спробувати ще раз», рядок «Зображення (OpenAI)» у витратах. |
| `test_auth.py` | Акаунти й сесії через анонімний `TestClient` (фікстура `anon`, `runner.start_step` і `runner.start_images` підмінено): хешування паролів (`scrypt$…`, різна сіль), `validate_registration`, `safe_next` (відсікає зовнішні URL); реєстрація (автовхід, редірект на `/welcome`, у БД лише хеш пароля й SHA-256 токена, помилки валідації 422, дублікат пошти без урахування регістру), вхід (401 при неправильних даних, `next`, захист від SQL-ін'єкцій у полі email), вихід видаляє сесію, прострочена сесія ігнорується; анонім перенаправляється на `/login?next=…` (HTMX/SSE отримують 401), публічні сторінки; ізоляція між користувачами (чужий проєкт, креатив і запуск → 404 для всіх GET/POST, нічого не запускається й не змінюється); профіль (пошта, збереження імені, лише власні проєкти, порожній стан); перший зареєстрований користувач забирає проєкти без власника (наступні — ні), `init_db` віддає їх користувачу з найменшим id та мігрує стару таблицю `project` (додає `user_id` та індекс `ix_project_user_id`, дані зберігаються, повторний виклик безпечний). |
| `test_ui.py` | Відсутність емодзі в шаблонах, `app/static/*`, `app/services/runner.py` і `app/routes/creatives.py`; `STEP_BLURBS` покриває `PIPELINE_ORDER`; `next_action(steps_context(...)["cards"])`: `run_all`, `run_step` (наступний або впалий крок), `refresh_stale` має пріоритет над незапущеним, `all_done`, `busy` для `running`/`pending`. |
| `test_export.py` | `build_markdown`: усі розділи, екранування `|`, відредаговані промпти, позначка «застаріло», порожній бриф, рядок `Зображення: …` лише для креативів зі згенерованим зображенням. |
| `test_openai_images.py` | `generate_image`: розміри `1024x1024`/`1008x1792` і модель з налаштувань, PNG і `cost_usd` з `usage` (і без `usage`), відсутній ключ без виклику, `_friendly_error` для 401/429/модерації/розміру/таймауту, ключ передається клієнту явно й не потрапляє в `os.environ` (тут `_call_openai` повертають до справжнього й підміняють `openai.AsyncOpenAI`). |
| `fixtures/<step>.json` | Еталонні виходи кроків (`brief`, `trends`, `audience`, `strategy`, `content_plan`, `creatives`). Узгоджені між собою: `ref`-и плану (`D1-1`, `D3-1`) збігаються з `plan_item_ref` креативів, імена персон — з планом. |

## Фікстури й хелпери `conftest.py`

- **`settings`** (autouse) — `Settings(_env_file=None, data_dir=tmp_path, claude_code_oauth_token="test-token", openai_api_key="test-openai-key")`, `get_settings.cache_clear()`, плюс monkeypatch `get_settings` у модулях: `app.config`, `app.db`, `app.pipeline.base`, `app.services.claude_agent`, `app.routes`, `app.routes.export`, `app.routes.creatives`, `app.services.runner`, `app.main`.
- **`engine`** (autouse) — SQLite `sqlite://` + `StaticPool`, `create_all`, `db.set_engine(eng)`; після тесту `set_engine(None)`.
- **`session`** — `Session(engine)`.
- **`no_network`** (autouse) — `claude_agent._query_once` і `openai_images._call_openai` кидають `AssertionError`.
- **`mock_openai`** — підміняє `openai_images._call_openai`: повертає `PNG_1PX` (мінімальний PNG без Pillow) і фіктивний `usage`. Повертає `(calls, failures)`: `calls` — список `{prompt, size, model}`, `failures[prompt] = Exception`.
- **`user`** — `User` з поштою `owner@example.com` і паролем `root`, створений через `auth.create_user`.
- **`login(client, session, user)`** — хелпер (не фікстура): створює сесію через `auth.create_session`, ставить cookie `auth.SESSION_COOKIE` на тестовий клієнт і повертає сирий токен.
- **`project`** — `Project` користувача `user` (`user_id=user.id`) з підтвердженим брифом з `fixtures/brief.json`.
- **`add_run(session, project_id, step, status="done", output=None)`** — створює `StepRun` з фікстурою кроку як `output_json`.
- **`load_fixture(step)`** — читає `fixtures/<step>.json`.
- **`mock_step_run`** — підміняє `Step.run`: повертає валідовану фікстуру й `CallUsage(100, 50, 0.01)`, шле подію `search`. Повертає `(calls, failures)`: `calls` — список `(step, input_data)`, `failures[step] = Exception` змушує крок впасти.

## Залежності

- Імпортують `app.config`, `app.db`, `app.models`, `app.pipeline`, `app.services.{auth,claude_agent,runner}`, `app.routes` (`STEP_BLURBS`), `app.routes.auth` (`safe_next`), `app.routes.steps` (`next_action`, `steps_context`), `app.routes.export`, `app.main`, `app.schemas`.
- Точки підміни в `app/`, на які спираються тести: `get_settings` у перелічених модулях, `db.set_engine`, `claude_agent._query_once`, `Step.run`, `openai_images._call_openai`, `runner.start_step`, `runner.start_images`, `runner._tasks` (тести чекають `asyncio.gather(*runner._tasks)`). Перейменування будь-якої з них ламає тести.

## Контракти написання тестів

1. **Ніякої мережі.** Не знімай `no_network`. Для логіки кроків використовуй `mock_step_run`, для `claude_agent` — локальний monkeypatch `_query_once` з `(raw, CallUsage)`.
2. **Новий модуль з `get_settings`** → додай його в список у фікстурі `settings`, інакше тест прочитає справжній `.env`/`./data`.
3. **Новий крок** → `fixtures/<step>.json`, валідний за схемою (його автоматично перевірять параметризовані тести за `STEPS`), і запис у `STEP_BLURBS` (`test_ui.py` звіряє його з `PIPELINE_ORDER`). Тримай посилання між фікстурами узгодженими.
4. **Зміна схеми** → онови відповідну фікстуру, а також перевір `test_routes.py::test_project_page_renders_all_results` і `test_export.py`, які шукають конкретні рядки з фікстур.
5. **Дані в БД** — через `add_run`/фікстуру `project`, а не ручні SQL. Після дій роутів або раннера викликай `session.expire_all()` перед перевіркою.
6. **Асинхронні тести** — просто `async def`. Фонові задачі дочікуй через `asyncio.gather(*runner._tasks)`.
7. **Роути** тестуй через фікстуру `client` у `test_routes.py` (вона підміняє `runner.start_step`, а запущене пише в `client.started`). Клієнт уже залогований як `user`; проєкти в тестах створюй з `user_id`, інакше власник не побачить їх (ізоляція за користувачем). Для неавторизованих сценаріїв — фікстура `anon` у `test_auth.py`.
8. **Рядки в перевірках** — українські, як у UI й повідомленнях застосунку.
9. **Без емодзі в UI.** `test_ui.py::test_no_emoji_in_ui` сканує шаблони, `app/static/*`, `app/services/runner.py` і `app/routes/creatives.py`.
10. Запуск: `pytest` або `pytest tests/test_runner.py::test_name -v`.
