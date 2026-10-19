<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# ТЗ-пакет: фаза 2, заход 2.6 — модуль базовых тулов `basic_tools` (ЧИСТОВИК, вторая редакция)

> **Статус: чистовик под канон от 17.10** (концепт v20.2 с близнецами `_interroom` и `send_to_all`; арх модуля
> синхронизирована архитектором; арх 040 §3 — ожидаемое поколение). Две части: **I — ядро** (I.1 сделано; I.2 — по
> вердиктам §7), **II — модуль**. Код модуля — после вердиктов §7; тесты — до кода.

> Порядок работы фазы 2: пересылка сделана (2.4); дальше `basic_tools` → `inference` → `recognizer` → `roles`. Маркер
> `docs_ru/dev/TZ/CURRENT.toml`: для части I — `area = "kernel"`, для части II — `area = "modules"`; `tz =
> "TZ_phase2_06_basic_tools"`.

> **Не повторяй себя.** Для этого захода уже есть: живая активность тела — `ctx.kernel_get_current_activity_atomic()`
> (`ToolActivity`: `id`, `emitter_id`, `room_id`, `lineage`, `arguments`, `tool_name`, `tool_owner`); пачка «все или ни
> одного» — `kernel_add_multi_messages_atomic`; поиск последнего непустого — `kernel_find_message_ascending_atomic` с
> `MessagePredicate(kind=KIND_NON_EMPTY)` и `SearchOptions(stop_at_start=True, snapshot=True)`; ближайший живой предок
> — `kernel_find_live_emitter_atomic`; дети — `kernel_get_child_activities_atomic`; весь реестр снимком —
> `kernel_get_all_activities_atomic`; верхняя комната — `kernel_find_top_room_atomic`; печать вызова —
> `kernel_add_tool_call_message_atomic`; поколение — `kernel_get_generation_atomic`; «изменить, если не менялось» —
> `expected_generation` у восьми операций (часть I.1); волна — `kernel_broadcast_atomic(kind, payload)` и событие
> `broadcast_arrived_atomic` с нагрузкой `BroadcastArrivedPayload(wave_id, kind, payload, source)`; мировой лок —
> `kernel_world_lock_acquire_async(queue_timeout, deadline)` / `kernel_world_lock_release_async(token)`; побудка из
> любого потока — `AsyncAutoResetEvent.set_from_thread(loop)` и `try_wait_for(срок)`; настройки —
> `ctx.kernel_get_module_settings_atomic(схема)`; изменение настроек ядра — `ctx.kernel_config_async(**имена)`;
> образцы модулей — `modules/bootstrap/`, `modules/forwarding/` (раскладка, `state.py`, `schema.py`, банк текстов,
> стенд `tests/stand/forwarding/_support.py`).

## 0. Что прочитать — строго в этом порядке, целиком

1. `.claude/skills/general-coding/SKILL.md`, `modules/`, `tools/` (§5 — постфикс `_interroom`, §7 —
   `only_direct_resolution`), `event-handlers/`, `data-units/` (абзац «Изменить, если не менялось»).
2. Концепт `concept_060_modules.md`, арх `architecture_060_modules.md`, арх `architecture_040_kernel.md` §1.2–§1.3,
   §3 (операции над сообщением, `expected_generation`), §5а (волны), §5б (мировой лок).
3. Концепт `concept_110_emergent_mechanics.md` §1–§7.1, §11.
4. Концепт модуля `concept_module_basic_tools.md`, арх модуля `architecture_module_basic_tools.md` — целиком; арх
   `architecture_module_interroom.md` §7 (что осталось там, что переехало сюда).
5. Арх `architecture_044_kernel_tools.md` §2–§7б, `architecture_030_room.md` §1, `architecture_020_activity.md` §4–§6.
6. Реестр 120 — строки `import`, `tool_state`, `operator`, `type`, `answer`; `APPENDIX_tool_timeouts.md` — раздел
   `basic_tools`.
7. Код ядра (read-only, грепом): `kernel/entities/activity.py`, `message.py`, `meta.py`, `predicates.py`,
   `kernel/activities/manager.py` (`_expect_generation`, `kernel_add_multi_messages_atomic`,
   `kernel_find_top_room_atomic`, `kernel_get_child_activities_atomic`), `kernel/channels/manager.py`
   (`kernel_broadcast_atomic`, `BROADCAST_ARRIVED`, `register_request_handler` — только ядру), `kernel/world_lock/
   manager.py`, `kernel/tools/manager.py` (`check_call_arguments`, нагрузка `tool`), `kernel/tools/model.py`
   (`RoomToolRootCreateParameters`), `kernel/acts/act.py::_check_scope`, `kernel/config.py`.
8. `docs_ru/dev/TZ/TZ_phase2/notes.md` — записи `[basic_tools]` и «Базовые тулы, часть I».

---

# Часть I — ядро

## I.1 Ожидаемое поколение — СДЕЛАНО (17.10, коммит «Ядро: ожидаемое поколение…», в main)

Арх 040 §3 «Изменить, если не менялось»: восемь операций над существующим сообщением (`replace_message_content`,
`remove_message`, `append_chunk`, `insert_chunk_at`, `remove_chunk`, `attach_chunk_by_id`, `change_message_meta`,
`concatenate_text_chunks`) принимают именованный `expected_generation=None`; сверка — одним хелпером под замком, до
события «перед» и до любой правки (у склейки — до короткого пути «нечего склеивать»); несовпадение —
`MessageGenerationMismatchError(ActivityError, ValueError)` с `current_generation`, сообщение не тронуто, событий нет;
bool не int. Тот же ключ у делегатов живых объектов, `ModuleContext`, протокола. Тесты —
`tests/contract/kernel/data_units/test_expected_generation.py` (8). На нём стоят защищённые сообщения §II.2.7.

## I.2 Что ещё нужно от ядра — по вердиктам §7

| № | Что | Вопрос | Без этого |
|---|---|---|---|
| К-1 | **Сделано** (ветка `claude/zen-albattani-djtg2t`). Двери менеджера модулей и контекста: `kernel_read_settings_text_async(target)` → `SettingsText(target, path, text, stamp, changed_since_start)` (`target` — имя модуля либо `None` — `global_settings.toml`; текст целиком как есть, BOM и стиль переводов строк — в штампе `SettingsStamp(size, modified, bom, newline)`); `kernel_write_settings_text_async(target, text, *, expect=None)` → `SettingsWriteOutcome(target, stamp, applied, pending, refused)`: TOML проверяется до записи (`SettingsTextError.line`), `expect` не совпал — `SettingsChangedError.current`, файл не тронут; вид файла сохраняется; модуль — секция `[module]` неизменяема (паспорт), `[tool_timeouts]` пишется, кеш подменяется, `pending` — изменённые `секция.ключ`; ядро — `KernelSettings` целиком как при запуске (неизвестное имя или лишняя таблица — отказ), вето `config_changing_atomic`, `live` сразу, `restart` и `fixed` — после перезапуска. Записка 17.10 (`write_settings` вместо `change_settings`) — принята; маска секретов — дело тула (ядро отдаёт текст как есть). Тесты `tests/contract/kernel/modules_manager/test_settings_text.py` (16) | В2, записка | `read_settings`, `write_settings` |
| К-2 | **Сделано** (ветка `claude/zen-albattani-djtg2t`). Грубые часы ядра: подсистема `KernelClock` (`kernel/clock/`, стартует за актами), настройка `kernel_clock_period_ms` (1000), снимок `CoarseTime(monotonic, work, tick, period)` без актов; секундомер `KernelStopwatch` по грубым рабочим часам (пауза замораживает; срок не раньше заказанного — точка отсчёта первый такт после создания; опоздание ≤ 2–3 периода): `elapsed`/`remaining`/`expired`/`restart()`/`wait_async(event=None, *, sanity=None)`; двери контекста `kernel_get_coarse_time_atomic()`, `kernel_create_stopwatch_atomic(timeout=None)`; линтер `module_work_clock_act` (ошибка) и `module_deadline_by_hand` (подсказка, уровень `LEVEL_HINT` в каркасе); навыки `tools` §8 п.8, `modules` §8б, `event-handlers` §6, `kernel`, `linters`. Тесты `tests/contract/kernel/clock/` (18) | В1, В6 | таймаут и прогресс `wait_*`, подтверждения волн |
| К-3 | **Сделано**. Двери ядра нет (В14): на типе `Identifier` (`kernel/entities/identifiers.py`) — `parse(text, *, expected=None)` (на базовом — подтип по префиксу; на подтипе — ждёт свой вид; `expected` — подтип или кортеж подтипов; не тот вид — `IdentifierError`, называющая полученный и ожидаемые) и `try_parse(...)` → `(bool, id \| None)`; пробелы не срезаются. Тесты `test_identifiers.py::ParseTest` (7) | В14 | — |
| К-4 | **Сделано** (приложение 06b). (1) Антискоуп операций — перечень `KERNEL_VITAL_ACTS` (`kernel/acts/scope.py`: `sys.time.*`, `sys.random.*`, `sys.pid`, `sys.locale`, `block.*`, `global.var.*` — последнее вердиктом 19.10: глобальные — сущность системы, содержащая внешний мир), операция держит ограничение вызвавшего плюс перечень (`operation_acts_scope()`), синхронные обработчики — под явным антискоупом (контракт 1.10); проверка на дверях — `check_door_acts`. (2) Рассылка: `kernel_broadcast_atomic` проверяет скоуп; `kernel_broadcast_async(kind, payload, *, timeout_sec)` → `BroadcastReport(wave_id, handed, failed, timed_out)` (`kernel/channels/broadcast.py`; ручка в служебной единице писателя). (3) Запросы: `kernel_register_request_handler_atomic(kind, handler)` / `kernel_unregister_request_handler_atomic(kind)` (журнал `request_handlers`, автоснятие) и **`kernel_request_module_async(kind, payload, *, scope, target, deadline)`** — отдельная дверь для модулей (`kernel_request_async` остался ядру: мировой лок зовёт её под идентичностью модуля с видами ядра — гейт по идентичности невозможен); форма срока — `deadline`, как у двери ядра, не `timeout_sec`. Тесты: `tools_manager/test_acts_scope.py::VitalActsTest` (4), `process_rooms/test_broadcast_async.py` (8), `process_rooms/requests/test_module_requests.py` (5) | В17 | дальняя ветка `edit_message_interroom` / `delete_message_interroom` (команда миру-хозяину под мировым локом) не пишется |
| К-5 | **Сделано**. `kernel_get_descendants_atomic(activity_id)` → кортеж id живых потомков по родословной в пределах комнаты (у агента/тула — жильцы комнаты с ним в `lineage`, внуки через умерший посредник видны; у комнаты — все жильцы; вложенная комната — лист); делегат контекста и протокол. Тесты `data_units/test_descendants.py` (6) | В4 | — |

Каждый пункт — отдельный короткий заход ядра (`area = "kernel"`), тесты до кода, пуш в main по слову.

---

# Часть II — модуль

## 1. Объём

**24 регистрации**: 23 обычных тула и один комнатный; две публичные функции; **три обработчика видов запросов**
(`basic_tools.deliver`, `basic_tools.deliver_all`, `basic_tools.edit` — слой запросов ядра, канон 19.10: своих волн,
подтверждений и подписки на `broadcast_arrived_atomic` у модуля нет) и **две синхронные подписки для ожидания**
(В3(б): смерть активности и добавление сообщения; канон §16 «подписок при init нет» против вердикта В3(б) — вопрос
архитектору в отчёте); ни одного акта, эффектора, утверждения, глобальной переменной. Состояния модуля нет (функции
состояния — `None`/`None`/ничего); восстановимое — в лентах тулов (`tool_state`); индекс ждущих — свойство живого
процесса (после загрузки — переподписка при продолжении; перепись ответов миров ведёт ядро, модуль ничего не хранит).

**Таймауты — по вердикту 11 (19.10):** нуля нет ни у кого, кроме `wait_*` (срок — свой аргумент) и `tool_room` (время
жизни комнаты); «мгновенные» тела — от полутора до пяти минут, чтобы честный сценарий прошёл с запасом даже на слабой
машине, а зависшее тело ядро сняло; тела с файлом и с ожиданием чужого мира — верх вилки.

| Тул | Обяз. | Группа | Таймаут, с | `only_direct` | Внешн. | Снимок | Тело |
|---|---|---|---|---|---|---|---|
| `send_message` | да | — | 95 | — | нет | рестарт со сверкой отметки | доставка (§2.3) |
| `send_message_interroom` | нет | — | 300 | **да** | **да** | **обрыв** | доставка без границы + запрос `deliver` (§2.4) |
| `send_to_all` | нет | — | 95 | — | нет | как `send_message` | рассылка агентам комнаты (§2.5) |
| `send_to_all_interroom` | нет | — | 300 | **да** | **да** | **обрыв** | рассылка вглубь/по миру (§2.5) |
| `cancel_wait` | да | — | 95 | — | нет | как `send_message` | `/cancel` с `operator` ожиданию (§2.3) |
| `send_to_parent` / `_agent` / `_tool` | да | — | 95 | — | нет | как `send_message` | предок по флагам → доставка |
| `send_to_descendant` | да | — | 95 | — | нет | как `send_message` | потомок своей комнаты → доставка |
| `list_descendants` | нет | — | 95 | — | нет | рестарт | дерево живых потомков (§2.8) |
| `search_feed` | нет | `feed_editing` | 190 | — | нет | рестарт | поиск по ленте своей комнаты (§2.9) |
| `edit_message` / `delete_message` | нет | `feed_editing` | 95 | — | нет | рестарт | монтаж с защитой по поколению (§2.7) |
| `edit_message_interroom` / `delete_message_interroom` | нет | `feed_editing` | 300 | **да** | нет | рестарт | то же + дальняя ступень запросом (§2.7) |
| `wait_activity` / `wait_agent` / `wait_tool` | да | — | 0 | — | нет | продолжение по прогрессу | ожидание (§2.6) |
| `run_in_background` | да | — | 95 | — | нет | рестарт | заглушка `NotImplementedError` (§2.10, вердикт 8) |
| `change_language` | нет | — | 190 | да | нет | рестарт | `kernel_config_async(kernel_language=…)` |
| `read_settings` | нет | — | 190 | да | нет | рестарт | текст настроек целиком как есть (секреты — настоящие, вердикт 5) со штампом «размер:момент», пометка «изменён после старта» (К-1) |
| `write_settings` | нет | — | 300 | да | нет | **обрыв** | записать текст настроек целиком; `expect` — штамп чтения, не совпал — отказ «файл изменился»; битый TOML — отказ со строкой; секретов отдельно нет (вердикт 5) |
| `tool_room` | да | — | 0 | — | нет | тройка не зовётся | комнатный тул с корнем-тулом (§2.11) |

Строк `cancel_wait`, `send_to_parent*`, `send_to_descendant`, `list_descendants`, `change_language`,
`read_settings`, `write_settings` в `APPENDIX_tool_timeouts.md` нет, у остальных там стоит 60 — правка приложения
архитектору списком (§6). Опциональные тулы без группы ядро кладёт в `additional_tools` само. `wraps_next_call` у
`run_in_background` — параметром регистрации; у `tool_room` его ставит ядро.

## 2. Устройство

### 2.1 Раскладка `modules/basic_tools/`

```
settings.toml        # [module] + [send_message], [wait], [interroom], [protected], [search]
schema.py            # dataclass-схема настроек
state.py             # CTX, SETTINGS, PROTECTED, WAITS/WAITERS (индекс ожиданий, В3(б)), SUBSCRIPTIONS, REQUEST_HANDLERS
main.py              # восемь функций; init шагами; тел нет
lib/wildcards.py     # «*»/«?» для search_feed (либы ядра модулю недоступны — копия)
lib/texts.py         # ответы и отказы ru/en (банк TOML + рендер, как у пересылки)
tools/deliver.py     # общая доставка; send_message(+_interroom), cancel_wait, send_to_parent*, send_to_descendant
tools/broadcast.py   # send_to_all(+_interroom): сбор адресатов, запрос deliver_all мирам, сводка ответов
tools/wait.py        # _wait_impl + тройка
tools/background.py  # run_in_background (заглушка, вердикт 8)
tools/feed.py        # search_feed, edit_message(+_interroom), delete_message(+_interroom)
tools/tree.py        # list_descendants
tools/settings.py    # change_language, read_settings, write_settings
tools/room.py        # дескриптор tool_room
handlers/deliver.py  # обработчики запросов basic_tools.deliver / basic_tools.deliver_all
handlers/wait.py     # обработчики ожидания (смерть цели, отмена оператором) — по В3(б)
handlers/edit.py     # обработчик запроса basic_tools.edit — дальняя ступень монтажа (К-4)
public/api.py        # basic_tools_protected_meta_keys, get_tool_link_semantics
snapshot.py          # пер-туловая тройка: одна функция каждого вида, диспетчер по имени тула
```

Текстовый id → идентификатор — `Identifier.parse(text, expected=…)` типа ядра (К-3); своей либы разбора нет.

`init(ctx)`: `state.reset()` → `CTX` → настройки → публичные функции → тулы (каждый — дескриптор + тело из `tools/`;
`tool_room` — `kernel_register_tool_room_tool_atomic`) → три обработчика запросов (`kernel_register_request_handler_atomic`:
`basic_tools.deliver`, `basic_tools.deliver_all` — `handlers/deliver.py`; `basic_tools.edit` — `handlers/edit.py`) →
подписки последними: две синхронные ожидания (`before_kernel_delete_activity_atomic` и каждое из
`MESSAGE_ADDED_EVENTS`, `handlers/wait.py`, `emits=()`). `unload`: отписки и снятие обработчиков запросов в обратном
порядке; живые ожидания получают обрыв (побудка «модуль выгружается»); тулы и публичные функции модуль снимает сам
(иначе — WARNING `modules.registration_auto_removed` на каждую запись журнала); `state.reset()`.

Урок пересылки (навык `modules` §15а): верхнеуровневые ключи `settings.toml` — до секций; путь папки —
`os.path.dirname(__file__)`; файлы в `init` — синхронными актами `fs.file.read`; обработчик зовётся как
`handler(payload)` и берёт контекст из `state.CTX`.

### 2.2 «Вызвавший» и «своя комната»

`me = ctx.kernel_get_current_activity_atomic()`; вызвавший — `me.emitter_id` (объект по id не берётся: эмиттер мог
умереть, `me.lineage` хранит его карточку последней); своя комната — `me.room_id`. «В своей комнате» —
`target.room_id == me.room_id`; комната-ребёнок — законный адресат (её лента = лента её корневой; у процессной ядро
перекачивает вниз); своя комната как адресат — вне комнаты. Для `_interroom`-близнецов проверка границы снимается,
остальная обвязка та же.

### 2.3 Общая доставка — одно тело на девять тулов

`async def deliver(me, target_id, text, chunks, *, extra_meta=(), check_room=True) → (target, message_id)`:

1. Состав — `text` и/или `chunks` (иначе отказ). Чанки — по ссылке; уникальность имён в ленте адресата делает ядро.
2. `Message((TextChunk(text),)+chunks, author=me.emitter_id)` — автор **явно** (иначе ядро поставит саму активность
   тула). Мета — `import=activity` (Г) + `extra_meta` (у `cancel_wait` — `operator=true`, П).
3. Проверки содержимого нет (вердикт 19.10): модуль безопасности, когда появится, накладывает вето синхронным
   обработчиком события «перед» добавления сообщения; базовые тулы о нём не знают, настройки нет.
4. Отметка `tool_state=true` «доставлено, id» в свою ленту.
5. `kernel_add_multi_messages_atomic(((target_id, message), (me.id, mark)))` — либо обе, либо ни одной; адресат умер —
   операция бросает до вставки, ответ «адресата уже нет».
6. Ответ — «доставлено: …».

Обвязки: `send_message` — адресат жив, в комнате; `send_message_interroom` — §2.4; `cancel_wait` — адресат жив, в
комнате; принимает **и id самого ожидания, и id вызвавшего его** (В16): аргумент указывает на `ToolActivity` с
`tool_owner == 'basic_tools'` и `tool_name` из тройки — это ожидание; иначе — все живые ожидания комнаты, у которых
`emitter_id` равен аргументу (ни одного — отказ «не ожидание»); каждому — текст `/cancel[ причина]`,
`extra_meta=operator`; `send_to_parent*` — флаги, проход по `me.lineage` с конца без последней карточки, первый живой
подходящего вида, корневая → отказ «наружу уходит только итог»; `send_to_descendant` — жив, в комнате, не вызвавший,
в `target.lineage` есть карточка `me.emitter_id`.

### 2.4 `send_message_interroom` — дальняя ветка

Аргументы — `target_activity_id` (обязателен), `text`/`chunks`, `wait_ack_sec` — число > 0, умолчание
`[interroom].reply_timeout_sec`. **`direction`, `selector`, `to_all` сняты** (вердикты В18(а), В19 17.10): адресат по
id уникален, доставляет тот мир, где он живёт. **Канон 19.10: только слой запросов ядра** — своих волн, GUID и
подтверждений нет, перепись «сколько миров ответило» ведёт ядро.

1. Адресат по id в своём мире (`kernel_find_activity_atomic`) → общая доставка без границы комнаты → «доставлено
   локально».
2. Иначе — `kernel_request_module_async('basic_tools.deliver', payload, scope='tree', deadline=wait_ack_sec)`;
   нагрузка — словарь 078: `target` и `author` (тексты id), `text`, `chunks` (телами); нагрузка не по 078 —
   `RequestError` ядра → отказ с его текстом (своего потолка размера нет). Других миров нет — пустой итог без
   запроса. **Отметка в свою ленту не ставится** (контракт — обрыв).
3. Ответ — по переписи `RequestOutcome`: мир ответил `{found: true, message}` → «доставлено в мире X: id:msg»; все
   ответили «не у нас» → «активности нет ни в одном мире»; к сроку ответили не все → «молчали: источники каналов
   (`missing`) + число недошедших по переписи (`pending`)» и INFO `basic_tools.delivery_timeout`.

Обработчики запросов (`handlers/deliver.py`, async под кадром модуля; ответы — словари 078):
- `basic_tools.deliver`: адресат по id у нас жив → `kernel_add_message_atomic` общей сборкой сообщения (автор — из
  нагрузки; `import=activity`) → `{found: true, message}`; нет → `{found: false}`. Битая нагрузка — `ValueError`:
  ядро вернёт инициатору ошибку ответа с текстом (`ReplyError`).
- `basic_tools.deliver_all`: запрос адресован этому миру (охват `world` по id его комнаты) либо всему дереву → всем
  агентам главной комнаты (`kernel_get_main_room_atomic` — понятие ядра, вердикт 19.10) со спуском в локальные
  комнаты, кроме автора; `nested` в нагрузке → затем такие же адресные запросы мирам своих вложенных удалённых
  комнат; ответ `{main_room, delivered: [id:msg…], worlds: сводка}`.

### 2.5 `send_to_all` / `send_to_all_interroom`

Сбор адресатов `send_to_all`: все живые жильцы своей комнаты — `kernel_get_descendants_atomic(me.room_id)` (К-5: у
комнаты — все жильцы; индекс детей мёртвого посредника не нужен — В4(б)); берём `AgentActivity` и комнаты с
корнем-агентом (`RoomInfo.root_activity_id` — агентная); внутрь комнат не заходим; вызвавший себе не пишет. Доставка —
одной `kernel_add_multi_messages_atomic` (все адресаты + отметка). `send_to_all_interroom`: свой мир — то
же со спуском в локальные комнаты (удалённая комната — не наш адресат: её корневой у нас нет); чужие миры — запрос
`basic_tools.deliver_all` за `wait_ack_sec`. Без `outside_too` — адресные запросы охвата `world` по одному на каждую
удалённую комнату, вложенную в свою комнату (адресат — `RoomId`; в идентичность мира его переводит ядро по каналу
комнаты, вердикт 19.10 и арх 040 §5а; комната ещё не доложилась — `NoRouteError` → она среди молчавших); каждый такой
мир так же спрашивает свои вложенные (`nested=true`). С `outside_too` — от верхней комнаты
(`kernel_find_top_room_atomic`) и один запрос охвата `tree`. Ответ — «здесь — N; по мирам — мир: число…; не ответили
за T с: …».

### 2.6 Тройка ожидания — одно тело `_wait_impl(expected_kind)`

**К-2 сделан**: таймаут и прогресс — секундомером ядра `ctx.kernel_create_stopwatch_atomic(timeout_sec)` (пауза замораживает, актов не нужно, срок не раньше заказанного). Устройство:

1. `target_activity_id` → id (`Identifier.parse`, К-3); `timeout_sec` — число > 0 или нет.
2. Цель: `run_in_background` этого модуля (пока тул — заглушка, вердикт 8 — ветка сводится к «уже завершена»: ребёнка
   у заглушки не бывает; код ветки — по `kernel_get_descendants_atomic(id)` с фильтром «последняя карточка родословной
   — `ToolCard(activity_id == id, tool_name == 'run_in_background')`», чтобы при настоящем теле ничего не переписывать);
   нет — «уже завершена». **Не в своей комнате — отказ** (вердикт 7: без постфикса `_interroom` — только своя комната;
   комната-ребёнок как цель законна — она жилец нашей). Вид не тот — отказ (В8: `wait_tool` принимает комнаты).
3. Объект `Waiting`: цель, свой id, цикл, `AsyncAutoResetEvent`, ячейки «смерть + снимок» и «отмена + причина».
4. **Сначала ждун, потом проверка цели.** По В3(б): индекс `state.WAITS` (`ConcurrentDict` слоя: id цели → кортеж
   `Waiting`; id своей ленты → `Waiting`) и две постоянные синхронные подписки модуля (`init`). Обработчик смерти:
   id не в индексе → `None`; есть → снимок последнего непустого (`SearchOptions(stop_at_start=True, snapshot=True)`)
   в ячейку каждого ждущего, `set_from_thread(loop)`; `emits=()`. Обработчик отмены: лента не в индексе → `None`;
   сообщение с ключом `operator`, владелец записи `basic_tools` (через `pairs()`), первый текстовый чанк с
   `/cancel` → ячейка с причиной, побудка.
5. После подписки цели нет → «уже завершена».
6. Прогресс — одно сообщение `tool_state=true` «прошло X из Y с», правится раз в `[wait].progress_interval_sec`
   (`kernel_replace_message_content_atomic(..., MERGE_KEEP)`); прошедшее и остаток — `elapsed`/`remaining` секундомера (В6), интервал — второй секундомер с `restart()`.
7. Цикл `try_wait_for(min(остаток, интервал))` → смерть → ответ «завершена» + копия последнего непустого (текст копией,
   чанки ссылками) / отмена → «прервано оператором[: причина]» / срок → «не дождался за N с».
8. `finally` — снятие из индекса; `CancelledError` не ловится.

### 2.7 `edit_message` / `delete_message` и близнецы `_interroom`

Локальная пара: активность — аргумент, жива, в своей комнате (у близнецов — без проверки границы). **Защита по
поколению** (арх §7, часть I.1): `message = kernel_get_message_atomic`, `gen = kernel_get_generation_atomic(message)`,
мета сверяется со списком `[protected].meta_keys` по видимому имени в любой области (`find_visible`; элемент с
`only_if_empty` защищает только при нуле чанков) → защищено → отказ «сообщение защищено: ключ …» без вызова ядра;
иначе `kernel_replace_message_content_atomic(activity_id, message_id, Message(новое), MERGE_KEEP,
expected_generation=gen)` / `kernel_remove_message_atomic(..., expected_generation=gen)`;
`MessageGenerationMismatchError` → отказ «сообщение изменилось во время правки, перечитай»; повтора нет. Подписок у
тел нет.

Близнецы, ступень 2 (активности нет в своём мире) — **запросом модулю (К-4, В17(а))**: грант
`kernel_world_lock_acquire_async(queue_timeout=[interroom].reply_timeout_sec)` → `kernel_request_module_async(
'basic_tools.edit', payload, scope='tree', deadline=[interroom].reply_timeout_sec)` (канон — охват `world` миру-хозяину;
мир активности заранее неизвестен — вопрос архитектору); нагрузка — словарь 078: `op`
(`edit`/`delete`), `activity` и `message` (тексты id), `text`, `chunks` (телами) → в `finally` — `release`. Там
обработчик `handlers/edit.py` (async, под кадром модуля): активности нет у нас → ответ `{found: false}`; есть → та же
локальная функция монтажа (защищённые ключи — по спискам своего мира, поколение, `expected_generation`) → ответ
`{found: true, ok: bool, text: причина}`. Ответы по мирам: ровно один `found` → его исход; ни одного — «активности
нет ни в одном мире»; `missing`/`pending` непустые при отсутствии `found` — «мир не ответил». Исполнение под локом —
INFO `basic_tools.cross_edit_locked`. Гранта не дали к сроку (`WorldLockTimeoutError`) — отказ «дерево занято».

### 2.8 `list_descendants`

`kernel_get_descendants_atomic(me.emitter_id)` (К-5, В4(б): жильцы своей комнаты, в чьей родословной есть
вызвавший; вызвавший мёртв — отказ «вызвавшего уже нет») → дерево по ближайшему живому предку из множества,
поколения по живым звеньям, глубже `max_generations` — «…»; комнаты — листья; флаги фильтруют печать, не дерево.

### 2.9 `search_feed`

Активность — аргумент (умолчание — своя), жива, в комнате; снимок ленты порциями с `await`; текст — текстовые чанки
(+ видимые имена бинарных — В15); режимы `plain`/`nocase`/`wildcard`; фильтр автора по тексту id; потолки —
`[search].max_results`, `max_query_length`, `context_chars` (В15).

### 2.10 `run_in_background`

**Вердикт 8 (19.10): заглушка.** Регистрация полная (обязательный, `wraps_next_call=True`, таймаут, описания ru/en —
модель видит тул и его назначение), тело — одна строка: `raise NotImplementedError('тул будет сделан, когда появится
модуль ролей и/или распознавания')` — кто даёт когерентный снимок прав на целевой (роли или распознаватель, В5),
решится при них. Исход вызова — `error` с этим текстом вызвавшему. Снимок — рестарт (тело без побочных эффектов).
Устройство настоящего тела (на будущее, не код этого захода): нагрузка — аргумент `tool` (`ToolLaunchParams`) →
снимок прав → `kernel_add_tool_call_message_atomic(me.id, tool_name, arguments)` → ответ «запущено: тул, id ребёнка»
(В12); рестарт с двойной сверкой.

### 2.11 `tool_room`

`kernel_register_tool_room_tool_atomic('tool_room', описание, (ToolArgument('isolation', 'text', …, optional=True),),
root=RoomToolRootCreateParameters(isolation_argument='isolation', allow_local=True, allow_process=True,
allow_container=True), default_timeout=0)` (В9). Тела нет.

### 2.12 Мета, снимки, публичные функции, настройки

Мета: `import=activity` (Г); `tool_state=true` (П, владелец `basic_tools`, читатель сверяет владельца — В10);
`operator=true` (П, писатель — `cancel_wait`, читатель сверяет владельца). `[protected].meta_keys` — умолчание арх §13.

Снимки (`snapshot.py`, одна функция каждого вида): доставка и рассылка в комнате — отметка есть → «доставлено» без
повтора; `*_interroom` отправка/рассылка — обрыв; `wait_*` — продолжение (остаток + `[wait].restore_grace_sec`);
`run_in_background` (заглушка), монтаж, поиск, дерево, язык, чтение настроек — рестарт; `write_settings` — обрыв
(В13: записан ли файл до кадра — неизвестно, повтор со штампом чтения ответил бы ложным «файл изменился»);
`tool_room` — тройка не зовётся.

Настроечные тулы (вердикт 5, 19.10): `read_settings(target)` — `kernel_read_settings_text_async(target)`; ответ —
текст файла **как есть, секреты настоящие** (ключи API и токены GUI должен видеть и менять), затем строка штампа
«размер:момент изменения» и пометка «файл изменён после старта системы — значения ждут перезапуска», если
`changed_since_start`. `write_settings(target, content, expect?)` — `kernel_write_settings_text_async(target,
content, expect=штамп)`; `expect` — строка штампа из ответа чтения (разбор пары обратно в `SettingsStamp`: момент
изменения — как вернуло чтение, тул хранит соответствие «строка → штамп» только в пределах одного вызова, поэтому
штамп едет в текст целиком: размер, момент, флаг BOM, перевод строки); несовпадение — `SettingsChangedError` → отказ
«файл изменился с момента чтения: перечитай»; битый TOML — `SettingsTextError` → отказ со строкой; `[module]`
изменён — отказ ядра текстом. Ответ — что применено сразу / после перезапуска / отклонено (`SettingsWriteOutcome`).
`target` — `kernel` → `None` двери; иначе имя модуля. Маски секретов и отдельного секретного аргумента нет.

Публичные: `basic_tools_protected_meta_keys()` (atomic) → кортеж пар; `get_tool_link_semantics(tool_name)` по арх §8
(+ `cancel_wait` — В16).

Настройки: `[module] name="basic_tools"`; `[wait]
progress_interval_sec=10, restore_grace_sec=5`; `[interroom] reply_timeout_sec=30`; `[protected]
meta_keys=[…]`; `[search] max_results, max_query_length, context_chars` (В15). Разметка `#@` ru/en.

## 3. Оси

- **Замки.** Все мутации — одиночные атомарные операции; обработчики ожидания синхронные, только чтения и побудка;
  обработчики запросов — async под кадром модуля (атомарные двери и свой запрос мирам); своих замков нет.
- **Гонки.** Доставка — проверка, потом пачка (смерть ловит операция). Ожидание — подписка до проверки; **после
  загрузки снимка ждун регистрируется под замком вливания** (`restore_tool_state`), иначе смерть цели между
  вливанием и первой строкой воскрешённого тела терялась (найдено стендом); запись индекса снимает только её
  владелец (отменённое прежнее тело той же активности доходит до `finally` позже). Монтаж — поколение (без окна).
  Две отмены — обе честные.
- **Запросы.** Перепись ответов и срок — ядро; мир без обработчика отвечает ошибкой вида; `direction`, `selector`,
  «гашение после первой доставки» сняты вердиктами В18(а), В19.
- **Процессы.** Комната целиком в одном процессе; в дочернем `basic_tools` грузится сам (критический, табель);
  запросы ходят по каналам миров; мировой лок — грант у арбитра корня.
- **Пауза.** Тела мгновенные; ожидания — секундомер ядра (К-2, вердикт В6: пауза замораживает); сроки запросов —
  у слоя запросов ядра.
- **Выгрузка.** Отписки и снятие обработчиков запросов; ожидания — побудка «обрыв»; `finally` тел снимает записи
  индекса; тулы и публичные функции модуль снимает сам.
- **Снимки.** Состояния модуля нет; `WAITS` не восстанавливается (переподписка при продолжении — под замком вливания).

## 4. Что сделать — порядок

1. ~~Вердикты §7 → К-1…К-5 заходами ядра~~ — сделаны 19.10 (записи в `notes.md`).
2. Маркер `area = "modules"`; стенд и тесты §5 — до кода.
3. `schema.py`, `settings.toml`, `state.py`, `lib/`, банк текстов.
4. Доставка и её тулы; рассылка; монтаж и поиск; дерево; заглушка `run_in_background`; `wait_*`; `change_language`;
   `tool_room`; близнецы `_interroom`; `read_settings`, `write_settings`; ступень 2 монтажа запросом.
5. `snapshot.py`, `public/api.py`, `main.py`; табель `modules_table.toml` (строка `basic_tools`, перечень
   пересчитает `tools/modules_table.py`).
6. Навыки `modules`, `tools`, `event-handlers` — уроки живого модуля; отчёт; правки канона списком в чат.

## 5. Тесты до кода (`tests/stand/basic_tools/`)

Стенд по образцу пересылки: живое ядро + `basic_tools`; активности и тулы запускает оснастка
(`kernel_create_tool_activity_atomic`); тишина WARNING+.

- **Модуль:** 24 регистрации, 2 функции, 2 подписки, 3 обработчика запросов; выгрузка без автоснятий; невалидный
  `settings.toml` → не грузится.
- **Регистрации:** описания ru/en; таймауты по §1 (ноль — только у `wait_*` и `tool_room`); `only_direct_resolution`
  у семи тулов (четыре близнеца + три настроечных); внешнее взаимодействие — только у двух `_interroom` отправок;
  `wraps_next_call` у двух; группа `feed_editing` у шести; у `send_message_interroom` нет аргументов `direction`,
  `selector`, `to_all`; у `write_settings` нет секретного аргумента.
- **Доставка:** автор — эмиттер; ровно `import=activity`; вне комнаты — отказ без сообщений; мёртвый адресат —
  отказ без отметки; пара одной операцией; чанки по ссылке, повтор имени → ` (2)`.
- **`send_to_parent*`, `send_to_descendant`:** через мёртвого посредника; флаги; корневая; сирота; горизонт комнаты.
- **`send_to_all`:** агенты комнаты и агентные комнаты получили, тулы и тул-комнаты — нет, вызвавший — нет, агент
  через мёртвый `create_agent` — получил; одна операция.
- **`list_descendants`:** главный случай; «…»; комната — лист.
- **`wait_*`:** последнее НЕпустое; уже мертва; смерть между проверкой и подпиской; вид; цель вне своей комнаты —
  отказ (вердикт 7); два ждущих одной цели — оба проснулись (В3(б)); `/cancel` с `operator` своего владельца —
  прерывает, без метки и чужого владельца — нет; `cancel_wait` по id ожидания и по id вызвавшего (В16); таймаут;
  прогресс одним сообщением; после выгрузки индекс пуст; пауза не съедает таймаут (К-2).
- **Монтаж:** каждый защищённый ключ → отказ с именем, сообщение цело; `only_if_empty`; проза правится; вне
  комнаты — отказ; **гонка**: сообщение изменено между чтением и вызовом (оснастка меняет мету) → «изменилось,
  перечитай», сообщение цело.
- **`search_feed`:** три режима; автор; потолок; вне комнаты.
- **`run_in_background`:** зарегистрирован с `wraps_next_call`; вызов → исход `error` с текстом заглушки (вердикт 8).
- **Близнецы `_interroom` (стенд на процессах, медленный слой):** `send_message_interroom` в активность процессной
  комнаты-ребёнка — доставлено, ответ называет мир; адресата нет нигде — «ни в одном мире»; мир молчит — перечень
  молчавших + INFO; `send_to_all_interroom` — агенты вложенной процессной комнаты получили; `outside_too` —
  агенты родительского мира получили; битая нагрузка — ошибка ответа, не падение; `edit_message_interroom` локально — как
  `edit_message`; дальняя — правка и удаление в процессной комнате-ребёнке под мировым локом (INFO
  `cross_edit_locked`), защищённое там — отказ с именем ключа, нигде нет — «ни в одном мире».
  *Состояние после захода:* стенд `tests/e2e/basic_tools/` — доставка и рассылка на процессах зелёные; дальняя правка и `outside_too` на процессах ждут вердикта по флагу внешнего взаимодействия близнецов (отчёт части II, вопрос 7); «мир молчит» требует набора ребёнка без базовых тулов — не написан.
- **`change_language`:** `ConfigOutcome` → текст; неверный код — отказ.
- **`read_settings` / `write_settings`:** текст как есть со штампом; запись со штампом чтения — записано, ответ
  называет ключи; штамп устарел (оснастка переписала файл) — отказ, файл цел; битый TOML — отказ со строкой;
  `target` неизвестен — отказ.
- **Снимки:** контракт каждого тула (снять посреди → загрузить → ни дубля, ни потери); `write_settings` и
  `*_interroom` отправка — обрыв.

## 6. Что нашёл в канонах (не правлю; списком архитектору)

- (закрыто вердиктами 19.10, печать `8759c78`) адресат запроса охвата `world` — id удалённой комнаты; дальний монтаж —
  запрос `tree` под мировым локом; проверки содержимого нет; у тулов настроек внешнее взаимодействие — да; две
  постоянные подписки ожидания; `unload` снимает регистрации сам; сбой тела тула — `log` и у критического модуля.
- Арх §8б: два противоположных правила про паузу (см. §3 «Пауза»).
- Арх §4 «регистрирует публичную функцию» — их две; арх §7 `run_in_background` «meta: wraps_next_call» — параметр
  регистрации; событие `before_activity_deleted` — в коде `before_kernel_delete_activity_atomic`.
- `APPENDIX_tool_timeouts.md`: нет строк `cancel_wait`, `send_to_parent*`, `list_descendants`, `send_to_descendant`,
  `change_language`, `read_settings`, `change_settings`.
- Реестр 120: у `tool_state` не указана область.

## 7. Вопросы архитектору

**Вердикты получены** (17.10 по В1–В20, 19.10 по вопросам К-1…К-4 и сверки) — записи в `notes.md`, разделы «Базовые
тулы — вердикты архитектора по ТЗ 2.6 §7» и «Вердикты архитектора по вопросам К-1…К-4». Часть II написана по ним;
формулировки ниже сохранены как история вопроса.

**В1. Внутренним тулам не дают узнать время.** *Что это:* у тула есть флаг «работает с внешним миром»; у тулов без
флага ядро запрещает телу вызывать любые акты. *Проблема:* часы — это тоже акты (`sys.time.monotonic`,
`sys.time.work`), и запрет бьёт и по ним. Все тулы этого модуля по канону внутренние, а `wait_*` обязаны отмерять
таймаут и писать «прошло X из Y секунд». То же ждёт любой внутренний тул со сроками (напоминания, сторожа). *Варианты:*
(а) атомарные акты — те, что только спрашивают память процесса (время, pid) — пропускать всегда, флаг нужен только для
настоящего внешнего мира; (б) регистрировать `wait_*` с флагом внешнего мира — неправда о туле и лишняя поверхность;
(в) не мерить время вовсе, а считать кванты ожидания — неточно, прогресс врёт при ранних побудках. *Рекомендую (а):*
атомарные акты и так разрешены даже под замком ядра, они не трогают мир; это правка ядра (`kernel/acts/act.py`
`_check_scope`) и канона 044 §3.

**В2. Двух дверей ядра для настроек нет.** Канон (арх 060) обещает двери «прочитать текст настроек модуля или ядра» и
«изменить настройки чужого модуля», на них стоят `read_settings` и `change_settings`; в коде ядра их нет (канон дописан
15.10, после ядра). *Варианты:* (а) короткий заход ядра до модуля; (б) модуль без этих двух тулов, они — отдельным
заходом позже. *Рекомендую (а)* — двери маленькие, а GUI на них стоит.

**В3. Ожидание: подписка на каждое тело или одна на модуль.** *Что это:* `wait_*` должен проснуться, когда цель умрёт
или когда в его ленту придёт отмена. *Проблема:* по канону каждое ждущее тело подписывается само — на удаление
активностей и на ~7 видов «сообщение добавлено». Тогда каждое удаление и каждое добавление сообщения в процессе
вызывает обработчики ВСЕХ ждущих тел под замком ядра: сто ждущих агентов — сто вызовов фильтра на каждое сообщение
системы. *Варианты:* (а) как в каноне; (б) модуль подписывается один раз при старте (два обработчика), а ждущие тела
записываются в индекс модуля «id цели → ждущие» / «id своей ленты → ждущий»; обработчик делает одну выборку из индекса;
(в) смерть — готовым адресным ждуном ядра `kernel_wait_activity_gone_async` (он есть), но тогда последнее сообщение
мёртвой не прочесть. *Рекомендую (б):* та же механика, стоимость O(1) на событие; индекс — `ConcurrentDict` слоя
`sync/`, запись при старте тела, снятие в `finally`.

**В4. «Список потомков» по канону не находит главный случай.** *Что это:* `list_descendants` показывает агенту дерево
его подчинённых. *Проблема:* канон велит обходить детей рекурсивно; но агент создаёт подчинённого через короткий тул
`create_agent`, тот умирает, и ядро стирает его список детей — подчинённый для обхода исчезает. *Варианты:* (а) тело
обходит весь реестр и берёт тех, у кого в родословной есть вызвавший (работает сейчас; цена — проход по реестру на
вызов); (б) новая дверь ядра «потомки по родословной в комнате». *Рекомендую (а)* сейчас, (б) — если тул станет
частым.

**В5. Кто снимает права для `run_in_background`.** *Что это:* асинхронный запуск печатает вызов целевого тула в свою
ленту; чтобы распознаватель его разрешил, в ленте должны лежать копии прав вызвавшего на этот тул. *Проблема:* канон
велит телу снять эти права самому, но формат прав (какое сообщение — право на какой тул, слабое ли оно) знают только
распознаватель и роли; модулю базовых тулов знать его запрещено. Готовой функции «дай копии прав» у распознавателя нет.
*Варианты:* (а) публичная функция распознавателя «копии сообщений-прав активности на тул»; (б) распознаватель сам
кладёт копии прав нагрузки стартовыми сообщениями, когда создаёт активность тула высшего порядка, — общее правило для
`run_in_background`, параллельного вызова и будущих; (в) базовые тулы копируют сами по признакам формата. *Рекомендую
(б):* распознаватель держит когерентный снимок прав как раз в момент создания (110 §2 шаг 2), знание формата остаётся у
него. Окончательно — при ТЗ распознавателя.

**В6. Таймаут ожидания и пауза мира.** *Что это:* пауза останавливает мир агентов; ожидание с таймаутом 60 секунд,
поставленное до паузы. *Проблема:* канон модуля (§8б) говорит «таймер идёт, час паузы съест таймаут — осознанно»;
после ревизии паузы (1.15з) ложное «время вышло» через паузу записано как ошибка, а для сроков мира заведены рабочие
часы `sys.time.work`. *Варианты:* (а) рабочие часы — пауза таймаут не съедает; (б) реальные, как в каноне модуля.
*Рекомендую (а)* — так же стоят таймауты тулов ядра на паузе.

**В7. Граница комнаты у ожидания.** У всех тулов модуля адресат обязан быть в своей комнате, у `wait_*` — канон
молчит. Ожидание активности чужой комнаты вернёт её последнее сообщение — это пробой горизонта комнаты. *Рекомендую:*
только своя комната (комната-ребёнок как цель — можно, она в нашей комнате).

**В8. `wait_tool` на комнату.** Комната — инструментальная активность (тул), но вида «комната». *Рекомендую:*
`wait_tool` принимает и комнаты (для агента комната — тул, канон 110 §13), `wait_agent` — нет.

**В9. Режимы изоляции `tool_room`.** Регистрация комнатного тула перечисляет разрешённые режимы (`local`, `process`,
`container`). Контейнеры для пользователей пока выключены (1.14), ядро само отвечает «не поддерживается».
*Рекомендую:* разрешить все три в регистрации — отказ даст среда, а не модуль.

**В10. Область ключа `tool_state` и проверка владельца.** В реестре 120 у `tool_state` не указана область. Сообщения
состояния тулов пишет тело в свою ленту; читает модуль-владелец при восстановлении. *Рекомендую:* полулокальный
(пишет модуль-владелец тула), читатель сверяет владельца записи — иначе любой модуль подложит отметку «доставлено» в
чужую ленту, и после загрузки снимка тул не исполнится. То же правило — у `operator`.

**В11. Таймауты тулов, которых нет в приложении.** Для `cancel_wait`, `send_to_parent` ×3, `list_descendants`,
`send_to_descendant`, `change_language`, `read_settings`, `change_settings` строк в `APPENDIX_tool_timeouts.md` нет;
по `run_in_background` открыт вопрос «60 или 0». *Рекомендую:* всем — 60 (быстрые локальные); `run_in_background` — 60
(тело возвращается сразу, ребёнок живёт своим таймаутом).

**В12. `run_in_background` отдаёт id ребёнка.** Канон: ответ «запущено + имя целевого». Ребёнок к этому моменту уже
создан распознавателем (синхронно в той же операции). *Рекомендую:* добавить в ответ id ребёнка — LLM сразу знает,
кого ждать; страховка «`wait_tool` на `run_in_background` ждёт его ребёнка» остаётся для ошибок модели.

**В13. Восстановление `change_settings` с секретом.** Канон: «рестарт». Но секретные аргументы в записи активности
хранятся заглушкой, и рестарт записал бы в настройки текст заглушки вместо пароля. *Рекомендую:* обрыв, если в вызове
был секретный аргумент; рестарт — если не было.

**В14. Разбор текстового id.** Тулы получают id активностей текстом; разбирать его в идентификатор придётся каждому
модулю (базовые тулы, распознаватель, пересылка, роли, межкомнатный, интерфейс). Двери ядра нет, есть типы
`kernel.entities.identifiers` (подтип по префиксу). *Варианты:* (а) дверь ядра «разобрать id»; (б) модули зовут
конструкторы типов сами. *Рекомендую (а)* — один разбор на систему.

**В15. `search_feed`: бинарные чанки и настройки.** Искать ли по видимым именам бинарных чанков (имя файла вложения)?
И настройки потолков (`max_results`, длина запроса, размер фрагмента) в арх §13 не перечислены, хотя §7 на них
ссылается. *Рекомендую:* имена вложений — искать (агент видит их как файлы); три настройки — завести.

**В16. `cancel_wait` в «смысле тула для связей».** Канон перечисляет смысл для `send_*` и `wait_*`, про `cancel_wait`
молчит. *Рекомендую:* `{kind: message, target_argument: target_activity_id}` — это сообщение ожидающему.

Новые, по близнецам `_interroom`:

**В17. Команда чужому миру из модуля.** *Что это:* межкомнатная правка и удаление сообщения в комнате другого
процесса: по канону тело берёт мировой лок и шлёт адресную команду миру, где лежит сообщение; там её исполняет
обработчик этого же модуля. *Проблема:* в ядре «разговор с ответом» между мирами — слой запросов, но модулям он не
отдан: дверь `kernel_request_async` помечена «только ядру», а обработчик вида запроса регистрируют только подсистемы
ядра. *Варианты:* (а) заход ядра: две двери контекста — «послать запрос» и «зарегистрировать обработчик вида запроса
от модуля» (вид — с префиксом имени модуля, как коды оповещений; обработчик — async, под кадром модуля; при
выгрузке снимается журналом); (б) без дальней ветки: близнецы монтажа работают только в своём мире, дальняя —
отказ «пока недоступно»; (в) выразить командой через волну с ответной волной — нарушает канон §5а («волна — не
разговор»). *Рекомендую (а)* как отдельный заход ядра после модуля: ветка редкая (оператор правит чужой мир), а
дверь пригодится и GUI-бекенду; до неё — (б) с честным отказом.

**В18. Направление и гашение волны.** *Что это:* у `send_message_interroom` аргумент `direction` (вниз / вверх /
везде) и правило «после первой доставки волна гаснет». *Проблема:* волна ядра всегда идёт во все стороны, транзит и
дедуп делает ядро, модуль волну не транзитит и остановить не может; «погасить» нечем. *Варианты:* (а) снять
`direction` и гашение из канона: доставляет первый мир, где адресат нашёлся (адресат по id уникален — второй
доставки и так не будет; с `selector` без `to_all` — доставляет каждый мир, где есть подходящий, то есть семантика
`to_all` всегда); (б) добавить ядру волну с направлением и гашением (усложняет примитив, канон §5а прямо говорит
«семантика примитиву безразлична»); (в) роль ограничивает направление утверждением, а физически волна идёт везде —
ограничение становится фикцией. *Рекомендую (а)*: `direction` убрать, `selector` всегда означает «всем подходящим»,
`to_all` убрать; это и честнее для модели.

**В19. Что такое «подходящий адресат» у `selector`.** Канон: фильтр по роли / имени тула / мета-ключу. Имя тула и
мета-ключ модуль проверить может (запись активности, видимая мета). «Роль» — понятие модуля ролей, базовым тулам
его знать нельзя. *Рекомендую:* `selector` — пара «ключ меты активности = значение» (роль, если модуль ролей кладёт
имя роли в мету активности, подпадает сама) плюс отдельно «имя тула»; слова «роль» в базовых тулах нет.

**В20. Внешнее взаимодействие у `_interroom`-отправок.** Канон ставит флаг «внешний мир — да» (волна покидает
процесс). Флаг открывает телу все акты. Тело актов не зовёт (волну шлёт дверь ядра); флаг нужен только как
честная декларация. *Рекомендую:* оставить по канону, в тело актов не добавлять; если В1 = (а), часы телам и так
доступны.

## 8. Аттракторы

Черновика (автор из контекста; обход детей; подписка-функция на тело; `try_get` для `operator`; «последнее» вместо
«последнего непустого»; проверить-потом-подписаться; прогресс новыми сообщениями; рестарт с секретом; права по своему
пониманию; голый `asyncio.wait_for`) плюс:
- **Вето вместо поколения** в монтаже («как было в арх») → канон теперь — `expected_generation`; подписок у тел
  монтажа нет.
- **Транзит волны модулем** («доставлю дальше сам») → дубли; транзит и дедуп — ядро.
- **Ответ волной на волну как «разговор»** → слой запросов; волна — только «сообщил всем».
- **`direction` фильтром в обработчике** («не мой — промолчу») → адресат просто не найдётся нигде; фикция, см. В18.
- **Слово «роль» в коде базовых тулов** → мета активности / имя тула.
- **Отметка `tool_state` у межкомнатной отправки** → доставка не подтверждена, контракт — обрыв.

## 9. Чеклист (сверх `modules` §15 и `tools` §14)

1. 24 регистрации по §1; ru/en; таймауты; `only_direct_resolution` у семи; внешнее — у двух; группы.
2. Доставка — одна функция; обвязки — резолвер и проверка; близнецы — та же функция без границы.
3. Подписок при `init` — две по В3(б) (ожидание), волн нет; три обработчика запросов; записи индекса снимает `finally` тел.
4. Монтаж — поколение, без подписок; ошибка несовпадения — честный текст.
5. Владелец записи проверяется у `operator` и `tool_state`.
6. Тройка снимков — одна функция каждого вида; контракты §2.12.
7. Ни строчки доставки асинхронных результатов; ни строчки транзита волн.
8. Табель, `APPENDIX_tool_timeouts`, реестр 120 — списком в чат.
9. Стенд §5 зелёный, тишина WARNING+.
