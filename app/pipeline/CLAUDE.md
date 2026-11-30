# app/pipeline — кроки ланцюга

## Опис

Пакет описує кроки ланцюга **brief → trends → audience → strategy → content_plan → creatives**. Кожен крок — це клас-дескриптор: що він бере на вхід, яке завдання ставить Claude, яку схему чекає на виході й як донормовує результат. Сам виклик Claude, запис у БД, SSE і запуск у фоні — **не тут** (див. `app/services/`).

## Файли та бізнес-логіка

| Файл | Що робить |
|---|---|
| `__init__.py` | Реєстр `STEPS: dict[str, Step]` — по одному екземпляру кожного кроку, ключ — `Step.name`. Реекспортує `STEP_TITLES`, `Step`. |
| `base.py` | Уся спільна логіка: граф залежностей, вибір входу, каскад «застарілості», базовий клас `Step`. |
| `brief.py` | `BriefStep` (крок 0) — витягує `BriefDraft` (бриф + до 5 питань) з `raw_input`. |
| `trends.py` | `TrendsStep` — 5–10 трендів ніші з реальними URL і датами. `research = True`. |
| `audience.py` | `AudienceStep` — сегменти, 3–5 персон з JTBD, тренди ЦА. `research = True`. |
| `strategy.py` | `StrategyStep` — позиціонування, меседжі на персону, канали, 3–6 рубрик, тон, 3–6 KPI. |
| `content_plan.py` | `ContentPlanStep` — план на 14 днів лише з каналами й рубриками зі стратегії. |
| `creatives.py` | `CreativesStep` — промпти зображень для позицій плану з `needs_creative=true`. |

### `base.py` детально

- **`DEPENDENCIES`** — DAG «крок → кроки, чиї результати він бере на вхід». `content_plan` навмисно **не** бере `trends`, а `creatives` — `trends` і `brief` у явному вигляді (бриф додається завжди через `build_input`).
- **`PIPELINE_ORDER`** — порядок для «Запустити все» і для карток на сторінці проєкту. `brief` сюди не входить.
- **`USABLE_STATUSES = ("done", "stale")`** — застарілий результат усе ще придатний як вхід.
- **`downstream_steps(step)`** — транзитивні залежні кроки в порядку `PIPELINE_ORDER`.
- **`latest_run` / `latest_usable_run` / `latest_output`** — вибір останнього запуску за `StepRun.id desc` (не за часом). Використовуються також у `routes/` та експорті.
- **`mark_downstream_stale(session, project_id, step)`** — переводить `done → stale` у всіх залежних кроках; `failed`/`running` не чіпає. **Не комітить** — це робить викликач. Повертає список зачеплених кроків.
- **`Step`**:
  - `depends_on` → `DEPENDENCIES[name]`.
  - `system_prompt` → читає `app/prompts/<name>.md` **при кожному виклику** (правки промпту підхоплюються без перезапуску).
  - `max_turns(settings)` → `claude_max_turns_research`, якщо `research`, інакше `claude_max_turns_simple`.
  - `build_input(project, session)` → `{"brief": ..., <dep>: <останній придатний output>}`; кидає `StepInputError` з українським текстом, якщо бриф не підтверджено або немає результату залежності.
  - `build_prompt(input)` → «Сьогодні: …» + `ЗАВДАННЯ` (`task`) + `ВХІДНІ ДАНІ` (JSON). JSON Schema дописує вже `run_structured`.
  - `run(input, on_event)` → `claude_agent.run_structured(...)`; повертає `AgentResult`. Саме цей метод підміняють у тестах.
  - `postprocess(output, input)` → гачок для детермінованої донормовки (за замовчуванням повертає як є).
- **`STEP_TITLES`** — українські назви для повідомлень і UI.

### Особливості окремих кроків

- **`BriefStep`** перевизначає `build_input` → лише `{"raw_input": ...}` (без DAG). Другий прохід отримує `answers` через `extra_input` раннера; `postprocess` тоді примусово обнуляє `questions` (один раунд уточнень). `task` — `property`, а не атрибут.
- **`CreativesStep.postprocess`** відкидає промпти для позицій, яким не потрібен креатив. Якщо в плані немає жодної позиції з `needs_creative`, фільтр не застосовується.

## Залежності

- **Імпортує:** `app.config` (`Settings`, `get_settings`), `app.models` (`Project`, `StepRun`), `app.schemas` (вихідні схеми), `app.services.claude_agent` (`run_structured`, `AgentResult`, `ProgressCallback`).
- **Читає файли:** `app/prompts/<step>.md`.
- **Його використовують:**
  - `app/services/runner.py` — `STEPS`, `PIPELINE_ORDER`, `StepInputError`, `mark_downstream_stale`.
  - `app/routes/steps.py` — `DEPENDENCIES`, `PIPELINE_ORDER`.
  - `app/routes/projects.py` — `latest_run`, `mark_downstream_stale`.
  - `app/routes/creatives.py` і `export.py` — `latest_output`, `latest_usable_run`.
  - `tests/test_pipeline.py`, `test_schemas.py`, `test_runner.py`, `conftest.mock_step_run`.
- `pipeline` **не** імпортує `runner` чи `routes`: залежність лише в один бік.

## Контракти написання коду

1. **Новий крок** = `Step`-підклас з `name`, `title`, `output_schema`, `research`, `task`, плюс `app/prompts/<name>.md`, плюс записи в `DEPENDENCIES`, `PIPELINE_ORDER`, `STEP_TITLES` і `STEPS` (`__init__.py`). Повний перелік поза пакетом (шаблон, експорт, фікстура) — у кореневому `CLAUDE.md`.
2. **`name` = ключ** у `DEPENDENCIES`/`STEP_TITLES` = ім'я файлу промпту = ім'я фікстури `tests/fixtures/<name>.json` = ім'я `partials/result_<name>.html`. Розбіжність ламає крок під час виконання, а не під час імпорту.
3. **`title` дублюється** в класі й у `STEP_TITLES` — тримай їх однаковими. Константа `models.STEP_NAMES` ніде не використовується. При додаванні кроку онови її для узгодженості.
4. **`task` — коротке завдання українською з посиланням на ключі входу** (`strategy.channels`, `audience.personas` тощо). Методика, вимоги до якості й формату живуть у `app/prompts/<name>.md`, а не в `task`.
5. **Схеми виходу без `minItems`/`maxLength`/`min_length`**: їхня JSON Schema йде в `output_format` Claude. Кількісні обмеження задаються в тексті завдання/промпту і за потреби обрізаються `field_validator` у `app/schemas.py` або в `postprocess`.
6. **`postprocess` — чиста функція** від `(output, input_data)`: без БД, мережі й побічних ефектів. Мутувати й повертати `output` можна.
7. **Помилки входу** — лише `StepInputError` з повідомленням українською для користувача. Не кидай інші винятки з `build_input`: раннер перетворює `StepInputError` на `failed` без виклику Claude.
8. **Не викликай Claude напряму** (SDK, `query`) — лише через `claude_agent.run_structured`, щоб зберегти обмеження інструментів, ретрай і облік витрат.
9. **`mark_downstream_stale` не комітить** — сесію комітить той, хто викликав.
10. Зміни DAG перевір тестом `test_downstream_is_transitive` у `tests/test_pipeline.py`.
