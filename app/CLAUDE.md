# app — застосунок

## Опис

Пакет FastAPI-застосунку: серверний рендеринг Jinja2 + HTMX (SSE-розширення), SQLite через SQLModel, кроки маркетингового ланцюга через `claude-agent-sdk`. Один процес, багато користувачів з акаунтами (кожен бачить лише свої проєкти), стан фонових запусків — у пам'яті процесу.

## Файли та бізнес-логіка

### Корінь пакета

| Файл | Що робить |
|---|---|
| `main.py` | Створює `app`, монтує `/static`, підключає роутери `auth`, `projects`, `steps`, `creatives`, `export`. Реєструє обробник `LoginRequired` (`login_required_handler`): для HTMX — 401 + `HX-Redirect: /login`; для SSE (`Accept: text/event-stream` або шлях на `/events`) — 401; для не-GET — 303 на `/login`; для GET — 303 на `/login?next=<шлях>`. У `lifespan` створює `data_dir`/`exports_dir`, викликає `scrub_conflicting_env()`, попереджає про відсутній токен, викликає `init_db()`. |
| `config.py` | `Settings` (pydantic-settings, `.env`): `claude_code_oauth_token` (`SecretStr`), `claude_model`, `claude_max_turns_research`/`_simple`, `claude_timeout_seconds`, `claude_cli_path`, `openai_api_key` (`SecretStr`), `openai_image_model` (`gpt-image-2.5-sunburst`), `openai_image_quality`, `openai_timeout_seconds`, ціни `openai_price_text_input_per_m`/`openai_price_image_output_per_m`, `max_images_per_run`, `data_dir`; властивості `db_path`, `exports_dir`, `images_dir`, `has_token`, `has_openai_key`. `get_settings()` кешується через `lru_cache`. |
| `db.py` | Лінивий глобальний `Engine` (`get_engine`), `set_engine` для тестів, `init_db()` = `create_all` + `_ensure_project_owner_column()` (разове додавання `project.user_id` та індексу в БД до авторизації) + `_assign_orphan_projects()` (проєкти без власника отримує користувач з найменшим id, якщо він є) + `_fail_interrupted_runs()` (усі `pending`/`running` → `failed`) + `_fail_interrupted_images()` (креативи в `generating` → `failed`), FastAPI-залежність `get_session()`. |
| `models.py` | Таблиці `User`, `UserSession`, `Project`, `StepRun`, `Creative`, `UsageLog`; `utcnow()`. `User.email` — унікальний, завжди в нижньому регістрі; `User.password_hash` — `scrypt$n$r$p$<salt>$<hash>`; `UserSession.token_hash` — SHA-256 від токена з cookie, `expires_at`. `Project.user_id` — власник (`None` — проєкт з БД до авторизації, недоступний, доки його не отримає перший користувач). `Creative.status` (`draft`/`edited`) — лише редагування промпту; стан зображення — окремі поля `image_status` (`IMAGE_STATUSES`: `none`/`generating`/`done`/`failed`), `image_path` (відносно `data_dir`), `image_error`, `image_prompt`/`image_format` (з чого зроблено зображення), `image_cost_usd`, `image_generated_at`. Усі дати — UTC. JSON зберігається рядками (`brief_json`, `input_json`, `output_json`, `meta_json`). |
| `schemas.py` | Pydantic-схеми виходу кроків (`BriefDraft`, `TrendsResult`, `AudienceResult`, `StrategyResult`, `ContentPlanResult`, `CreativesResult`) і вкладені моделі. Дефолти `geo="Україна"`, `content_language="українська"`, ліміт питань `MAX_CLARIFY_QUESTIONS = 5`. |

### `pipeline/`

Кроки ланцюга, DAG залежностей і логіка «застарілості». Детально — у `app/pipeline/CLAUDE.md`.

### `services/`

| Файл | Що робить |
|---|---|
| `auth.py` | Акаунти й сесії лише зі стандартної бібліотеки. `SESSION_COOKIE = "mr_session"`, `SESSION_TTL_DAYS = 30`. `hash_password`/`verify_password` (scrypt із випадковою сіллю), `normalize_email`, `validate_registration` (пошта з `@` і непорожніми частинами, непорожній пароль), `get_user_by_email`, `create_user` (перший користувач отримує всі проєкти без власника), `authenticate`, `create_session` (повертає сирий токен, у БД — лише SHA-256), `user_by_token` (враховує `expires_at`), `delete_session`. |
| `claude_agent.py` | Єдина точка виклику Claude. `run_structured(prompt, system_prompt, schema_model, max_turns, on_event, settings)` → `AgentResult(output, usages)`. Всередині — `_query_once` (один виклик SDK у тимчасовому `cwd`, трансляція подій у `on_event`: `system`/`text`/`search`/`fetch`/`tool`/`warning`), `_build_options` (ізоляція агента), `extract_json` (запасний розбір тексту), `_friendly_error` (мапінг помилок на українські повідомлення). Будь-яка помилка → `ClaudeAgentError(user_message, usages)`. CLI-перевірка: `python -m app.services.claude_agent "ping"`. |
| `runner.py` | Фоновий запуск і SSE. `create_run` → `StepRun(pending)` + шина; `start_step`/`start_all` породжують `asyncio`-задачі (`_tasks` тримає посилання); `execute_run` ніколи не кидає винятків. Після успіху: `output_json`, облік витрат, `mark_downstream_stale` (крім `brief`), для `creatives` — рядки `Creative`. `publish_log` формує рядок `<li class="log-{kind}">` з часом і текстовою міткою `<span class="log-label">` з `LOG_LABELS` (невідомий `kind` → «Подія»). `RunBus` зберігає історію подій (готові `<li>`), `subscribe` віддає історію + нові події до `done`, шина живе `BUS_TTL_SECONDS` після завершення. Зображення: `start_images(session, ids)` ставить `generating` (пропускає вже `generating`) і породжує `_execute_images` — послідовна генерація, PNG у `images_dir/<project_id>/<creative_id>.png`, облік витрат; ніколи не кидає винятків, помилка → `image_status="failed"` з `image_error`. SSE для зображень не використовується. |
| `openai_images.py` | Єдина точка виклику OpenAI. `generate_image(prompt, format, settings)` → `ImageResult(png, usage)`. `IMAGE_SIZES` (`1:1` → `1024x1024`, `9:16` → `1008x1792`, нативно), `_call_openai` (один виклик `images.generate`, `import openai` ліниво; точка підміни в тестах), `_usage_from` (вартість = текстові вхідні × ціна + вихідні × ціна), `_friendly_error` (ключ, 429, модерація, розмір/модель, таймаут). Будь-яка помилка → `OpenAIImageError(user_message, usage)`. Не імпортує з `app` нічого, крім `config`. |
| `usage.py` | `log_claude_usage` / `log_openai_usage` (пишуть `UsageLog` з `provider` `claude`/`openai`, не комітять) і `project_usage` (агрегати загалом і по кроках для блоку витрат; рядки OpenAI підписані через `USAGE_LABELS`, напр. «Зображення (OpenAI)»). |

### `routes/`

| Файл | Маршрути та логіка |
|---|---|
| `__init__.py` | Спільний `templates` (Jinja2), глобали шаблонів `STATUS_LABELS` (людські підписи статусів: «Ще не запускали», «У черзі», «Працюю…», «Готово», «Не вдалося», «Варто оновити»), `STEP_BLURBS` (одне речення для маркетолога про кожен крок, крім `brief`) `has_token()`, `has_openai_key()` і `max_images_per_run()`, фільтр `dt` (UTC → локальний час). Авторизація: виняток `LoginRequired`, залежності `optional_user` (користувач за cookie або `None`) і `current_user` (кидає `LoginRequired`, кладе користувача в `request.state.user` для шапки). `get_project_or_404(session, project_id, user)` — чужий проєкт теж 404. |
| `auth.py` | `GET/POST /register` (помилки валідації й «пошта вже існує» → 422; після реєстрації — вхід і 303 на `/welcome`), `GET/POST /login` (помилка → 401, повідомлення `LOGIN_ERROR`; параметр `next` проходить через `safe_next` — лише відносний шлях), `POST /logout` (видаляє сесію й cookie), `GET /welcome` (онбординг зі списком кроків із `PIPELINE_ORDER`/`STEP_TITLES`), `GET/POST /profile` (ім'я, список проєктів через `user_projects`). Cookie `httponly`, `samesite=lax`, `max_age` = `SESSION_TTL_DAYS`. Для вже авторизованого `/login` і `/register` ведуть на `/`. |
| `projects.py` | `user_projects(session, user)` — проєкти користувача (свіжі першими) з розібраним брифом, кількістю кроків `done` з `PIPELINE_ORDER`, `has_stale`; використовується на головній і в профілі. `/` (список карток проєктів; у шаблон передається `items`), `/projects/new`, `POST /projects` (створення з `user_id` + запуск `brief`), екран брифу: `GET /projects/{id}/brief` і `/brief/panel`, `POST /brief/answers` (другий прохід з відповідями або `?skip=true`, якщо відповідей немає), `POST /brief/regenerate` (новий `raw_input`, скидає `brief_json`), `POST /brief` (валідація форми → `Brief`, запис `brief_json`, `mark_downstream_stale("brief")`), `GET /projects/{id}` (сторінка проєкту; без брифу — редирект). `brief_context` — машина станів екрана брифу: `running → questions → confirm`, `edit` для підтвердженого, `failed`. |
| `steps.py` | `POST /projects/{id}/steps/{step}/run` (не запускає повторно, якщо вже `pending`/`running`), `POST /projects/{id}/run-all`, `GET .../steps/{step}/card?run_id=` (перемикання історії запусків, ставить `HX-Trigger: stepsChanged`), `GET /projects/{id}/usage`, `GET /runs/{id}/events` (SSE; перевіряє, що проєкт запуску належить користувачу). Допустимі кроки — лише з `PIPELINE_ORDER`, інакше 404. `card_context` додає `fallback_run`/`fallback_output` — останній придатний (`USABLE_STATUSES`) результат, поки актуальний запуск працює або впав. `next_action(cards)` — одна рекомендація для блоку «Що далі» (`kind`: `busy`/`run_all`/`refresh_stale`/`run_step`/`all_done`, `step`, `label`); `steps_context` повертає `cards`, `any_busy`, `next_action`. |
| `creatives.py` | `GET /projects/{id}/creatives` (редактор промптів), `POST /creatives/{id}` (зберігає промпт і формат `1:1`/`9:16`, статус `edited`, повертає фрагмент «Збережено» і `HX-Trigger: creative-saved-<id>`). Зображення: `POST /creatives/{id}/image` (одна генерація, без ключа — 400), `POST /projects/{id}/creatives/images` («Згенерувати всі», до `max_images_per_run` креативів без зображення; повертає `partials/creatives_toolbar.html` і `HX-Trigger: images-queued`), `GET /creatives/{id}/image-panel` (фрагмент `partials/creative_image.html`), `GET /creatives/{id}/image.png` (`FileResponse` за шляхом з БД, `?download=1` — вкладення). `_get_creative_or_404(session, id, user)` перевіряє власника проєкту (чужий креатив — 404). `creatives_with_context` з'єднує рядки `Creative` останнього придатного запуску з позиціями контент-плану; `images_to_generate` — кандидати для пакетної генерації. |
| `export.py` | `GET /projects/{id}/export.md`: `build_markdown` збирає звіт з брифу й останніх придатних результатів (з позначкою «застаріло»), пише копію в `exports_dir`, віддає як вкладення. Креативи беруться з таблиці `Creative` (тобто з урахуванням правок); для креативів зі згенерованим зображенням додається рядок `Зображення: <data_dir>/images/…`. |

Усі роутери, крім `auth`, створюються з `dependencies=[Depends(current_user)]`.

### `prompts/`

Системні промпти кроків, `<step>.md`, українською. Містять роль, методику й вимоги до полів. Їх читає `Step.system_prompt` під час кожного запуску.

### `templates/` і `static/`

- `base.html` — підключає шрифт Inter (Google Fonts), `/static/app.css`, Tailwind CSS з CDN (плагін `forms`) з `tailwind.config` (палітра `mr-*` на CSS-змінних, `darkMode: "media"`), HTMX 2 і `htmx-ext-sse` з CDN, `/static/app.js`. Імпортує макроси `partials/icons.html` і `partials/ui.html`; блоки `title`, `head_extra`, `page_header`, `content`. Банер про відсутній токен — через `ui.notice`. Навігація (посилання «Проєкти», ім'я/пошта з посиланням на `/profile`, «Новий проєкт», «Вийти») показується лише за наявності `request.state.user`.
- `partials/icons.html` — макрос `icon(name, cls)` з inline SVG-іконками (невідома назва → `info`).
- `partials/ui.html` — спільні макроси оформлення (`btn`, `card`, `input`, `label`, `notice`, `page_head`, `empty_state`, `tech_details`, `section_title`, `source_link`, `status_tone`, `status_icon`).
- Сторінки: `index.html` (сітка карток проєктів із прогресом або порожній стан), `new_project.html`, `brief.html`, `project.html`, `creatives.html`, `login.html`, `register.html`, `welcome.html` (онбординг), `profile.html` (пошта, ім'я, «Мої проєкти»).
- `partials/brief_panel.html` — панель брифу за станом з `brief_context`. Під час виконання підписується на `/runs/{id}/events`, а на `sse:done` перезавантажує себе через `/brief/panel`.
- `partials/overview.html` — блок `#overview` сторінки проєкту: степер статусів кроків і «Що далі» за `next_action`. Оновлюється на подію `cardsChanged` вибіркою `#overview` з `GET /projects/{id}`.
- `partials/steps.html` → `step_card.html` для кожного кроку. Картка показує лог через SSE (`sse-swap="log"`, `hx-swap="beforeend"`), на `sse:done` перезапитує `/card`. Результат рендериться через `{% include "partials/result_" ~ step ~ ".html" %}`.
- `partials/usage.html` («Витрати:» — Claude і OpenAI) оновлюється на подію `stepsChanged`.
- `partials/creative_card.html` — картка креативу (позиція плану, форма промпту) + `partials/creative_image.html` — блок зображення: прев'ю, бейджі «Зображення готове» / «Промпт змінено після генерації», помилка, кнопки. Блок перезапитує себе через `/creatives/{id}/image-panel` кожні 3 с під час `generating`, а також на `creative-saved-<id>` і `images-queued`. `partials/creatives_toolbar.html` — кнопка «Згенерувати всі (до N)». Без ключа OpenAI кнопки неактивні.
- `static/app.css` — дизайн-токени `--mr-*` (формат «R G B», світла й темна тема через `prefers-color-scheme`), стилі логу (`.log`, `.log-label`), анімації `mr-spin`/`mr-pulse`, `.swatch`. Кольори задаються лише тут; шаблони користуються утилітами `mr-*`.
- `static/app.js` — копіювання промпту в буфер обміну (`[data-copy]`, підпис у `[data-copy-label]`), автопрокрутка логу на `htmx:sseMessage`, подія `cardsChanged` на `body` після заміни `#card-*` або `#steps`.

## Залежності між модулями

Напрям імпортів (лише згори вниз):

```
main → routes → services.runner → pipeline → services.claude_agent → config
                 │                    └→ models, schemas
                 ├→ services.openai_images → config          (з services.runner)
                 ├→ services.usage → models, services.claude_agent (CallUsage), services.openai_images (ImageUsage)
                 ├→ services.auth → models
                 └→ pipeline.base (latest_*, mark_downstream_stale, PIPELINE_ORDER, STEP_TITLES, DEPENDENCIES, USABLE_STATUSES), schemas, db
db → config, models
```

- `claude_agent.py`, `openai_images.py` і `schemas.py` не імпортують нічого з `app`, крім `config`. Тримай їх такими.
- `pipeline` не знає про `runner` і `routes`; `runner` не знає про `routes`.
- `routes/auth.py` бере `user_projects` з `routes/projects.py`; у `routes/__init__.py` сервіс імпортується як `auth_service`, щоб не плутати з підмодулем `app.routes.auth`.
- Зовнішні залежності: `fastapi`, `sse-starlette`, `sqlmodel`, `pydantic(-settings)`, `jinja2`, `claude-agent-sdk` (імпортується ліниво всередині функцій `claude_agent.py`), `openai` (ліниво всередині `openai_images.py`). Автентифікація — без сторонніх залежностей.
- Тести (`tests/`) підміняють `get_settings` у модулях, `db._engine` через `set_engine`, `claude_agent._query_once` і `Step.run` — не ламай ці точки підміни.

## Контракти написання коду

1. **Мова.** UI, повідомлення помилок (`HTTPException.detail`, `StepInputError`, `ClaudeAgentError.user_message`), коментарі, докстрінги й промпти — українською.
2. **Налаштування.** Лише через `get_settings()` усередині функції (не на рівні модуля). Якщо новий модуль імпортує `get_settings`, додай його в список патчу фікстури `settings` у `tests/conftest.py`.
3. **Сесії БД.** У маршрутах — `Depends(get_session)`. У фонових задачах — власний `with Session(get_engine())`, ORM-об'єкти між сесіями не передавати (лише `id`). Перед довгим `await` закривай сесію (див. `runner._execute`, `run_events`).
4. **Статуси `StepRun`** — лише з `RUN_STATUSES`. `stale` ставить тільки `mark_downstream_stale`. Нічого не запускається автоматично через `stale`.
5. **Фонова робота** — лише через `runner.start_step`/`start_all` (кроки) і `runner.start_images` (зображення). `execute_run` не повинен кидати винятків, кожен вихід завершується `publish_done`.
6. **Події SSE** — через `publish_log(run_id, kind, text)`. Текст екранується там, HTML не збирай вручну деінде.
7. **Claude** — лише через `claude_agent.run_structured`. Не послаблюй `_build_options` (тільки `WebSearch`/`WebFetch`, `setting_sources=[]`, без MCP, `dontAsk`, тимчасовий `cwd`, лише `CLAUDE_CODE_OAUTH_TOKEN`). Нові помилки SDK → `ClaudeAgentError` з українським `user_message` і зібраними `usages`.
8. **Облік витрат.** Кожен виклик Claude, зокрема невдалий, має потрапити в `UsageLog` через `log_claude_usage`; виклик OpenAI з `usage` — через `log_openai_usage`.
9. **Схеми.** Без `minItems`/`maxLength` (див. докстрінг `schemas.py`). Зміна схеми кроку = оновити `tests/fixtures/<step>.json`, `partials/result_<step>.html` і `build_markdown`.
10. **Моделі.** Міграцій немає: зміна таблиць вимагає видалити локальний `data/app.db`. Єдиний виняток — `db._ensure_project_owner_column()` (разове додавання `project.user_id` для БД до авторизації); нових `ALTER` не додавай. Дати — `utcnow()`/UTC, у шаблонах — фільтр `dt`.
11. **Маршрути, що повертають фрагменти для HTMX,** віддають `partials/*` через `templates.TemplateResponse(request, ...)`. Повні сторінки після POST — `RedirectResponse(..., status_code=303)`.
12. **Без нових зовнішніх API** для трендів. OpenAI — лише через `services/openai_images.py` і лише для зображень креативів; ключ `OPENAI_API_KEY` передається клієнту явно, не пишеться в `os.environ`, логи чи `meta_json`. Без `Pillow` (накладання логотипу відкладено).
13. **Авторизація.** Кожен новий маршрут, окрім публічних у `routes/auth.py`, захищається `current_user` (на рівні роутера або параметром). Доступ до проєкту — лише через `get_project_or_404(session, id, user)`, до креативів і запусків — через перевірку власника їхнього проєкту; чужі об'єкти віддають 404. Паролі й токени сесій — лише через `services/auth.py` (у БД — тільки хеші). Редирект після входу — тільки через `safe_next`.
