<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Отчёт захода 1.15д — матрёшка: сквозные контексты, снимок при старте, горячая загрузка, freeze

> ТЗ — `docs_ru/dev/TZ/TZ_phase1/TZ_phase1_15_snapshots_and_world_lock.md` (§1 п.21–24, 28, вердикты п.32–38; §2.7; §3 «1.15д»);
> записка — `docs_ru/design/design_snapshots_and_world_lock.md` §9 (§9.4 и §9.5 дополнены «что уточнилось в коде»);
> спецификация кадра — `docs_ru/design/design_snapshot_frame_format.md` §2 (пометка когерентности), §3–§4 (поле
> состояния оболочки, запись `CHILD_FRAME`), §6 п.7. Маркер `CURRENT.toml` — `area = "kernel"`; правки модуля
> `bootstrap` и фикстуры стенда закоммичены отдельно под `area = "modules"` (`9553f45`), после чего маркер возвращён.
> Подэтап шёл четырьмя частями (А — формат и оболочка, Б — каскад, В — загрузка дерева, Г — freeze) плюс сдача (Д);
> вердикты архитектора по шести вопросам записки §9.8 внесены в ТЗ §1 п.32–38 до кода (`bca385c`).

## Сделано

Коммиты по порядку: `7062472` (записка §9 и вопросы), `bca385c` (вердикты в ТЗ, генплан), `ba0c693` (тесты части А до
кода), `eee5e5e` (часть А), `cd4b62f` (часть Б), `ea4bc1f` (часть В, ядро), `9553f45` (часть В, бутстрап и стенд, маркер
`modules`), `75ff57a` (часть Г), `ff3b15f` (сдача: оповещение об упавшей команде каскада, навыки).

**Часть А — формат и оболочка** (ТЗ п.28, п.32, п.33):
- `older_versions` у видов структурного слоя снят (п.32): у каждой записи одна текущая версия, запись `BODY` версии 1
  не читается.
- Запись `ACTIVITY` (0x0102) несёт поле состояния оболочки процессной комнаты `shell_state` (`ordered` / `connecting`
  / `attached`; у локальных — `None`); правило «ровно одна копия ленты»: у сквозного контекста лента комнаты из выборки
  едет вложенным кадром, запись оболочки — без ленты; иначе оболочка едет с лентой-зеркалом (раньше она в кадр не попадала
  вовсе).
- Запись `CHILD_FRAME` (0x0206) получила раскладку `(версия, id комнаты у родителя, вид, номер, база, байты кадра)`.
- Виды объектов канала мира (`kernel/channels/kinds.py`): `CaptureCommand` 0x0404, `ChildFrame` 0x0405 (с полем `token`
  — жетон freeze), `ApplySnapshot` 0x0407; у `LaunchParams` (0x0401) — шестое поле `snapshot`.
- Присоединение и отсоединение канала мира — атомарные операции `kernel_attach_world_channel_atomic` /
  `kernel_detach_world_channel_atomic` (`channels.attach_world` / `channels.detach_world`); состояние оболочки меняют
  только атомарные операции (`_mark_connecting_atomic`, присоединение канала) — пока держатель «замри» держит замок,
  перепись миров точна по построению.
- Golden трёх наборов перегенерированы; реестры — `tools/update_registries.py`.

**Часть Б — каскад сквозных контекстов** (ТЗ п.21–23; записка §9.2):
- `kernel/snapshots/cascade.py`: `CaptureCascade` (сторона родителя: `create` каждому каналу дочернего мира из выборки
  при создании контекста с `through=True` и при присоединении нового канала; `capture any|full` после каждой атомарной
  фазы снятия — запрос считается от того, что получил сам контекст: `capture_i_frame` и I по интервалу → `full`, иначе
  `any`; `update`, `release`) и `MirrorContexts` (сторона ребёнка: зеркальные контексты в `ReadWriteDict`, владелец —
  ядро, идемпотентное `create`, `capture` → кадры объектами вверх, `update`, `release`).
- Кадры детей — обработчик объекта в потоке читателя → `hooks.note_child_frame` → журнал без замка; схлопывание кладёт
  записи `CHILD_FRAME` только контексту с этим id, по порядку прихода, без слияния; I-фаза берёт кадры детей из того же
  интервала журнала.
- Уроненные кадры (ТЗ §2.7): очередь записи вверх ≥ `snapshot_child_frame_queue` (16) либо кадр больше
  `transport_max_unit_bytes` → кадр не ставится, WARNING `snapshots.child_frame_dropped`, следующий кадр зеркала — I.
- `sync`: `notify` пропускает отменённого ждуна (найдено тестами каскада).

**Часть В — загрузка дерева миров** (ТЗ п.16, п.34–36; записка §9.4):
- `kernel_create_room_from_snapshot_long_atomic(..., isolation='process'|'container')` — отказ 1.15в снят: оболочка
  `ordered` с id комнаты и корневой из кадра и заказ `LaunchParams(..., request=activities.restored_params(root),
  snapshot=ApplySnapshot(все кадры, тела, params))`; `MaterializedWorld` помнит исходные байты кадров и коллекцию тел
  (`frames`, `bodies_collection`).
- Новая дверь `kernel_apply_snapshot_to_room_async(room_id, materialized, params=None)` — горячая загрузка живому
  ребёнку (комната удалённая и `attached`, канал — у менеджера каналов по источнику `world_channel_of_source`).
- Загрузка мира с удалёнными комнатами (п.35): материализация собирает линии детей из записей `CHILD_FRAME`
  (`MaterializedWorld.child_lines`: последний I ребёнка в диапазоне «I родителя + хвост» и P после него) и проверяет все
  удалённые оболочки до первой записи (`_check_remote`); `kernel_pour_room_atomic(room, root|None, *, emitter_id=None,
  launch=None)` вливает оболочку `ordered` с лентой-зеркалом и планом заказа (`rooms.plan_remote_room`): есть линия →
  `ApplySnapshot(линия, тел нет, замещение)`; нет линии у комнаты от тула → `ToolLaunchParams` по записи и WARNING
  `snapshots.child_line_missing`; у комнаты от программной двери — тело-обрыв с текстом. Заказ со снимком вправе не нести
  параметров корня (`LaunchParams.request = None` только при `snapshot`). Снос оболочки, чьё тело не стартовало, забывает
  план (`rooms.on_room_deleted`, шов из операции удаления менеджера активностей).
- Тела контейнерному ребёнку (п.36) — `kernel/snapshots/delivery.py`: настройка `snapshot_container_bodies`
  (`refuse` | `inline` | `mount` | `stub`, умолчание `mount`), `snapshot_container_bodies_overflow` (`refuse` | `corrupt`),
  пределы `snapshot_container_inline_chunk_bytes` (16 МиБ) и `snapshot_container_inline_total_bytes` (192 МиБ),
  `container_bodies_dir` (абсолютный каталог хоста; в контейнер монтируется только на чтение по пути
  `CONTAINER_BODIES_ROOT`); `LoadParams.missing_body` — так родитель велит ребёнку делать выброшенное тело ошибочным
  чанком, не трогая его настроек; готовит `RemoteRoom.run_async` перед заказом.
- Бутстрап (маркер `modules`): `_root_from_channel` при заказе со снимком материализует и вливает мир, корневая —
  единственная комната без эмиттера, её id обязан совпасть с заказом; `owner_objects` разбирает `ApplySnapshot` под
  флагом `REPLACING_ROOT` (снос старой корневой процесс не гасит), отказ — ERROR `bootstrap.apply_snapshot_failed`;
  лента новой корневой уходит вверх через `offer` — дедупликация по id у родителя, перекачка не дублирует (ТЗ §3 п.4).
- Воскрешение комнат: `kernel_restore_execution_atomic` принимает тело для комнаты; `_aborting_body(text)` — тело
  обрыва с текстом причины; фикстура стенда `boot_tools` воскрешает корни-эхо (`restore_tool_state`), иначе восстановленный
  мир ребёнка мёртв.

**Часть Г — freeze** (ТЗ п.24, п.37; записка §9.5):
- `capture_i_frame(grant_token)` / `_async` у сквозного контекста → носитель `_capture_i_frozen_long_atomic`
  (`snapshots.capture_i_frozen`) → `world_lock._run_locked(token, OPERATION_CAPTURE_I, {context_id, wait}, local=...,
  abort_on_incomplete=False)`; неполное «замри» снимок не отменяет: «делай X» уходит замершим, перечень неответивших — в
  пометку когерентности, неответившим прямым детям после «отомри» — `CaptureCommand(capture, full,
  coherence=after_timeout)`, WARNING `snapshots.freeze_incomplete`.
- Мировой лок: реестр операций открыт подсистемам (`register_operation(name, fn)`, `execute_operation(name, arguments,
  token=None)` → `fn(arguments, token)`); `_run_locked(..., *, local=None, abort_on_incomplete=True)` → `LockedOutcome(done,
  missing, local_result)`; `local(done, missing)` исполняется после сбора «сделано» и до «отомри»; держатель передаёт свой
  жетон операции; поток-держатель, упавший не в операции, — WARNING `world_lock.holder_failed`, инициатору — «отмер».
- Держатель каждого мира (`MirrorContexts.capture_frozen`): `wait_frozen_frames(token, источники каналов вниз, wait)` —
  ждёт кадров прямых детей с этим жетоном (вариант (а) п.37; `wait` — половина дедлайна операции, `CHILD_WAIT_SHARE`),
  затем I зеркала, синхронная укладка в потоке держателя, кадры вверх с `token`, «сделано» — `{number, missing}`. Кадры
  детей замера попадают в I, не в хвостовой P: I каждого уровня содержит I своих детей, I головного — всё дерево.
- Один идентификатор каскада на всё дерево: `CaptureContext.cascade_id` (у головного — свой id, у зеркала — id
  головного); команды, записи кадров детей и операция лока адресуются им.
- Заголовок кадра: `coherence = (frozen, строго ли, перечень миров без кадра)` / `(after_timeout, False, ())` / `None`
  (спецификация §2).

**Сдача (Д)**:
- Упавшая команда каскада у ребёнка (задача цикла без обработчика завершения) больше не умирает молча — ERROR
  `snapshots.mirror_failed` с действием и id контекста, зеркало живёт.
- Навыки: `snapshots` (статус, таблица, §3, новый §4б «Матрёшка», настройки, коды, тесты, чеклист, аттракторы),
  `kernel-lock` (реестр операций, `LockedOutcome`, `local`, `abort_on_incomplete`, ожидание кадров детей держателем,
  доклады по источнику канала, аттракторы), `modules` (владельческие объекты `launch_params.snapshot` и `apply_snapshot`,
  матрёшка со стороны модуля), `serialization` (зона 0x0400, отложенные тела вложенных кадров).

## Не сделано

- Отложенные тела внутри вложенных кадров детей владельцу сквозного контекста недоступны — ограничение по вердикту
  п.34, штатный путь — слой запросов 1.15е (отдельное ТЗ после сдачи этого подэтапа).
- Канон 040 §5а (слой запросов) правится после кода 1.15е (п.38). Правки канона под 1.15д — списком ниже.
- Тело остановленного `SIGSTOP` ребёнка после «отомри» живёт штатно (стенд), но его I «после таймаута» в стенде не
  дожидаемся: по канону он приедет рутинно — проверено contract-тестом стороны ребёнка (`AfterTimeoutCommandTest`), не на
  процессах.

## Вопросы архитектору

1. **Молчание упавших фоновых задач ядра.** Ядро ставит часть своей работы задачами цикла событий (команды каскада
   снимков, запросы и освобождения мирового лока, пришедшие волной); у такой задачи нет «ждущего», и если её тело
   падает исключением, ошибка остаётся в объекте задачи и никому не показывается (ни оповещения, ни падения процесса). В
   этом заходе я закрыл это точечно для команд каскада (ERROR `snapshots.mirror_failed`), но тот же пробел остался у
   обработчиков волн лока (`_handle_request_async`, `_handle_release_async`, `_handle_withdraw_async` менеджера мирового
   лока) и может быть ещё где-то. Варианты: (а) закрывать точечно, по месту, как сейчас; (б) дать единственной двери
   постановки задач ядра (`schedule_or_defer_kernel_task`) обработчик завершения по умолчанию — упавшая задача без своего
   обработчика рождает ERROR `kernel.task_failed` с именем задачи и текстом ошибки; места со своим обработчиком не меняются.
   Рекомендую (б): это правило плашки «ошибки никогда не молчат» на уровне построения, а не аккуратности; делать —
   отдельным малым заходом ревизии с тестом «задача упала → оповещение», чтобы не расширять 1.15д.
2. **Поведение канала мира при смерти его потока.** Раньше поток читателя или писателя канала, упавший не по протоколу
   (в этом заходе — на гейте атомарной операции), оставлял канал открытым навсегда: родитель ждал заказа, ребёнок —
   данных. Я сделал: WARNING `channels.thread_failed` и закрытие канала с причиной `CLOSE_THREAD_FAILED` — дальше
   работает штатный путь «канал закрыт» (комната завершается как при EOF). Альтернатива — считать это ошибкой класса
   «ядро повреждено» и гасить процесс. Рекомендую оставить закрытие канала: причина локальна каналу, остальной мир здоров,
   а оповещение не даёт ошибке пропасть. Прошу подтвердить.

## Что нашёл в канонах (расхождения с кодом — на правку архитектором; список правок — в чат)

1. Арх бутстрапа (`architecture_module_bootstrap.md`, таблица «объект → ядерный вызов» и §16): объекты транспорта
   названы старыми именами (`capture_context_cmd`, `frame_telemetry`, `world_lock_ack`, `world_unlock`); в коде —
   `capture_command` (0x0404), `child_frame` (0x0405), волны `world_lock.*`; строка `launch_params` — поле `snapshot`
   со снимком при старте; `apply_snapshot` — материализация плюс вливание замещением, корневая — единственная комната без
   эмиттера, флаг «идёт замена корневой» у обработчика сноса, ERROR `bootstrap.apply_snapshot_failed`.
2. Арх 040 §5б: исполнительная фаза — переключатель «отменять при неполном первом такте» как свойство операции (п.37) и
   локальная часть инициатора после «сделано» и до «отомри»; реестр операций открыт подсистемам ядра при старте (снимки
   регистрируют `snapshots.capture_i`), модулям закрыт; операция получает жетон держателя; «перечень неответивших —
   каналы, с которых не пришло ни одного „залочился“» — теперь плюс идентичности миров, замерших, но не ответивших
   «сделано»; доклады считаются по источнику канала.
3. Арх 040 §3 (менеджер активностей): `kernel_pour_room_atomic(room, root | None, *, emitter_id=None, launch=None)` —
   вливание оболочки удалённой комнаты с лентой-зеркалом и планом заказа; двери `kernel_attach_world_channel_atomic` /
   `kernel_detach_world_channel_atomic` менеджера каналов — атомарные операции только ядру.
4. Арх 040 (двери `ModuleContext`) и арх 090 §6: новая дверь `kernel_apply_snapshot_to_room_async(room_id, materialized,
   params=None)`; `kernel_create_room_from_snapshot_long_atomic` для `process`/`container` — заказ со всем снимком, а не
   «сводится к (1)» буквально; все двери загрузки принимают материализованный мир.
5. Арх 090 §2–§3 (запись активности и состояния): поле `shell_state` у записи `ACTIVITY`; правило «ровно одна копия
   ленты» (п.33); запись `CHILD_FRAME` по id комнаты; настройки `snapshot_child_frame_queue`, `snapshot_container_bodies`
   с пределами и подвариантами, `container_bodies_dir`; поле `missing_body` у параметров загрузки.
6. Арх 090 §5 (freeze): форма пометки когерентности в заголовке `(frozen, строго ли, перечень миров без кадра)` /
   `(after_timeout, False, ())`; держатель каждого мира ждёт кадров прямых детей (п.37, вариант (а)); один id каскада
   на дерево; «отмершие шлют I с пометкой» — по команде `capture full` с подсказкой `after_timeout` от инициатора.
7. Арх 090 §6 (загрузка мира с удалёнными комнатами): воскрешение детей из линий (п.35) — три исхода (линия есть /
   нет линии у комнаты от тула / нет линии у комнаты от программной двери); проверка всех удалённых оболочек до первой
   записи; четыре режима доставки тел контейнеру (п.36).
8. Арх 078 §3 (структуры) и 075 §3: зона 0x0400 — `CaptureCommand` 0x0404, `ChildFrame` 0x0405 (поле `token`),
   `ApplySnapshot` 0x0407, шестое поле `snapshot` у `LaunchParams`; метка 0x0406 — за будущим; механизм `older_versions`
   снят (п.32) — у вида одна текущая версия.
9. Арх 040 §5а / 075 (каналы миров): потоки канала стартуют из отсоединённого контекста (канал рождается под замком);
   смерть потока канала не по протоколу — WARNING `channels.thread_failed` и закрытие канала (вопрос 2).

## Новые имена

- `kernel/snapshots/cascade.py`: `CaptureCascade`, `MirrorContexts`, `REQUEST_ANY` / `REQUEST_FULL`, `ACTION_CREATE` /
  `ACTION_CAPTURE` / `ACTION_UPDATE` / `ACTION_RELEASE` — двух сторон каскада в коде не было; обе стоят на готовом
  (объекты канала, `schedule_or_defer_kernel_task` с отсоединённым контекстом, `ChangeJournal.append`, обычный
  `CaptureContext`).
- `kernel/snapshots/delivery.py`: `prepare_bodies_for_container_async`, `CONTAINER_BODIES_ROOT`, `container_bodies_dir`
  — доставки тел через границу файловой системы не было; пишет тела писателем снимков (`SnapshotWriter`), не своим кодом.
- `kernel/channels/kinds.py`: `CaptureCommand` (0x0404), `ChildFrame` (0x0405), `ApplySnapshot` (0x0407),
  `LaunchParams.snapshot`.
- `kernel/entities/activity.py`: `SHELL_ORDERED` / `SHELL_CONNECTING` / `SHELL_ATTACHED` / `SHELL_STATES`,
  `RemoteRoomActivity.shell_state`.
- `kernel/channels/manager.py`: `kernel_attach_world_channel_atomic`, `kernel_detach_world_channel_atomic` (бывшие
  обычные методы стали атомарными операциями), `world_channel_of_source`; `kernel/channels/node.py`:
  `CLOSE_THREAD_FAILED`.
- `kernel/rooms/manager.py`: `plan_remote_room(room, request, meta, snapshot=None)`, `planned_launch`, `on_room_deleted`,
  `_mark_connecting_atomic`; `kernel/rooms/launch.py` — тело комнаты и `_aborting_body(text)`.
- `kernel/activities/manager.py`: `restored_params(prepared)` (параметры корня по записи — публичное имя для заказа
  ребёнку), `kernel_pour_room_atomic(..., launch=None)`.
- `kernel/snapshots/model.py`: `COHERENCE_FROZEN`, `COHERENCE_AFTER_TIMEOUT`, `OPERATION_CAPTURE_I`,
  `SnapshotContainerBodiesError`, политики `CONTAINER_BODIES_*` / `CONTAINER_OVERFLOW_POLICIES`;
  `kernel/snapshots/materialize.py`: `MaterializedWorld.frames` / `.bodies_collection` / `.child_lines`;
  `kernel/snapshots/load.py`: `LoadParams.missing_body`, `_check_remote`, `_launch_for`, `_shell_body`;
  `kernel/snapshots/context.py`: `CaptureContext.cascade_id`, `capture_i_frame(grant_token=None)`;
  `kernel/snapshots/manager.py`: `kernel_apply_snapshot_to_room_async`, `_capture_i_frozen_long_atomic`,
  `_capture_i_under_lock` (тело фазы I, вынесенное из-под декоратора), `_create_mirror_context_atomic`,
  `create_mirror_context`, `note_frozen_frame`, `wait_frozen_frames`, `CHILD_WAIT_SHARE`.
- `kernel/world_lock/manager.py`: `register_operation`, `execute_operation(name, arguments, token=None)`,
  `LockedOutcome`, параметры `local` / `abort_on_incomplete` у `_run_locked`; `kernel/world_lock/ack_thread.py`:
  `AckCollector.sources`, `missing_worlds()`.
- `kernel/tools/texts.py`: `RESTORE_CHILD_LINE_MISSING`, `RESTORE_CONTAINER_STUBBED`.
- Настройки ядра: `snapshot_child_frame_queue`, `snapshot_container_bodies`, `snapshot_container_bodies_overflow`,
  `snapshot_container_inline_chunk_bytes`, `snapshot_container_inline_total_bytes`, `container_bodies_dir`.
- Коды оповещений: `snapshots.child_frame_dropped`, `snapshots.mirror_vetoed`, `snapshots.mirror_failed`,
  `snapshots.cascade_misrouted`, `snapshots.child_line_missing`, `snapshots.container_stubbed`,
  `snapshots.container_body_dropped`, `snapshots.freeze_incomplete`, `channels.thread_failed`,
  `world_lock.holder_failed`, `bootstrap.apply_snapshot_failed`.
- Бутстрап: `state.REPLACING_ROOT`, `load_world_from_parent`, `apply_snapshot` (обработчики); фикстура `boot_tools`:
  `restore_body`, `_resumed_echo` (`_echo_loop(skip_existing=True)`).

## Тесты

Все — до кода соответствующей части (коммиты `ba0c693`, затем тесты внутри коммитов частей Б–Г перед кодом):
- `tests/contract/kernel/process_rooms/test_cascade_kinds.py` (8) — виды 0x0404/0x0405/0x0407, поле `snapshot` заказа;
  `test_shell_states.py` (5) — состояния оболочки, атомарные двери канала, перепись под «замри», канал под замком с
  конечной точкой под гейтом акта (регрессия ошибки части А).
- `tests/contract/kernel/snapshots/test_nesting_format.py` (5) — поле состояния оболочки и одна копия ленты в
  `ACTIVITY`, раскладка `CHILD_FRAME`, одна версия раскладки; `test_cascade_parent.py` (7) — ТЗ §3 п.1–3 сторона
  родителя; `test_cascade_child.py` (7) — п.1–3, 6 сторона ребёнка, уроненные кадры, вето, упавшая команда — ERROR;
  `test_nesting_load.py` (8) — п.4: комната из снимка в процессе (заказ со снимком), горячая загрузка, мир с
  удалёнными комнатами из линий детей, три исхода без линии, доставка тел контейнеру (`refuse`/`inline`/`mount`/`stub`,
  переполнение); `test_freeze.py` (10) — п.5: инициатор (строгий I с кадрами детей внутри I, неполный freeze → пометка
  и команда после таймаута), сторона держателя (ожидание кадров детей, нет зеркала → ошибка в «сделано»), команда
  `after_timeout`; `test_loading.py` — тест переименован под `SnapshotReferenceError`.
- Фикстура `tests/_dummies/bootstrap/boot_tools` — воскрешение корней-эхо; `tests/contract/kernel/modules_manager/
  test_context.py` — новые двери в `KERNEL_ONLY_DOORS`.
- Стенды на настоящих процессах: `tests/stand/snapshots/test_nesting_stand.py` (3) — комната из снимка в процессе,
  мир с удалённой комнатой из линии ребёнка, горячая загрузка; `test_freeze_stand.py` (2) — I родителя с I двух детей и
  строгой пометкой; ребёнок под `SIGSTOP` — снимок собран, комната названа, «отомри» разослано, после `SIGCONT` живёт.
- Golden: снимки, структурный слой, транспорт — перегенерированы (`--check` чист).
- Прогоны после части Г и сдачи (3.11): снимки 133, мировой лок 32, процессные комнаты 72, менеджер модулей 92, стенды
  снимков 8, лока 4, процессных комнат 11, бутстрапа 21 (skipped=4) — все OK. Полные прогоны `python -m tests` на
  3.11 / 3.13 / 3.13t — итоги в разделе «Чеклист».

## Чеклист

- [x] Тесты до кода в каждой части; падавшие чинились в коде, не в тестах (три исправления по диагнозу: потоки канала
  под замком, доклады `per_channel` по имени вместо источника, адресация внуков id зеркала вместо id каскада).
- [x] Канон не правлен; расхождения — списком выше. ТЗ, записка, спецификация формата, генплан — обновлены.
- [x] Новые записи и виды — в `RECORDS` / `kinds.py`, golden, реестры (`tools/update_registries.py`).
- [x] Новые внутренние двери — в `KERNEL_ONLY_DOORS` (контекст и протокол), contract-тест полноты зелёный.
- [x] Под замком ничего не уложено и не прочитано с диска; укладка freeze — в потоке держателя вне цикла, синхронно.
- [x] Поточная тропа — только `ack_thread.py` и примитивы слоя (ожидание кадров детей — `ManualResetEvent` у менеджера
  снимков, сигнал из потока читателя).
- [x] Линтер (`tools/lint/run.py`): 757 файлов, 0 нарушений. SPDX (`--check`): 0 файлов. Сторож канона
  (`canon_guard guard --base d3beb92`): 9 коммитов, области `kernel (6) → modules (1) → kernel (2)`, чужих не тронуто.
- [x] Полные прогоны `python -m tests` (последовательно, по одному интерпретатору): 3.11 — 1856 тестов, OK
  (skipped=4), 818 с; 3.13 — 1856, OK (skipped=4), 832 с; 3.13t — 1856, OK (skipped=4), 775 с. Самый долгий тест —
  стенд снятия на 2 Гц (≈45 с), потолок одного теста 120 с не задет.
