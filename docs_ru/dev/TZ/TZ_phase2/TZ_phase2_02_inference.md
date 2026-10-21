<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# ТЗ-пакет: фаза 2, заход 2.2 — модуль инференса `inference` (ЧИСТОВИК)

> **Статус: чистовик.** Канон — v26.55 (коммит `8f806a3`); вердикт-концепция — `docs_ru/dev/TZ/TZ_phase2/verdict_feed_and_providers_v3.md`. Первым действием захода — `docs_ru/dev/TZ/CURRENT.toml`: `area = "modules"`, `tz = "TZ_phase2_02_inference"`. Ядро — read-only; что нужно от ядра и оснастки — §6, коротким заходом по вердикту до кода модуля.

> **Не повторяй себя.** Уже есть: снимок ленты без замка — `kernel_get_feed_snapshot_non_atomic`; поиск слота — `kernel_find_message_ascending_atomic(id, MessagePredicate(kind=KIND_EMPTY, meta_key='answer', meta_condition=COND_EQUALS, meta_value=True), SearchOptions(stop_at_start=True))`; дописывание стрима склейкой — `kernel_append_chunk_atomic(..., concatenate=True)`; мета пачкой — `message.meta.set_many(...)`; токены — `kernel_get_messages_tokens_non_atomic` / `kernel_get_chunks_tokens_non_atomic`; маршрутизатор и эффекторы — менеджер мультимодальности; строгий YAML — `kernel/lib/strict_yaml.py`; печать вызова в эталонном синтаксисе — чистая функция ядра (§6 К-1); рендер `{{global.*}}` — `kernel_render_text_async`; деревья — `kernel_parse_assertion_tree_non_atomic` и движок 042; задачи — `ctx.kernel_spawn_task_non_atomic`; пауза — `kernel_is_world_paused_atomic` / `kernel_wait_world_resumed_async`; «загрузка кончилась» — `snapshot_loaded_atomic`; глобальные — `kernel_global_set_atomic` / `kernel_global_get_atomic`; карантин и талоны актов — `QuarantineStore.issue_talon/by_talon/revoke_talon`; настройки модуля — `kernel_get_module_settings_atomic(schema)` / `kernel_update_module_settings_async(changes)`; разметка `#@` и папка `.gui` — канон GUI (арх GUI §8, `060` «Разметка для интерфейса»).

## 0. Что прочитать — строго в этом порядке, целиком

1. Навыки `general-coding`, `modules`, `tools`, `event-handlers`, `acts`, `multimodal-manager`, `serialization` (ничего своего в байты не пишем: запросы провайдерам — JSON как чужой протокол, всё внутреннее — 078).
2. Концепт 060, арх 060, арх 040 §1.2–§1.3; концепт 110 — §1, §2, §3, §4, §6, §11 (с правками свода).
3. Концепт модуля `concept_module_inference.md` (с новыми разделами «Единый внутренний вид ответа», «Повторный рендер», «Провайдер LM Studio») и арх `architecture_module_inference.md` целиком, приложение `appendix_inference_thinking_blocks_policy.md`.
4. Вердикт-концепция `verdict_feed_and_providers_v3.md` целиком — она объясняет «почему» там, где канон говорит «как».
5. Концепт распознавателя разделы «Вызов тула», «Несколько тулов», «Форматы», «Замечания и вопросы» (с правками) — инференс должен понимать, что он читает в мете сообщений-ответов.
6. Концепт 010 §6 (видимая форма чанка), арх 043 (маршрутизатор, токены), арх 042, арх 041 §6а и навык `acts` §3, §8 (тройка `begin/next/finish`, карантин), арх 044 §5а (эталонный синтаксис и чистая печать), арх 090 §6.
7. Реестр 120 — строки `inference.*`, `recognizer.*` (сообщения-ответы), `answer`, `type`, `compress.disable`.
8. Арх GUI §8 «Договор с модулями», справочный блок «Папка `.gui`», `060` «Разметка для интерфейса»; письмо писателя GUI `docs_ru/dev/TZ/TZ_phase2/letters/gui_to_inference.md`.
9. Код ядра: `kernel/activities/manager.py` (`_add`, `_place`, `_write_start_messages`, `kernel_append_chunk_atomic`, `_delete_one`), `kernel/entities/predicates.py`, `kernel/entities/message.py`, `kernel/events/manager.py`, `kernel/acts/` (регистрация, карантин, скоуп), `kernel/multimodal/`, `kernel/snapshots/model.py`, `kernel/tools/` (реестр, `check_name`, печать вызова), `kernel/lib/strict_yaml.py`, `kernel/modules/context.py` (настройки).
10. Заметки `docs_ru/dev/TZ/TZ_phase2/notes.md` — `[inference]`, `[все]`; пакет ресерчей `docs_ru/dev/research/inference/` (четыре файла пакета 19.10).

## 1. Объём захода

### 1.1 Что делаем

1. **Конвейер генерации целиком** (арх справочный §6): гейт синхронных обработчиков, замок «одна генерация на активность» с флагом перепроверки, задача генерации, стрим порциями, гарантия М-5, сторож оборванного стриминга, политика ретрая (повтор у того же с бэкоффом / следующий по цепочке селекторов / оставить с ошибкой; ветка `continuation` — позже), классификация ошибок «не ретраить» (ошибка шаблона, ошибка в теле потока).
2. **Единый внутренний вид ответа** (концепт «Единый внутренний вид ответа»): чанки по полям с `inference.field`; нативный вызов → текст эталонного синтаксиса чистой функцией ядра + `inference.call_id` + `inference.provider_stamp`; рассуждения с `inference.signature`; текстовые вызовы не переписываются.
3. **Сборка запроса целиком** (§7.1–§7.2 с правками): три коллекции по правилам авторства; объявление тулов по YAML права и реестру; `tools_placement` модели; заметка «тул недоступен» в поток; **правило «нативная пара — когда полная, иначе текст»** с детерминированным переформатированием идентификаторов; политика thinking-блоков (вырезать; подписанные — тому же провайдеру и модели; `requires_reasoning_echo`); склейка соседних `user`; `system` посреди ленты по `mid_system`; **рендер, кончающийся ассистентом, не отправляется**; сэмплинг «база + дельта» с дрейфом и снапом; детерминизм байт-в-байт.
4. **Мультимодальность — минимум**: чистая дефолтная политика (текст → как есть; бинарный → заглушка в видимой форме чанка) + системная инструкция «инлайн-данные» с LOD; механизм сборки дополнений `.inference_politics/` без единого дополнения; `open_attachment` через маршрутизатор 043.
5. **Провайдеры**: `ProviderManager` (имена casefold, коллизии → суффикс-число, дефолтный — в глобальной `default_inference_provider`), `Provider` как композиция трёх осей (семейство × диалект, размещение, движок — `None` в этом заходе), `SelectorChain`, `ModelKnowledge` слои (1) ручной оверрайд и (4) консервативный дефолт; таблица диалектов `DialectQuirks` — **данные** (файл модуля `data/dialects.toml`); карточки моделей оверрайда — `[models.<имя>]` в настройках.
6. **Два семейства протокола**: `DUMMY` (без сети: чат-бот 00-х со случайными вызовами тулов из объявленных; сценарный режим; **только для тестов**, в стоковой поставке не числится) и **`OPENAI_CHAT`** с диалектами `lmstudio` (стоковый провайдер `lmstudio`, `http://localhost:1234/v1`, без токена, `tools_placement = system_text`; **единственный провайдер по умолчанию**), `openrouter` (стоковый провайдер `openrouter`, `https://openrouter.ai/api/v1`, бесплатные модели с суффиксом `:free`; выключен, пока не задан токен; не умолчание — его предлагает мастер первого запуска модуля GUI), `openai` и `generic` (любой OpenAI-совместимый сервер). Парсер SSE `OPENAI_CHAT` с потоковой сборкой дельт `tool_calls`.
7. **Акты.** Свои: `inference.generation.begin/next/finish` и `inference.models.list` — тела без замыканий, карантин, токен — секретный аргумент. **Временно чужие — транспорт HTTP-клиента модуля `net`** (вердикт Н1 в редакции архитектора): `net.http_client.request` и `net.http_client.stream.begin/.next/.finish` — имена, аргументы, классы, категории (`network`, `external`) и секретность заголовков строго по `architecture_module_net.md` §10; инференс регистрирует их, пока модуля `net` нет, и снимает, когда он появится (переезд — под теми же именами, потребители не замечают). Транспорт обоих — HTTP/SSE на stdlib (`http.client`, `ssl`) в `acts/http_sse/` (§6 К-3, §8 Н5).
8. **Тулы** (пять): `finish_task`, `open_attachment`, `get_inference_info`, `get_context_length`, `get_generation_stats`.
9. **Публичные функции** (семь по арх §8) + **три функции договора GUI** `gui_activity_settings_get/_setting_get/_settings_set`; **публичные события** (пять, арх §8а); метрики — банк агента с провайдеро-независимой секцией (§9.1), точность `exact/derived/estimated/absent`.
10. **GUI**: `.gui/activity_settings/inference.toml` (шаблон вкладки из письма), разметка `#@` в `settings.toml` (провайдеры — `type = "entities"`, токены — `type = "secret"`, провайдер по умолчанию — `type = "ref"`).
11. **Снимки** — переоценка лент по `snapshot_loaded_atomic`, сброс очередей стрима при вливании. **Пауза** — гейт молчит; очередь-буфер стрима; сторож вычитает паузу.

### 1.2 Что НЕ делаем (фазы 4–5)

Семейства `OPENAI_RESPONSES`, `ANTHROPIC`, `GEMINI`, `BEDROCK`, `COHERE`, `OLLAMA_NATIVE` и их парсеры (классы и таблицы заводятся; семейство — компонент, не `if`); менеджер движков `EngineManager` и `HolderProtocol`; держания `resource_locks`; слои `ModelKnowledge` (2) live discovery и (3) карточная база; upload-API и кеш загрузок; ветка ретрая `continuation`; железные метрики по PID; дополнения политик контент-модулей; модуль-поставщик `net` (либа HTTP временно у инференса, §8 Н1).

## 2. Устройство модуля

### 2.1 Раскладка `modules/inference/`

```
settings.toml, main.py, state.py, schema.py
data/dialects.toml            # DialectQuirks по диалектам (данные, не код)
data/models_default.toml      # слой (4): консервативный дефолт карточки модели
.gui/activity_settings/inference.toml   # вкладка «Инференс» (шаблон из письма GUI, §2.12)
providers/manager.py          # ProviderManager, Provider (три оси), коллизии имён, дефолтный
providers/selection.py        # SelectorChain: строки, JSON-селекторы, деревья 042, кеш по поколению меты
providers/knowledge.py        # ModelKnowledge, ModelInfo, DialectQuirks; слои 1 и 4; загрузка data/*.toml
providers/families/base.py    # ProtocolFamily: сериализация запроса, StreamParser, события порции
providers/families/dummy.py   # DUMMY: генератор ответа без сети + сценарный режим
providers/families/openai_chat.py  # OPENAI_CHAT: сериализатор запроса, парсер SSE, сборка дельт tool_calls
pipeline/gate.py              # гейт и решение синхронных обработчиков (только решение)
pipeline/generation.py        # задача генерации §6.2, ретрай §6.3, стрим, очередь-буфер паузы
pipeline/answer.py            # единый внутренний вид: чанки по полям, печать нативного вызова, мета чанков
pipeline/watchdog.py          # сторож оборванного стриминга (AsyncPeriodicTimer слоя sync/)
build/request.py              # RequestBuilder §7.1–§7.2: коллекции, авторство, tools_placement, хвост-ассистент
build/pairs.py                # «нативная пара — когда полная, иначе текст»: сопоставление и переформатирование id
build/tools_decl.py           # объявление тула по YAML права + реестр (имя, аргументы, виды, проза)
build/sampling.py             # база + дельта, санитайз, дрейф, кламп
build/multimodal.py           # политика по умолчанию, заглушки, системная инструкция «инлайн-данные»
metrics/bank.py               # AgentMetricsBank, Averager (§9)
acts/generation.py            # тела актов begin/next/finish (без замыканий; карантин; диспетчер по семейству)
acts/models.py                # тело models.list
acts/http_sse/                # транспорт тел актов: HTTP/1.1 клиент на http.client + ssl, чтение SSE построчно, таймауты
tools/*.py                    # пять тулов
handlers/feed.py              # добавление/изменение сообщений, рождение агента
handlers/lifecycle.py         # удаление активности, снимок загружен, все модули загружены
public/api.py, public/events.py, public/gui.py   # 7 функций, 5 событий, 3 функции договора GUI
snapshot.py                   # пер-туловая тройка
```

Транспорт `acts/http_sse/` — часть тел актов (линтер: тела актов модуля `modules/<модуль>/acts/**` трогают мир, заход `TZ_tools_lint_module_act_bodies`); импорт `http`/`ssl`/`socket` — только там. Сериализация запроса и разбор событий потока (JSON — чужой протокол) — в `providers/families/` (граница чужого протокола линтера — `modules/inference/providers/`); тела актов возят байты и строки событий, JSON не трогают.

### 2.2 `init` / `unload`

`init` по навыку `modules` §5: `state.reset()` → настройки (dataclass-схема `schema.py`; провайдеры — секции `[providers.<имя>]`; модели — `[models.<имя>]`) → загрузка `data/*.toml` (`tomllib`; битая строка диалекта — ошибка загрузки модуля, не молчание) → `ProviderManager` → акты (§2.6) → публичные функции (семь + три GUI) → тулы → подписки (§2.3) последними. Запись глобальной `default_inference_provider` и старт сторожа — по `all_modules_loaded_atomic` (`init` — подготовка, не работа; глобальная пишется только если её ещё нет — вердикт И12). `unload` (арх §4): сторож стоп → живые генерации — `finish(abort)`, дописать полученное, М-5 → подписки, тулы, функции, акты обратным порядком → `state.reset()`.

Функции состояния модуля: `get_i_state`/`get_p_state` — `None` (всё выводимо из лент); `restore_state` — пусто (переоценка — по событию, §2.9).

### 2.3 Подписки (все синхронные, «только решение — работа задачей»)

| Событие | Зачем | Обработчик |
|---|---|---|
| все `MESSAGE_ADDED_EVENTS` | новое сообщение в агентной ленте | гейт §2.4 → «нужна генерация по всей ленте» |
| все `MESSAGE_CHANGED_EVENTS` | заполнение слота; перещёлкивание М-5 чужих не важно | разбор `feed_changes(payload)`: сообщение с `answer`, у которого теперь ≥ 1 чанк и автор — инструментальная активность → сначала `finish_task` (§2.8), иначе генерация «до следующего пустого» |
| `after_kernel_create_agent_activity_atomic`, `after_kernel_create_agent_room_atomic` | агент родился со стартовыми сообщениями (вердикт И2 (а)) | как добавление: лента не пуста и слотов нет → генерация |
| `before_kernel_delete_activity_atomic` | агент умирает | снять банк метрик, отменить задачу генерации, `finish(abort)` стрима (вердикт И9) |
| `snapshot_loaded_atomic` | после вливания | переоценка всех агентных лент батчем задачей (§2.9) |
| `all_modules_loaded_atomic` (асинхронно) | старт работы | глобальная дефолтного провайдера, сторож |

Заполненный отказ распознавателя (`recognizer.refused=true`, чанков ≥ 1 с рождения) приходит событием **добавления**, не изменения: гейт видит обычное сообщение чужого автора → генерация по всей ленте, как на любую реплику «мира». Специальной ветки нет.

`emits=()` у всех обработчиков: синхронные обработчики сами ничего не меняют — ставят задачу (кадр `task` разрывает стек). Кольцо «ответ генерации → событие → гейт» затухает на правиле «своё добавление» (§2.4 п.4).

### 2.4 Гейт (арх §6.1, по порядку)

1. Активность — агентная (`kind == AGENT`); снос (`kernel_delete_room_long_atomic` в стеке кадров) → выход.
2. Пауза мира → не ставить задачу, взвести «перепроверить после снятия» (§2.10).
3. `inference.disable` — число > 0 в мете активности → выход.
4. **Своё добавление** → выход: автор сообщения — сама агентная активность (вердикт И6 (а)).
5. `inference.token_receiving = true` у сообщения → выход.
6. Слот выше по ленте есть (`kernel_find_message_ascending_atomic`, предикат 0 чанков + `answer=true`) → выход.
7. Замок активности (`ConcurrentDict` «id → (busy, recheck)», `compare_exchange`): занят → `recheck = true`, выход; свободен → `busy = true`, задача генерации с диапазоном.

### 2.5 Задача генерации (арх §6.2 с правками)

1. Селекция провайдера (`SelectorChain`; деревья — здесь, не под замком; `{{global.*}}` в мете — `kernel_render_text_async`). Слитая карточка модели (`ModelInfo`) и диалект (`DialectQuirks`) — на руках у задачи до конца.
2. Снимок диапазона — `kernel_get_feed_snapshot_non_atomic`; сборка §2.7. **Запрос кончается репликой ассистента** → генерация не запускается: `busy=false`, DEBUG `inference.trailing_assistant_skipped`, перепроверка по `recheck` штатно. Иначе — публичное событие `before_send`.
3. `inference.generation.begin` (акт; аргументы — §2.6) → талон стрима; `after_send`.
4. **Первая порция** → `Message((TextChunk(порция, meta={'inference.field': поле}),), author=<агент>)` — автор явно; `kernel_add_message_atomic` с `inference.token_receiving=true` (мета до вставки); `before_receive`.
5. **Цикл `next`** — события порции от парсера семейства, по видам:
   - текст поля `content` / `thinking` → дописывание в хвостовой чанк того же поля `kernel_append_chunk_atomic(..., concatenate=True)`; смена поля — новый чанк с `inference.field`;
   - **завершённый нативный вызов** `(call_id, имя, аргументы)` → текст печатается чистой функцией ядра (§6 К-1; `payload=None`), кладётся отдельным текстовым чанком с метой `inference.field=tool_calls`, `inference.call_id`, `inference.provider_stamp = "<провайдер>/<модель>"`; аргументы — как прислал провайдер, без заглушения секретов (заглушает только распознаватель, §8 Н3); **строка аргументов не разбирается как JSON** (обрезана лимитом, кривой сервер, ошибка модели) → вызов эталоном не печатается: в ленту уходит текстовый чанк `inference.field=content` с текстом вида `имя_тула` + сырая строка аргументов как пришла, WARNING `inference.native_call_unparsed` (провайдер, модель, имя тула; без аргументов) — дальше это обычный кривой текстовый вызов для распознавателя (§8 Н4);
   - подпись рассуждений → `inference.signature` + штамп на чанке `thinking`;
   - бинарная часть — бинарный чанк с подсказкой типа и `inference.field`.
   Счётчик токенов против `inference.max_tokens_per_answer` → `finish(abort)`, пометка усечения.
6. Финал: `finish(completed)` → `message.meta.set_many(...)` — `inference.usage` и `inference.token_receiving=false` **одной операцией меты** (М-5); `after_receive_completed`; дрейф дельт сэмплинга (§7.1а).
7. `busy = false` → `recheck`? → переоценка гейтом по актуальной ленте → новая задача или конец.

Ошибки (§6.3): исключение акта посреди стрима → дописанное остаётся, `inference.interrupted=true` + перещёлкивание одной операцией → `after_receive_interrupted` → политика ретрая. До первой порции — ретрай без следов. **Не ретраятся**: ошибка рендера шаблона (`template_error_is_client`, тело 500 с признаками), событие ошибки в теле потока (`stream_error_in_body`), 4xx кроме 408/429 — WARNING `inference.template_error` / `inference.request_rejected` (тело — первые 192 символа без секретов), `interrupted`, генерации по этому триггеру нет до следующего события ленты.

### 2.6 Акты и семейства

Тело акта видит только аргументы, карантин и внешний мир; конфигурацию провайдера взять неоткуда (вердикт И4) → аргументы `begin`: `family`, `dialect`, `base_url`, `model`, `request` (сериализованный запрос семейства — для сетевых семейств JSON-строка, это чужой протокол), `options` (словарь: `connect_timeout`, `read_timeout`, `streaming`, `chunk_tokens`, `keep_special_tokens`, заголовки диалекта), `token` (секретный, может быть пустым — LM Studio). `begin` открывает поток и кладёт его в карантин, возвращает талон; `next(talon)` → `(события порции, финал-причина|None, usage|None)`; `finish(talon, mode)` закрывает и гасит талон. `models.list(family, dialect, base_url, token)` → список имён моделей (диалект `lmstudio`: `GET /v1/models`; состояние загрузки — `GET /api/v0/models`, если отвечает).

`DUMMY`: без сети; (а) «чат-бот 00-х» — шаблоны ответов, случайный вызов тула из объявленных в запросе (случайность — внутри тела акта, тело и есть граница мира), печатается тем же единым видом как **текстовый** вызов (эталонный YAML в `content`, без `call_id`) — чтобы golden-трассы покрывали текстовую ветку; режим `native_calls=true` в `extra` — те же вызовы приходят как нативные (с `call_id` вида `dummy_<n>`), чтобы покрыть нативную ветку; (б) **сценарный** — ответы по порядку из списка в настройках (ручной smoke). Golden-трассы 110 в тестах — **сценарным режимом DUMMY** (сценарий — файл фикстуры в копии настроек стенда), не затенением: затенять можно только публичные акты ядра (навык `acts` §10), а `inference.generation.*` и `net.http_client.*` — акты модуля (поправка вердикта И11).

`OPENAI_CHAT`: сериализатор — `messages` с `role`/`content`, `tools` (при `tools_placement = field`) в формате функций OpenAI (имя, описание, `parameters` — объект JSON-схемы с полями из реестра: вид `text` → `string`, `chunks` → `string` с описанием «имя вложения, по одному на строку»; ограничения — прозой в описании), `tool_choice` по `tool_choice_mode`, `stream: true`, `stream_options.include_usage` по `stream_usage_optin`, поле `max_tokens` по `max_tokens_field`, сэмплинг по `field_whitelist`. Парсер SSE: `data:` строки, `[DONE]`, дельты `choices[0].delta` — `content`, `reasoning_content`/`reasoning` (по `reasoning_style`), `tool_calls[i]` с накоплением `id`/`function.name`/`function.arguments` по индексу до `finish_reason` (`tool_calls` или `stop`) → завершённые вызовы наружу по порядку индексов; событие `{"error": …}` в теле — терминальная ошибка; комментарии SSE пропускаются по `sse_comment_skip`.

Таблица диалектов (`data/dialects.toml`, стартовые строки): `openai` (`max_tokens_field = "max_completion_tokens"`, `reasoning_style = "openai_effort"`, `stream_usage_optin = true`, `mid_system = "native"`, `merge_consecutive = false`, `tool_result_error_flag = false`, `call_id_format = "call_[A-Za-z0-9]{24}"`), `lmstudio` (`max_tokens_field = "max_tokens"`, `reasoning_style = "none"`, `mid_system = "to_user"`, `merge_consecutive = true`, `template_error_is_client = true`, `stream_error_in_body = true`, `keep_special_tokens = false`, `tool_choice_mode = "none"`), `openrouter` (`max_tokens_field = "max_tokens"`, `sse_comment_skip = true` — OpenRouter шлёт комментарии `: OPENROUTER PROCESSING`, `stream_usage_optin = true`, `mid_system = "native"`, `merge_consecutive = false`, заголовки `HTTP-Referer`/`X-Title` — из `extra`, `stream_error_in_body = true`), `generic` (как `lmstudio`, без предположений о `/api/v0`). Дефолт карточки модели для диалекта `lmstudio`/`generic`: `tools_placement = "system_text"`, `continuation_style = "none"`, окно контекста из `[models.<имя>]` оверрайда либо консервативные 8192.

### 2.7 Сборка запроса (арх §7.1 с правками; порядок проверок строг)

Для каждого сообщения диапазона (до первого незаполненного слота): `inference.hidden` → пропуск; `type=tool` → право: имя из YAML, аргументы и виды из реестра (`kernel_find_tool_atomic`), проза из права; запреты по родословной — публичная функция распознавателя `recognizer_is_tool_allowed` по процедуре 060, распознавателя нет → без фильтра (вердикт И7); тул не найден / текст ошибки → реплика `user` «тул <имя> недоступен» на месте сообщения; `type=tool_names_batch` → краткий блок; `type=system` → `system`; `inference.author_override` → `messages` от указанного (`system` → по `mid_system`); маркер результата тула → **§2.7.1**; иначе автор = агент → `assistant` из чанков по `inference.field` (§2.7.2), другой → `user`. Бинарный чанк → заглушка в видимой форме (`chunk.visible_name`); системная инструкция «инлайн-данные» — в начало `system` (LOD из `roles.lod`, нет — 1.0). Куда объявления: `tools_placement = field` → поле `tools`; `system_text` → блок «Available tools» тем же текстом в конец `system`, поле `tools` не посылается. Соседние `user` → склейка с разделителем `\n\n` при `merge_consecutive`. Детерминизм: один диапазон → байт-в-байт один запрос.

#### 2.7.1 Пары «вызов ↔ результат» (`build/pairs.py`)

Проход по диапазону строит для каждого сообщения-вызова X (есть чанки `inference.field=tool_calls`) множество `call_id` и ищет ниже по диапазону сообщения-ответы с `answer=true` и совпадающим `recognizer.call_id`, непустые. **Пара полная** ⟺ у каждого `call_id` найден результат **и** в X нет текстовых вызовов (признак: распознаватель создал сообщение-ответ без `recognizer.call_id` с `call_index`, ссылающимся на X — то есть под X есть сообщения-ответы без `call_id`). Полная → X структурно: вызовы в `tool_calls` (имя и аргументы разбором эталонного YAML парсером `strict_yaml`; `id` = `inference.call_id` при совпадении `inference.provider_stamp` с текущими провайдером и моделью, иначе переформатирование: `sha1(call_id)` в алфавит и длину `call_id_format` диалекта, DEBUG `inference.call_id_reformatted`); результаты — `role=tool`, `tool_call_id`, голое содержимое; `recognizer.refused` → по `tool_result_error_flag` (в `OPENAI_CHAT` флага нет — текст как есть). Неполная → X текстом (`content` = конкатенация текстов чанков `content` и `tool_calls` в порядке ленты), каждый результат — `user` с префиксом `[результат тула {recognizer.tool} ({recognizer.args})]` (без `args` — без скобок); DEBUG `inference.pair_rendered_as_text` с причиной. Результат без вызова в диапазоне — текстовая ветка.

#### 2.7.2 Реплика ассистента из чанков

`content` → текст; `thinking` → политика (деф. вырезать; подписанный — в поле диалекта только при совпадении штампа; `requires_reasoning_echo` → пустая строка поля во всех прошлых репликах); `tool_calls` → §2.7.1. Хвост диапазона — реплика ассистента → сборщик возвращает признак «хвост-ассистент» (§2.5 п.2).

### 2.8 `finish_task`

Тело (арх §6.6): `answer` дан → эхо-возврат; нет → копия последнего непустого сообщения агента, не слота и не служебного (вердикт И13). Реакция (обработчик изменения): заполнившийся слот, автор которого — активность `finish_task` этого модуля → задачей: агент обычный → `kernel_delete_activity_async(агент)`; корневой комнаты → `kernel_delete_room_long_atomic(room)` (вердикт И3). Генерация после `finish_task` не ставится.

### 2.9 Снимки

`restore_state` — пусто. По `snapshot_loaded_atomic` — задачей: все агентные ленты → заполненный слот без начатой генерации → генерация; заполненный слот `finish_task` → завершение агента; `token_receiving=true` — сторож (срок от времени загрузки). При вливании — очереди стримов сбросить, стримам `finish(abort)`. Пер-туловая тройка: пять тулов — рестарт.

### 2.10 Пауза (арх §8б)

Гейт взводит перепроверку; по снятию — переоценка (`kernel_wait_world_resumed_async` в задаче). Идущая генерация: порции принимаются в очередь-буфер, вставка в ленту ждёт снятия; потолок `[generation].pause_queue_cap_mb` → `finish(abort)` + `interrupted` + оповещение. Сторож меряет рабочими часами `sys.time.work` + фора после снятия.

### 2.11 Процессы и контейнеры

Агент дочерней комнаты живёт в дочернем процессе; его генерацию делает инференс того процесса со своим `settings.toml`. У родителя агента нет — оболочка комнаты; гейт отсекает. Глобальная `default_inference_provider` — писать, только если её ещё нет (вердикт И12 (а)).

### 2.12 Договор с GUI (`public/gui.py`, `.gui/activity_settings/inference.toml`)

Шаблон вкладки — из письма писателя GUI §1.2 как есть (секции `model`, `limits`, `sampling`, `sampling.dry`, `bias`; тексты ru/en; слайдеры только там, где `min`+`max`). Три функции, класс async, регистрация обычная:

- `gui_activity_settings_get(activity_id, tab, context) → {путь: Setting}`; `gui_activity_setting_get(activity_id, tab, key, context) → Setting`; `gui_activity_settings_set(activity_id, tab, changes, reset, context) → {путь: None | текст ошибки}`. `tab` ≠ `inference` → диагностируемая ошибка.
- Соответствие путей и меты — таблица письма §2.2: `model.provider` ← `inference.provider` (**только чтение**, `options` — имена провайдеров с `advertise`; `note` «Провайдер и модель живого агента не меняются — они задаются при создании»; вердикт по вопросу 1 письма — (а)); `model.target_model` ← `inference.target_model` (только чтение); `model.economy_level` (только чтение); `limits.max_tokens_per_answer`, `sampling.<параметр>`, `sampling.dry.<поле>` ← `inference.sampling.dry_<поле>`, `bias.mode` ← `inference.logit_bias_mode`, `bias.logit_bias` — правятся; `sampling.drift` — строка дельт, только чтение.
- `value` у сэмплинга — **база агента** (мета), не эффективное с дельтой; `source` = `own` при мете, иначе `base` с `base` — значение провайдера; значение с `{{global.*}}` → `value` после подстановки + `readonly` + `note` «Значение задано через глобальную переменную …».
- `set`: `changes` → `message.meta`-аналог для активности пачкой (`activity.meta.set_many`), проверка диапазонов по карточке/диалекту (параметр не поддержан диалектом → текст ошибки на `context["language"]`); `reset` → удаление ключей; частично принятая пачка — норма; тексты ошибок — из `.gui/texts.toml` (ключи `inference.*`, ru/en).
- **Правки применяются со следующей генерации**: идущий стрим не трогается (параметры сэмплинга пост-форвардные — кеши не страдают). Любая правка, затрагивающая провайдера или модель (сейчас таких нет — поля только для чтения; появятся — правило уже стоит), при `busy=true` у активности отклоняется ответом «Идёт генерация, дождитесь её окончания» + INFO `inference.provider_switch_refused`.
- Разметка `settings.toml`: `#@ type = "entities"` у `[providers]` с `template.family/dialect/base_url/token(secret)/placement`, `#@ type = "ref"` у провайдера по умолчанию, `#@ default` у каждого ключа, `min`+`max` только у баз сэмплинга.

## 3. Мета модуля (арх §15 с правками; области — вердикт И5: все три полулокальные)

Пишет: на сообщении-ответе — `inference.token_receiving`, `inference.interrupted`, `inference.usage`; на чанках — `inference.field`, `inference.call_id`, `inference.signature`, `inference.provider_stamp`; на активности — `inference.economy_level` (запечатление при первой генерации, если ключа нет), `inference.sampling.*_delta` (дрейф и удаление по снапу), по договору GUI — `inference.sampling.*`, `inference.max_tokens_per_answer`, `inference.logit_bias(_mode)`. Читает: `inference.provider`, `inference.target_model`, `inference.disable`, `inference.hidden`, `inference.author_override`, `inference.max_tokens_per_answer`, `inference.sampling.*`, `inference.logit_bias(_mode)`, `roles.lod`, `answer`, `type`, `recognizer.tool`, `recognizer.args`, `recognizer.call_index`, `recognizer.call_id`, `recognizer.refused`.

## 4. Настройки

- `[providers.<имя>]`: `family`, `dialect`, `placement` (`cloud` | `local`), `base_url`, `token` (секрет; пусто — без заголовка авторизации), `models` (список имён или `"*"`), `default_model`, `limits`, `streaming`, `advertise`, `economy`, `sampling.*` (базы), `extra` (словарь семейства: у `DUMMY` — `mode`, `script`, `native_calls`; у `OPENAI_CHAT` — дополнительные заголовки, `organization`).
- `[providers]` → `default = "lmstudio"` (**стоковая поставка**, вердикт Н2 «LM Studio или ничего»: `[providers.lmstudio]` — `family = "OPENAI_CHAT"`, `dialect = "lmstudio"`, `placement = "local"`, `base_url = "http://localhost:1234/v1"`, `models = "*"`, `default_model = ""` — пусто означает «та единственная, что загружена»; `[providers.openrouter]` — `family = "OPENAI_CHAT"`, `dialect = "openrouter"`, `placement = "cloud"`, `base_url = "https://openrouter.ai/api/v1"`, `token = ""`, `enabled = false`, `models = ["*:free"]`). Провайдера `dummy` в стоковом `settings.toml` нет. Стенд копирует модуль и дописывает в копию `[providers.dummy]` с `default = "dummy"` (приём `tests/stand/basic_tools/_support.py::module_set`). Провайдер с `enabled = false` или без обязательного токена селекцией не выбирается и в `advertise` не попадает.
- `[models.<имя>]` — слой (1) оверрайда карточки: `context_window`, `max_output`, `tools_placement`, `continuation_style`, `modalities`, лимиты.
- `[generation]`: `chunk_tokens = 9`, `connect_timeout_sec = 19`, `read_timeout_sec = 95`, `watchdog_timeout_sec = 92`, `watchdog_period_sec = 5`, `pause_queue_cap_mb = 92`, `watchdog_pause_grace_sec = 19`, `retry_max = 5`, `retry_backoff_sec = 1.9`, `retry_policy` (`same` | `chain` | `leave`), `half_answer_on_retry` (`keep` | `drop`), `cancel_powerless_policy`.
- `[sampling]`: `delta_decay = 0.8`, `delta_snap = 0.05` (канон §7.1а).
- `[thinking]`: `history = "drop"` (единственный режим этого захода; `signed_echo_same_provider = true`).
- `[multimodal.policy]`: `extensible = true`, `max_passes = 4`.
- `[metrics]`: `averager_count = 128`, `economy_default_cloud = 1`, `economy_default_local = 0`.
- `[tool_timeouts]` — пять тулов (строки в `APPENDIX_tool_timeouts`: проверить наличие, дописать).

## 5. Ракурсы

- **Замки.** Синхронные обработчики: только атомарные чтения, `compare_exchange`, постановка задачи. Задача генерации: вне замка; мутации ленты — одиночные атомарные операции.
- **Гонки.** Две генерации одной ленты невозможны (замок + `recheck`). Добавление посреди генерации → догоняющая. Агент удалён посреди стрима — отмена задачи на «перед удалением». Правка меты через GUI посреди стрима — читается следующей задачей; идущая не перечитывает.
- **Длинные ленты.** Поиск слота — полный проход задом наперёд под замком на каждое добавление без слота; замер на стенде (лента 10⁴), затем — счётчик незаполненных слотов в состоянии модуля, если дорого (вердикт И14).
- **Тысячи агентов.** Одна задача на активную генерацию; простаивающий агент стоит ноль.
- **Сеть.** Все таймауты из настроек; вечного `recv` нет: либа читает квантами с проверкой дедлайна и отмены (талон погашен → закрыть сокет). Один открытый сокет на стрим; пул соединений — у поставщика `net` потом.
- **Снимки, пауза, процессы** — §2.9–§2.11. **Выгрузка** — М-5 и при выгрузке.

## 6. Что нужно от ядра и оснастки (короткие заходы до кода модуля, по вердикту)

- **К-1, К-2 — сделаны** (заход `TZ_kernel_v26_55_tool_call`, отчёт `kernel_v26_55_tool_call_report.md`): `kernel_format_tool_call_non_atomic(tool_name, arguments, *, payload=None) → str` (дверь контекста — есть; секреты не заглушает) и потолок имени тула и алиаса 64.
- **К-3 — сделан** (заход `TZ_tools_lint_module_act_bodies`): тела актов модуля под `acts/` выходят в мир, остальные правила модуля действуют.
- Остальное ядро даёт: склейка стрима, предикаты слота, токены, маршрутизатор, события снимков и рождения агента, двери паузы, `strict_yaml`.

## 7. Проверки до кода

### 7.1 Пробы на живом LM Studio (руками, протокол — в отчёт захода)

1. `GET /v1/models` и `/api/v0/models` — формат ответа, признак загруженной модели.
2. Стрим `POST /v1/chat/completions` с `stream: true`: формат дельт, `finish_reason`, приходит ли `usage`, есть ли комментарии SSE.
3. Тулы **текстом в `system`** (без поля `tools`): вывод сырой и полный, спецтокены (`<tool_call>`) видны в `content`?
4. Тулы в поле `tools`: что LM Studio делает с вызовом (структура в `tool_calls`? молча выкидывает?) — подтверждение дефолта `system_text`.
5. История с репликой `assistant`, содержащей `<tool_call>…</tool_call>` в `content`, — запрос проходит?
6. Хвост-ассистент: продолжает или ошибка.
7. `system` посреди `messages` и два `user` подряд — 400/500 или терпит (для `mid_system`/`merge_consecutive` строки `lmstudio`).
8. Ошибка шаблона — код и тело (для `template_error_is_client`).

### 7.2 Contract-тесты и стенд (`tests/stand/inference/`, `tests/contract/modules/inference/`) — до кода

Стенд: живое ядро + `inference` (копия с `default = "dummy"`) + провайдер `dummy` в сценарном режиме (сценарий — фикстура стенда). Тишина WARNING+ по умолчанию. Сети в тестах нет: парсер SSE и либа проверяются на записанных байтах (фикстуры `tests/contract/modules/inference/fixtures/*.sse` — записать при пробах 7.1), либа — на локальном сокете-заглушке в тесте (тест — не код системы, ему `socket` можно).

- **Гейт:** не агент / `inference.disable > 0` / своё добавление / `token_receiving=true` / слот выше — нет генерации; добавление без слота — одна генерация по всей ленте; **заполненный отказ распознавателя** (вставлен тестом с `answer`, `recognizer.refused`, чанк текста) — генерация есть.
- **Замок:** два заполнения слотов подряд — две генерации последовательно; пачка эскалаций — одна догоняющая.
- **Стрим и М-5:** сообщение создаётся первой порцией; порции склеиваются по полям; смена поля — новый чанк с `inference.field`; финал — `usage` и `token_receiving=false` одной операцией; обрыв — `interrupted`; сторож; пауза не съедает срок.
- **Единый внутренний вид:** сценарий DUMMY с `native_calls=true` → чанк `tool_calls` с текстом эталонного синтаксиса (байт-в-байт с печатью ядра), `inference.call_id`, `inference.provider_stamp`; текстовый вызов (DUMMY без `native_calls`) — не переписан; рассуждения — чанк `thinking` с подписью; не-JSON аргументы — чанк `content` + WARNING.
- **Сборка (golden):** лента → коллекции байт-в-байт: порядок, авторство, `hidden`, `system`, `author_override`, `mid_system` обе ветки, склейка `user`, заглушки бинарных чанков; **`tools_placement`** обе ветки; объявление тула из права + реестра (аргументы `text`/`chunks`, проза ограничений); «тул недоступен» — репликой `user`, не в `system`; повтор — те же байты.
- **Пары (golden, диалект `openai` и `lmstudio`):** полная пара → `tool_calls` + `role=tool` с тем же `id`; штамп другого провайдера → переформатированный `id` детерминирован (два прогона — один `id`); отказ → текст как есть (флага у OpenAI нет); неполная (нет результата / текстовый вызов / смешанное сообщение / результат без вызова) → текстом с префиксом; слот незаполнен → диапазон обрезан перед ним.
- **Хвост-ассистент:** триггер — `type=system` → генерации нет, DEBUG, `busy=false`; следующий `user` — генерация.
- **Thinking:** вырезан; `requires_reasoning_echo` → пустые поля во всех репликах ассистента; подписанный блок — вернулся только при совпадении штампа.
- **Сэмплинг:** база + дельта, кламп, дрейф и снап после генерации, санитайз NaN → WARNING; `field_whitelist` → `inference.sampling_param_dropped` однократно.
- **Парсер `OPENAI_CHAT`** на фикстурах: дельты, сборка `tool_calls` по индексам, `[DONE]`, `usage`, `{"error":…}` в теле → терминальная ошибка; комментарии SSE.
- **Ошибки:** 500 с телом ошибки шаблона → без ретрая + WARNING; 429 → ретрай с бэкоффом; соединение отказано (LM Studio не запущен) → `interrupted`, ERROR `inference.provider_unreachable` один раз на серию с текстом «инференс не настроен: запустите LM Studio или выберите провайдера», без паники и **без подмены другим провайдером**.
- **Битые аргументы нативного вызова:** фикстура SSE с обрезанной строкой `arguments` → чанк `content` (имя + сырая строка), WARNING `inference.native_call_unparsed`, чанка `tool_calls` нет.
- **Стоковая поставка:** стоковый `settings.toml` грузится; провайдера `dummy` нет; `openrouter` без токена не выбирается селекцией и не рекламируется; умолчание — `lmstudio`.
- **Агент со стартовыми сообщениями** — генерация есть. **`finish_task`** — обе ветки; корневой агент — комната снесена. **Удаление агента посреди стрима** — задача отменена, стрим закрыт, ни одного ERROR. **Снимок** посреди генерации → загрузка → сторож доводит, переоценка ставит генерацию. **Пауза** — гейт молчит; порции копятся; долились; потолок.
- **GUI:** `get` отдаёт все пути шаблона типами шаблона; `model.*` только чтение с `note` на языке `context`; `set` сэмплинга → мета агента, `get` → `source: own`; `reset` → `source: base`; `set` вне диапазона → текст ошибки; `set` во время `busy` для сэмплинга — принят, применился следующей генерацией (проверка сборкой); шаблон `.gui` разбирается, тексты ru/en на месте.
- **Публичные функции** — классы совпадают с декларацией; **события** — пять в своих точках, исключение подписчика изолировано.
- **Процессная комната:** агент ребёнка генерирует в ребёнке (медленный слой).
- **Golden 110 §2, §6** — в заходе распознавателя; здесь — инференсная половина на лентах с вручную вставленными сообщениями-ответами (слот; заполненный слот с `recognizer.call_id`; отказ).

## 8. Вердикты по вопросам черновика и новые вопросы

**Принято (И1–И14 черновика):** И1 — полная форма + `DUMMY` + `OPENAI_CHAT` (LM Studio, OpenAI, generic) при условии К-3; И2 — (а) слушать рождение агента; И3 — корневой агент → снос комнаты; И4 — конфигурация аргументами `begin`; И5 — три ключа полулокальные; И6 — (а) своё = автор сообщения агент; И7 — публичная функция распознавателя по процедуре; И8 — **закрыт правилом «нативная пара — когда полная, иначе текст»** (ресерч подтвердил: нативная роль результата без пары — отказ у всех семейств; с парой — штатно); И9 — отмена задачи на «перед удалением»; И10 — «заполнился» = `answer` + ≥ 1 чанк + автор инструментальная активность; И11 — golden затенением актов; И12 — (а) писать глобальную, если нет; И13 — последнее непустое сообщение агента не слот и не служебное; И14 — сначала по канону + замер.

**Новые:**

**Н1. Сеть без модуля `net`.** **Вердикт: (а).** *Что это:* модуль инференса должен ходить по HTTP к LM Studio, но каноном сеть отдана будущему модулю-поставщику `net`, которого нет, а линтер запрещает `socket`/`http` во всём коде модулей (исключение есть только у тел встроенных актов ядра). *Варианты:* (а) К-3: тела актов модулей (`modules/<м>/acts/`) получают право выхода в мир как встроенные акты ядра, либа транспорта лежит внутри `acts/`; при появлении `net` инференс переходит на `net.session.*`, тела актов не меняются по форме; (б) сначала написать модуль `net` (акты `net.session.open/request/stream/close`) — отдельный заход перед 2.2; (в) инференс как `unsafe_*` модуль — линтер молчит. *Рекомендую (а):* это закрывает дыру линтера, которая всё равно обнаружится у любого модуля с актами (файлы, сеть, процессы), и не откладывает подключение LM Studio; (в) — подмена смысла «небезопасный».

**Н2. Провайдер по умолчанию в стоковой поставке — `lmstudio`.** *Проблема:* без запущенного LM Studio первая же генерация упрётся в «соединение отказано». *Варианты:* (а) `lmstudio` по умолчанию, при недоступности — честная ошибка в ленту (`interrupted`) + ERROR с подсказкой «запустите LM Studio или смените провайдера»; (б) `dummy` по умолчанию, LM Studio — второй строкой; (в) автоопределение при старте (`models.list` при `all_modules_loaded`: отвечает → `lmstudio`, нет → `dummy`) с INFO. **Вердикт архитектора:** `dummy` по умолчанию **никогда** — пользователь, получивший заглушку, решит, что система тупая, и закроет её. Умолчание — «LM Studio или ничего»: стоковый `lmstudio`; не отвечает — честная ошибка «инференс не настроен» (оповещение и `interrupted` у ответа), подмены нет. Выбор провайдера по-настоящему — забота модуля GUI: мастер первого запуска «выберите провайдера: локальный / облачный / бесплатный облачный» управляет настройками инференса через его функции; бесплатный вариант — OpenRouter (модели `:free`, «хоть что-то, что заработает»), поэтому он есть в стоковой поставке выключенным. Позже рядом встанут модули скачивания локальных моделей и движка. Заметка для сессии GUI — в отчёт захода.

**Н3. Секреты в нативном вызове. Вердикт:** инференс при печати нативного вызова в ленту секреты **не** заглушает — заглушает только распознаватель, сразу после детекта, атомарно, до проверки прав (канон «Секретные аргументы тулов»); он же забирает настоящие значения для тела тула. Заглушай инференс раньше — тул получил бы заглушку вместо секрета. Окно открытого секрета — то же, что у текстового вызова (до конца стрима; распознаватель сообщение под `token_receiving=true` не читает). Текст заглушки — понятный модели (правка канона распознавателя): «<здесь были валидные данные, но они скрыты из истории переписки, так как секретные>» с вариативностью по шаблону; повторно подставлять заглушку как значение модели незачем, и текст это прямо говорит.

**Н4. Нативный вызов с неразбираемыми аргументами. Вердикт:** в ленту — текстовым чанком `inference.field=content` (имя + сырая строка аргументов) + WARNING; распознаватель разбирает это как кривой текстовый вызов со штрафом и замечанием. Метка `tool_calls` остаётся обещанием «здесь эталонный синтаксис» со стороны инференса. Распознавателю это обещание **не опора**: он ждёт косяка в любом месте, где генерируется вызов, — в любом поле, под любой меткой, хоть в поле `tools_call` с XML внутри (правка канона распознавателя).

**Н5. Кто ходит в сеть при генерации: свои акты инференса или акты `net`.** *Что это:* канон инференса (арх §8.1) держит генерацию за своими актами `inference.generation.*` — их видят модуль безопасности и бюджеты по категории `inference`, — а их тела сами ходят в сеть через общую либу, потому что акт не может звать акт. Теперь в модуле появляются и акты `net.http_client.*`. *Варианты:* (а) генерация остаётся своими актами, их тела и тела `net.http_client.*` стоят на одном транспорте `acts/http_sse/`; при переезде `net` получает свою копию транспорта, у инференса остаётся своя; акты `net.http_client.*` инференсу при этом не нужны, он регистрирует их только как временный поставщик для других; (б) актов `inference.generation.*` нет, задача генерации зовёт `net.http_client.stream.*` сама, разбор SSE — в коде модуля; при переезде у инференса не меняется ничего, но пропадает категория `inference` на сетевом шаге и ломается канон §8.1. *Рекомендую (а):* канон §8.1 не трогается, надзор по категории `inference` остаётся, переезд `net` — чистое снятие регистрации.

**Вердикт: (а) пока.** TODO на будущее: когда появится модуль `net`, рассмотреть переезд генерации на общие акты `net.http_client.stream.*` вместо собственной копии транспорта в телах `inference.generation.*` (вариант (б)) — с решением, как сохранить надзор по категории `inference`.

## 9. Где ТЗ отступает от канона / что нашёл в каноне

- Арх §16 — событие `before_activity_deleted`: в коде `before_kernel_delete_activity_atomic`.
- Арх §8.1 «поверх сессионной библиотеки поставщика `net`» — поставщика нет (Н1); правка в своде §5.8.
- Арх §6.2 шаг 5 «замена хвостового чанка» — в ядре это склейка `kernel_append_chunk_atomic(concatenate=True)`.
- Арх §4 `init` пишет глобальную — по навыку `modules` §5 п.13 работа в системе по «все модули загружены».
- 110 §2 шаг 2 «Первым сообщением в ленту T кладёт аргументы (`type=tool_args`)» против арх 020 / концепта распознавателя «первое сообщение пишет ядро» — расхождение существующее, инференса не касается; отметить канонической сессии.
- Линтер: области «тела актов модулей» не было — закрыто заходом К-3.
- Имена сетевых актов в каноне расходятся (вопрос канонической сессии; в v26.55 не закрыт): каталог `architecture_041_builtin_acts.md` §`net` — `net.session.open/close`, `net.session.request`, `net.session.stream.begin/next/finish`; арх модуля `net` §10 — `net.http_client.request`, `net.http_client.stream.begin/next/finish`. ТЗ берёт имена арх модуля `net` (документ поставщика, новее). Вопрос канонической сессии — какой документ правится.
- Арх инференса §8.1 и вердикт И11 подразумевали мок затенением актов модуля — каноном 041 §10 это невозможно (затеняются только публичные акты ядра).

## 10. Аттракторы

- **Автор ответа «сам поставится»** → у задачи модуля нет активности в кадре; автор — агент, явно.
- **Перещёлкнуть `token_receiving`, потом дописать `usage`** → одной операцией меты; после перещёлкивания — ничего.
- **Хранить `tool_calls` провайдера «как пришло»** (JSON в чанке) → единый вид: эталонный YAML + мета чанка. Хранить сырой JSON запрещено каноном.
- **Переписать кривой текстовый вызов в ровный** → нет: слова модели неприкосновенны.
- **Рендерить нативно «если провайдер тот же»** → критерий один: пара полная. Провайдер влияет только на `id` и подписи.
- **Вести «реестр вызовов» в состоянии модуля** → всё из ленты по `recognizer.call_id`; состояния нет.
- **Класть замечание / «тул недоступен» в `system`** → поток, не голова.
- **Отправить запрос, кончающийся ассистентом, «а вдруг ответит»** → не отправлять.
- **Переименовать тул под провайдера** → нет; длину держит гейт ядра.
- **Генерация в синхронном обработчике** → только решение и задача.
- **`if chunk.type_hint == 'image/png'`** → политика и маршрутизатор; дефолт знает только текст.
- **Пересортировать тулы «для красоты»** → кеш-инвариант: порядок ленты.
- **Конфиг провайдера из тела акта через модуль** → только аргументы.
- **`try/except Exception` вокруг генерации** → ретрай — по конкретным ошибкам акта и классам ответа, остальное — пусть падает.
- **Своя обёртка SSE на `asyncio.open_connection`** → тело акта, либа на stdlib с квантами и дедлайнами; голого ожидания нет.
- **Менять провайдера агенту из GUI «раз пользователь просит»** → только чтение; при `busy` — «идёт генерация».
- **«Инференс недоступен — подставим дамми, чтобы хоть что-то отвечало»** → никогда: честная ошибка «инференс не настроен».
- **Заглушить секреты в нативном вызове «заодно», раз инференс его печатает** → нет: заглушает только распознаватель, иначе тул получит заглушку.

## 11. Чеклист

1. Пять тулов, семь + три публичных функции, пять событий, четыре акта — по таблицам арх; сверено с §8 вердиктами.
2. М-5 — тестом на каждом пути (финал, обрыв, сторож, выгрузка, усечение, отмена при удалении).
3. Единый внутренний вид — golden байт-в-байт с печатью ядра; ни одного сырого JSON провайдера в ленте.
4. Правило пар — golden на обоих диалектах и всех четырёх причинах текстовой ветки.
5. Ни одного знания о формате прав сверх канона 7.1 (`type=tool` → YAML имя + реестр) и о типах контента в коде модуля.
6. Тела актов без замыканий; токен — секретный аргумент; `socket`/`http` только в `acts/`.
7. `.gui` шаблон разбирается, тексты ru/en, `get`/`set`/`reset` по письму; провайдер и модель — только чтение.
8. Строки `APPENDIX_tool_timeouts` для пяти тулов.
9. Стенд §7.2 зелёный, тишина; пробы §7.1 — протокол в отчёте.
10. Отчёт по `general-coding` §11; правки канона — списком в чат.

## 12. Порядок работ

1. ~~К-1, К-2, К-3~~ — сделаны; маркер — `modules` / `TZ_phase2_02_inference`.
2. Пробы §7.1 на LM Studio, фикстуры SSE в репозиторий.
3. Стенд и contract-тесты §7.2 — красные.
4. Код: `schema`/`settings`/`data` → `providers` → `providers/families/dummy` → `pipeline` → `build` → `providers/families/openai_chat` + `acts` (с `acts/http_sse`) → `tools` → `public` (включая GUI) → `handlers` → `snapshot`.
5. Строка TODO в `notes.md` (`[inference] [todo]`): переезд на общие акты `net` (Н5). Прогон, линтер, SPDX, реестры, сторож; навыки (`modules`, `acts`, новый `inference` при надобности — по слову); отчёт; пуш в рабочую ветку; main — по слову.
