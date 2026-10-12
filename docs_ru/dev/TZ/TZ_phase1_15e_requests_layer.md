<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# ТЗ подэтапа 1.15е — слой запросов поверх рассылок, адресная доставка, тела между мирами

> **Статус: утверждено архитектором 12.10.2026 (вердикты §8); код — по частям §9, тесты до кода.** Родительское ТЗ —
> `TZ_phase1_15_snapshots_and_world_lock.md` (вердикт §1 п.38 — первоисточник этого подэтапа; п.34 — ограничение,
> которое он снимает). Записка — новый раздел §10 `docs_ru/design/design_snapshots_and_world_lock.md` (пишется при
> открытии). Маркер `CURRENT.toml`: `area = "kernel"`, `tz = "TZ_phase1_15e_requests_layer"`.
> Канон 040 §5а/§5б (и смежные места 075 §3, 090 §5–§6, 010 «канал миров возит тела байтами», 006 — новый примитив)
> правится архитектором ПОСЛЕ кода по списку исполнителя (§6), предложенному в чат текстом «было → стало»; до того
> первоисточник там, где они расходятся, — это ТЗ.

Плашка дисциплины (`CLAUDE.md`) действует целиком; особо п.1, п.7, п.11, п.15, п.16, п.18 («не повторяй себя»:
прежде чем заводить новую сущность — поиск готового по коду; каждая новая сущность — в отчёте, раздел «Новые имена»).
**Главное требование архитектора к заходу: не сломать сделанное** — всё, что переводится на запросы (лок, freeze,
заявки глобальных), обязано остаться зелёным на своих contract-тестах и стендах без правки смысла тестов (§3 п.10, п.13).

## 0. Что прочитать — строго в этом порядке, каждый документ целиком

**Уровень 1 — система и правила кода:** `CLAUDE.md`; `concept_000_overview.md`; `.claude/skills/general-coding/SKILL.md`
(§2, §4, §5, §6, §7, §13); `.claude/skills/kernel/SKILL.md` (§3–§6, §8–§11, §14); `.claude/skills/sync-primitives/SKILL.md`
(целиком — в слое появляется примитив).

**Уровень 2 — канон компонентов:**
1. `architecture_040_kernel.md` §5 (глобальные и пауза), §5а (рассылка — целиком), §5б (мировой лок — целиком).
2. `architecture_006_sync_primitives.md` (этажи, Правило 3, именование примитивов).
3. `architecture_075_stdio_protocol.md` — §2 (единицы, приёмопередатчик), §3 (объекты канала; таблица в арх бутстрапа).
4. `architecture_010_message.md` — разделы «Блок байт», «Чтение чанка», «Меры защиты» (откуда правило «тела
   байтами» и почему своп чужого ядра источником не берётся); `architecture_078_binary_serialization.md` §3.3–§3.5.
5. `architecture_090_snapshots.md` §5 (каскад, freeze, уроненные кадры), §6 (загрузка; отложенные тела).
6. `architecture_030_room.md` §4.2–§4.3; `architecture_070_lifecycle.md` §5.
7. Навыки: `kernel-lock` §7–§9, §11, §14 (мировой лок — что переписывается); `snapshots` §4б (матрёшка: что
   стоит на запросах после этого подэтапа); `serialization` (режимы укладки, формы тела, скоупы, получатель без ядра);
   `block-manager` §5–§7 (чтение холодных окнами, удержания, блок из файла, отпечаток); `globals-manager` (заявки
   корню, доска толстых кусков).
8. Записки: `design_process_rooms.md` §1–§3, §6, §8–§10 (узел канала, рассылка, заявки корню, контейнер, метки
   0x0400, порядок замков); `design_snapshots_and_world_lock.md` §1 (лок на волнах: таблица §1.1, поточная тропа
   §1.5–§1.6, порядок замков §1.9), §9.2 (каскад), §9.4 (тела контейнеру), §9.5 (freeze — что переезжает на запросы);
   `design_structural_serialization.md` (адресаты и формы тела).

**Уровень 3 — код по швам (грепом, целиком каждую функцию):**
- `kernel/channels/*`: `WorldChannel` (`_dispatch` — разбор единицы, выброс `unit.is_pending`; `enqueue_service`;
  `writes_pending`), `KernelChannelManager` (`register_wave_handler(relay=)`, `register_object_handler`,
  `send_object_to`, `world_channels(except_channel=)`, `world_channel_of_source`, `_on_wave`, `_run_handler`,
  `_safe_notify`, `kernel_attach_world_channel_atomic` / `kernel_detach_world_channel_atomic`), `kinds.py` (закрытые
  перечни `KERNEL_KINDS` / `OWNER_KINDS`, метки 0x0400–0x0407; 0x0406 свободна).
- `kernel/world_lock/*`: `manager.py` (`_run_locked`, `_pending` просителей, `_deliver_grant`, `_await_grant`,
  `_on_*`, `send_wave`), `ack_thread.py` (`FreezeHolder.run` — цикл команд, `AckCollector` — перепись, `wait_for`,
  `missing_worlds`), `arbiter.py`, `model.py` (`WAVE_*`, `KEY_*`).
- `kernel/snapshots/`: `cascade.py` (`CaptureCascade._send`, `MirrorContexts._send_up`, `on_child_frame` — образец
  адресного ядерного объекта), `manager.py` (`note_frozen_frame`, `wait_frozen_frames` — поточное ожидание по
  токену), `materialize.py` (`SnapshotUnpackContext.make_binary_deferred_async`, `_absent`, `_child_lines`),
  `delivery.py` (четыре режима тел контейнеру), `facts.py` (`FactsCollector._list_processes`, `ProcessInfo`,
  `PROCESSES_ALL`), `records.py` (`FrameHeader.world` — идентичность мира в заголовке кадра).
- `kernel/globals/`: `manager.py` (`attach_channels`, `_send_fat_request`, `_on_fat_request_wave`, `store_identity`),
  `hooks.py` (`FatRequest`, `set_request_sender`, `offer_fat_request`, `take_fat_requests`, `resend_interval`),
  `model.py` (`FAT_REQUEST_WAVE`, `fat_request_payload`); `kernel/acts/builtin/global/requests.py`
  (`RootRequestTransport` — абстрактный транспорт заявки, `BroadcastRequestTransport`), `pool.py`
  (`ensure_room`, `_wait` с `resend`, `_fat_answer`, доска толстых кусков).
- `kernel/rooms/remote.py` (тело удалённой комнаты, `RemotePlan.isolation`), `rooms/manager.py` (`child_pids`,
  `channel_of`, `_shell_of_source`).
- `kernel/blocks/manager.py` (`kernel_read_block_async` окнами, `kernel_create_block_from_file_async`,
  `kernel_hold_block_file_atomic` / `BodyHold`, `kernel_get_block_body_location_atomic`, `kernel_register_link_block_atomic`),
  `blocks/model.py` (`FileBacking`, `FILE_*`, `PLACEMENT_*`).
- `kernel/serialization/structural/modes.py` (`RECIPIENT_*`, `BODY_BYTES` / `BODY_FILE_REF`, `file_ref_threshold`,
  запрет ссылки на собственный файл адресату с ядром), `detached.py` (`FileBody`, `AbsentBody`);
  `kernel/transport/protocol.py` (`DecodedUnit.is_pending`, `resolve_async`); `kernel/entities/chunks.py`
  (`BinaryChunk.read_async`, `DetachedBinaryChunk`).
- `sync/signals.py` (`ManualResetEvent`: `wait(sanity, quantum)`, `try_wait_for`, `set`, `clear`), `sync/async_floor.py`
  (`AsyncManualResetEvent`: `wait`, `try_wait_for`, `set_from_thread(loop)`), `sync/collections_concurrent.py`
  (`ConcurrentQueue`: `enqueue`, `drain`, `try_dequeue`), `sync/base.py` (`resolve_quantum`, `validate_sanity`).
- `kernel/tasks.py` (`schedule_or_defer_kernel_task`, `spawn_detached_kernel_task`), `kernel/entities/random.py`
  (`process_random_bytes`), `kernel/acts/builtin/sys/` (`sys.process.list`), `kernel/settings.py` (`TRANSPORT_*`,
  `CHANNELS_SETTING_SPECS`, `WORLD_LOCK_SETTING_SPECS`, `SNAPSHOT_SETTING_SPECS`, `globals_request_resend`,
  инвариант самоотпуска в валидаторе).
- `tools/lint/rules_imports.py` (`WORLD_LOCK_ACK_THREAD` — единственное исключение поточной тропы).

**Уровень 4 — оснастка:** `tests/contract/sync/_support.py`, `tests/contract/kernel/process_rooms/_support.py`
(`Peer`, `memory_endpoint_pair`, `wait_until_async`, `ChannelsContractCase`), `tests/contract/kernel/world_lock/_support.py`
(`wave()`, `wave_from`), `tests/contract/kernel/snapshots/_cascade.py`, `tests/contract/kernel/global_variables/`
(стенды заявок 1.8), `tests/stand/process_rooms/_support.py` (`ProcessRoomStandCase`), `tests/stand/world_lock/`,
`tests/stand/snapshots/test_freeze_stand.py`, `tests/__main__.py`; `tools/lint/run.py`, `tools/canon_guard.py`,
`tools/update_registries.py`, `tools/golden_transport.py`.

## 1. Что это и зачем — одной страницей

Сегодня между мирами ходят **волны** (040 §5а): «случилось нечто», всем, без ответа, бест-эффорт. На них стоят
зеркалирование глобальных, пауза, заявки ребёнка корню на толстый кусок глобальных (с ответом через доску в сегменте и
повторной посылкой) и — с 1.15а — все семь служебных сообщений мирового лока, у которого ответы собираются вручную:
почтовый ящик `AckCollector`, перепись по докладам «скольким переслал», дедлайн, поточная тропа. Матрёшка 1.15д
упёрлась в то, чего волной не сделать: **спросить конкретный мир и получить ответ** — прочитать байты чанка, который
живёт в другом процессе (п.34: отложенные тела во вложенных кадрах недостижимы), узнать перечень процессов всей сети,
довезти большое тело соседнему процессу без копирования через пайп.

Подэтап вводит **три слоя**, каждый на предыдущем:

1. **Волны** — как есть (`Wave`, `kernel_broadcast_atomic`, окно дедупа). Не меняются. Остаются волнами то, что
   и есть «громкое без ответа»: зеркало глобальных, пауза, катастрофа.
2. **Запросы с ответами** — объект `WorldRequest` с номером, инициатором, охватом («всё дерево» / «адресно мир X»),
   видом и нагрузкой; ответы `WorldReply` едут адресно инициатору; инициатор ждёт в **ящике запросов** с дедлайном —
   обобщении `AckCollector` (перепись ожидаемых ответов по докладам о пересылке — ровно механика «залочился» лока).
   Две тропы ожидания: асинхронная (обычный клиент, цикл живой) и поточная (инициатор под замком — мировой лок; тело
   акта глобальных), одна коробка. Коробка стоит на **новом примитиве слоя `sync/`** — почтовом ящике с поточной и
   асинхронной побудкой (§2.3): ту же форму сейчас четыре раза написали руками (ящик лока, команды держателя,
   ожидание кадров замера, ожидание гранта), все четыре переезжают на примитив.
3. **Адресная доставка** — таблица поддерева: ребёнок при присоединении канала докладывает вверх перечень миров
   своего поддерева (и каждое изменение); на любом узле решение «это мне / в канал такого-то поддерева / вверх» — одно
   обращение к словарю. Адрес мира — его **идентичность** (та, что едет в волнах лока и в заголовке кадра), не pid.
   Таблица — живое производное состояние каналов: в снимок не входит, после восстановления собирается заново докладами.

**Клиенты** (все — ядро, п.38; модулям запросов нет — §8 В6): (а) перечень процессов сети — запрос охватом «всё
дерево», каждый мир отвечает своими процессами, инициатор складывает; питает слепок фактов режима `all`; (б) «байты
N..N+M чанка X у мира Y» окнами — тело отложенного чанка из вложенного кадра читается у мира-владельца по запросам
через ту же поверхность чтения чанка, и п.34 снимается; (в) тела между процессами **одной машины** — файлом по
ссылке с удержанием у отправителя до подтверждения «усыновил» от получателя, байты через пайп — только через стенку
контейнера; (г) **мировой лок переписывается на запросы**: «замри» / «делай X» / «отомри» — запросы охватом «всё
дерево» с ответами и переписью, `request` / `release` / `withdraw` — адресно корню с ответом арбитра (грант — отложенный
ответ на `request`), «отмер» — адресно инициатору без ответа; (д) **заявка ребёнка корню на толстый кусок глобальных**
— адресно корню с поточной тропой; повторная посылка и волна `globals.fat_request` исчезают (§2.11).

Чего слой НЕ даёт: гарантий доставки (ответ либо пришёл к дедлайну, либо мир — в перечне неответивших), повторов
(ретрай — дело клиента и только там, где операция идемпотентна), очередей и приоритетов, запросов от модулей.

## 2. Архитектура

### 2.1 Раскладка

- `sync/mailbox.py` (новый) — примитив `Mailbox` (§2.3). Тесты — `tests/contract/sync/test_mailbox.py`.
- `kernel/channels/kinds.py` — три новых ядерных вида зоны 0x0400: `WorldRequest` (0x0406 — метка, оставленная «за
  будущим» в 1.15д), `WorldReply` (0x0408), `SubtreeReport` (0x0409). `KERNEL_KINDS` расширяется; владельческих
  видов не прибавляется.
- `kernel/channels/requests.py` (новый) — `RequestBox` (ящик одного запроса на `Mailbox`: перепись, дедлайн, две
  тропы), `Responder` (отложенный ответчик обработчика), `RequestDispatcher` (приём запроса в потоке читателя: мне /
  переслать; постановка обработчика; отправка ответа; приём ответа — в ящик либо по маршруту), реестр обработчиков
  видов запросов `register_request_handler(kind, handler, *, threaded=False)` — по образцу `register_wave_handler`;
  закрыт для модулей. Файл — второе и последнее узаконенное место поточной тропы рядом с `ack_thread.py`
  (исключение линтера `rules_imports.py` расширяется на один файл, не снимается).
- `kernel/channels/routing.py` (новый) — `SubtreeTable`: «идентичность мира → канал вниз», своя идентичность,
  идентичность соседа у каждого канала, доклады вверх при изменениях; решение `route(world) → SELF | channel | UP | None`.
- `kernel/channels/manager.py` — `kernel_request_async(kind, payload=None, *, scope, target=None, deadline=None,
  reply=True) → RequestOutcome`; поточный двойник `request_from_thread(...)` (зовётся только из `kernel/world_lock/`
  и `kernel/acts/builtin/global/`); швы: присоединение канала → доклад поддерева, отсоединение → доклад, приём
  `SubtreeReport` → таблица и пересылка вверх; `debug_snapshot` показывает карту поддерева.
- `kernel/channels/node.py` — единица с телом по ссылке (`unit.is_pending`) больше не выбрасывается: отдаётся задаче
  цикла на достройку (§2.9); у канала — признак «сосед на этой машине» (из плана заказа у канала вниз, из доклада
  родителя у канала вверх) и режимы укладки по нему.
- `kernel/world_lock/manager.py`, `ack_thread.py` — семь волн `world_lock.*` становятся видами запросов (§2.7);
  `AckCollector` и `_pending` исчезают в `RequestBox`; `FreezeHolder` остаётся (владелец замка, не транспорт), его
  очередь команд — `Mailbox`.
- `kernel/snapshots/manager.py` — `note_frozen_frame` / `wait_frozen_frames` на `Mailbox` (тот же примитив, своя
  семантика «кадры по токену»); `materialize.py` — отложенное тело из линии ребёнка: `make_binary_deferred_async`
  получает источник «мир-владелец» и строит чанк с удалённым телом (§2.8) вместо отказа; `facts.py` — режим
  `PROCESSES_ALL` питается запросом перечня процессов (§2.10).
- `kernel/blocks/` — тело, читаемое окнами по вызываемому, которое даёт вызывающий (§2.8): новая подложка блока, не
  новый класс чанка; размещение `remote` у `BodyLocation`.
- `kernel/serialization/structural/modes.py`, `kernel/channels/node.py` — форма тела «файл по ссылке с удержанием»
  между процессами одной машины (§2.9).
- `kernel/globals/`, `kernel/acts/builtin/global/requests.py` — заявка корню на запросах (§2.11): новый транспорт
  `RequestLayerTransport(RootRequestTransport)`, `BroadcastRequestTransport` удаляется вместе с волной.
- `kernel/settings.py` — `REQUEST_SETTING_SPECS` (§2.12); `globals_request_resend` снимается.

### 2.2 Объекты (зона 0x0400; одна текущая версия у каждого — ТЗ 1.15 §1 п.32)

| метка | объект | поля |
|---|---|---|
| 0x0406 `WorldRequest` | запрос | `request_id` (16 байт, как жетон лока), `initiator` (идентичность мира-инициатора — кортеж, как `KEY_WORLD` у лока), `scope` (`tree` / `world` / `root`), `target` (идентичность мира при `world`, иначе `None`), `kind` (строка вида, как у волны), `payload` (значение 078), `deadline` (длительность, секунды — у получателя она же потолок работы обработчика), `reply` (булево: ждут ли ответа; `False` — получатель не отвечает, ящика нет) |
| 0x0408 `WorldReply` | ответ | `request_id`, `initiator` (адрес ответа — по нему транзитный узел ведёт ответ по маршруту), `world` (кто отвечает), `forwarded` (скольким каналам переслал запрос — доклад для переписи; у `world` всегда 0), `result` \| `error` (текст класса и причины; ровно одно из двух) |
| 0x0409 `SubtreeReport` | доклад о поддереве | `world` (кто докладывает), `worlds` (кортеж идентичностей миров поддерева докладчика, включая его самого; у доклада родителя ребёнку — только он сам), `event` (`attached` / `detached`), `same_machine` (булево: сосед — процесс на той же машине; ложь — через стенку контейнера) |

Запрос и ответ — **адресные ядерные объекты** (как `CaptureCommand` / `ChildFrame`), не волны: дедуп по номеру волны
им не нужен — путь однозначен. Транзит:
- `tree` — во все стороны: каждый узел пересылает запрос во все свои каналы с объектами, **кроме того, откуда он
  пришёл** (вверх и вниз — как волна и как «замри» сегодня), и докладывает число пересылок в `forwarded` своего ответа.
  Перепись инициатора: ожидаемое = число каналов, в которые он отправил, + Σ `forwarded` по пришедшим ответам.
- `world` — по таблице (§2.5): `route(target)`; `SELF` — исполнить; канал — переслать; `UP` — вверх; `None` (корень
  и не знает) — ответ инициатору `error = NoRouteError` без ожидания дедлайна.
- Ответ едет к инициатору адресно: узел, получивший `WorldReply`, — инициатор → в ящик; иначе → `route(initiator)`
  (`UP`, если инициатор не в поддереве; общий предок знает оба плеча). Ответ, для которого маршрута нет (поддерево
  инициатора отвалилось), выбрасывается с INFO `channels.reply_unroutable`.
- Охват «мои дети» не заводится: клиента у него нет (§8 п.1).

Адрес корня — охват `root` (уточнение при коде части В): «вверх, пока есть канал вверх», у корня — себе; запрос
корню, пришедший сверху, — `NoRouteError`. Вычислять идентичность корня из хранилища глобальных нельзя: у
контейнерного ребёнка своё хранилище и свой «корень» хранилища, а не дерева.

### 2.3 Примитив `Mailbox` — слой `sync/` (новое; вердикт §8 п.2)

Почтовый ящик с двумя тропами побудки: кладут из любого потока (`post(item)`), ждут **либо** из потока (`wait(predicate,
sanity, deadline)`), **либо** из цикла (`wait_async(predicate, sanity, deadline)`) — предикат получает сам ящик, ожидание
квантами по Правилу 3 (sanity + квант, вечного ожидания нет), истёкший дедлайн — `False`, не исключение (как
`AckCollector.wait_for`). Внутри: `ConcurrentQueue` входящих, `ManualResetEvent` (поточный этаж), `AsyncManualResetEvent`
с `set_from_thread(loop)` (цикл известен — `loop` передан при создании или `attach_loop(loop)` позже; цикла нет —
только поточная побудка). `drain()` — забрать всё пришедшее (разбирает ждущий, состояние счёта — у владельца, не у
ящика: гонок по построению нет, как у `AckCollector`). Имя — обязательный параметр, как у всех примитивов слоя.
Ящик не знает ни о запросах, ни о ядре; на нём стоят: `RequestBox` (ответы), `FreezeHolder` (команды держателю),
`note_frozen_frame`/`wait_frozen_frames` (кадры замера по токену). Чего в примитиве нет: приоритетов, потолка (потолок —
у владельца), таймера самоочистки.

### 2.4 Ящик запросов — `RequestBox`

Один ящик на запрос; живёт в `ReadWriteDict` менеджера каналов «номер запроса → ящик» (у лока сейчас — одно поле
`_collector` и словарь `_pending`; у запросов — много одновременных). Устройство — `AckCollector` без знания о фазах
лока, поверх `Mailbox`:

- `offer(reply, source)` из потока читателя → `mailbox.post`; перепись считает инициатор при разборе: ожидаемое =
  отправлено + Σ `forwarded`; для `world` — ровно один; готово, когда пришедших = ожидаемым.
- **Дедлайн** — длительность от отправки; истёк → `missing` = миры без ответа: источники каналов без единого ответа
  плюс миры, доложенные в чьём-то `forwarded`, но не ответившие (как `AckCollector.missing_worlds`, по источнику, не
  по имени канала).
- Две тропы: `wait_async` (цикл живой) и `wait_from_thread` (инициатор держит `KernelLock` — лок; тело акта
  глобальных). Ящик не знает, какой тропой его ждут.
- Ответ на незнакомый номер (ящик закрыт по дедлайну, уже снят) — тишина с INFO `channels.late_reply` (как
  `world_lock.stale_release`); поздний ответ штатен.
- Потолок живых ящиков — настройка (§2.12); превышение — `RequestBoxLimitError` у инициатора (не у дерева).
- `RequestOutcome(replies: {world: result | error}, missing: (world…))` — `error` в `replies` — текст; инициатор
  различает по типу значения (`ReplyError` — крошечный класс-обёртка текста, чтобы результат-строка не путался с ошибкой).

### 2.5 Адресная доставка — `SubtreeTable` и доклады

- У каждого мира — своя идентичность (`world_identity_value` менеджера лока; переезжает к менеджеру каналов как
  `world_identity` — лок зовёт его; одно место правды). Таблица: «идентичность → канал вниз, в чьём поддереве этот
  мир» (`ReadWriteDict`); множество «все миры моего поддерева» — производное от таблицы плюс я.
- **Доклады — при присоединении канала, в обе стороны, одним объектом:** ребёнок в канал вверх —
  `SubtreeReport(attached, worlds=своё поддерево)`; родитель в новый канал вниз — `SubtreeReport(attached,
  worlds=(я,), same_machine=по плану заказа)`. Доклад, пришедший **с канала вверх**, в таблицу не идёт: он задаёт
  `peer_identity` и `same_machine` канала вверх (так ребёнок узнаёт родителя и то, что тела можно слать ссылкой).
  Доклад **снизу**: `peer_identity` канала (первый доклад), таблица дописывается всеми `worlds`, доклад
  **пересылается вверх** (до корня — у корня полная карта сети; вердикт §8 В2 (а): карты вниз нет). Отсоединение
  канала вниз (включая смерть по EOF и падение потока) — доклад `detached` с перечнем миров того поддерева вверх,
  строки из таблицы снимаются. Доклады — в потоке читателя, таблица — без замка ядра (читатель `KernelLock` не
  берёт никогда).
- **Решение на узле** `route(world)`: `world == своя` → `SELF`; есть в таблице → канал; нет и канал вверх есть →
  `UP`; нет и я корень → `None`.
- Гонка «мир появился после доклада» легальна: запрос к ещё не доложенному миру получает `NoRouteError`, клиент
  повторяет — единственная форма ретрая, которую слой признаёт (маршрут, не работа).
- Перепись `tree` по таблице не ходит (ей достаточно `forwarded`): таблица — для `world` и для маршрута ответов.
- Таблица — живое состояние: в снимок не входит, при загрузке не читается; после восстановления дети присоединяются
  заново и докладываются (вердикт §8 В1).

### 2.6 Диспетчер и обработчики

- Приём `WorldRequest` в потоке читателя (`register_object_handler(WorldRequest, …)`): по охвату — переслать
  (`tree`: все каналы с объектами, кроме источника; `world`: по `route`) и/или исполнить у себя; у `tree` исполняет
  каждый узел, у `world` — только `SELF`.
- **Обработчик обычный** (`threaded=False`): `async handler(request, source) → result` — задача цикла с отсоединённым
  контекстом (`schedule_or_defer_kernel_task`, как локальное событие волны), под потолком `request.deadline`
  (истёк — ответ `error = RequestDeadlineError`, задача отменяется); вернул — диспетчер шлёт `WorldReply(result,
  forwarded)`; упал — `WorldReply(error)` и WARNING `channels.request_handler_failed`; незнакомый вид — `error` и
  WARNING `channels.unknown_request` (рассинхрон версий миров); `reply=False` — ответа нет, ошибки — только в оповещения.
- **Обработчик поточный** (`threaded=True`): `handler(request, source, responder)` в потоке читателя, сам решает,
  когда и из какого потока ответить: `responder.reply(result=…)` / `responder.reply(error=…)` — из любого потока и в любой
  момент (грант арбитра — из такта протухания; «залочился» — из потока-держателя после пересылки); пересылку `tree`
  для поточного обработчика делает **он** (`responder.relay(channels) → n`, как `relay=False` у волны: держатель
  пересылает «замри» уже под замком и докладывает ровно это число) — иначе пересылает диспетчер. Поточный обработчик
  обязан не ждать и не брать `KernelLock` (правило читателя).
- Отправка: `WorldReply` — `send_object_to` в канал по `route(initiator)`; запрос инициатора — `send_object_to` в
  перечень каналов (`tree`) или один (`world`).
- Приём `WorldReply`: `request_id` в ящиках → `offer`; иначе → `route(initiator)` (пересылка); `SELF` без ящика →
  INFO `channels.late_reply`.

### 2.7 Мировой лок на запросах — что меняется и что нет

- Не меняется: арбитр и его атомарные операции; `GrantToken` и дедлайны; поток-держатель `FreezeHolder` (берёт
  замок первым действием, отпускает последним, пересылает «замри» детям сам и докладывает `forwarded` уже под замком
  — перепись точна по построению); самоотпуск; реестр операций «делай X»; `_run_locked(..., local,
  abort_on_incomplete)` и `LockedOutcome`; инвариант таймаутов; двери `kernel_world_lock_acquire_async` /
  `kernel_world_lock_release_async` / `kernel_check_activities_exist_long_atomic` и их сигнатуры.
- Виды запросов вместо волн:

| вид | охват | кто обрабатывает | ответ |
|---|---|---|---|
| `world_lock.freeze` {token, self_release} | `tree`, поточный | держатель: замок → `responder.relay(targets)` → `reply(result={world}, forwarded=n)` | «залочился» |
| `world_lock.do` {token, operation, arguments} | `tree`, поточный | держатель с этим токеном: исполнить → `reply(result \| error)`; мир **без** держателя этого токена — сразу `reply(error=NotFrozenError)` (сегодня молчит; перепись ждала бы его до дедлайна) | «сделано» |
| `world_lock.thaw` {token} | `tree`, поточный | держатель: отпустить → `reply(result={world})`; без держателя — `error` сразу | «разлочился» |
| `world_lock.request` {token, deadline, world} | `world` → корень, обычный | арбитр: свободно — ответ сразу; занято — ответчик хранится в очереди арбитра, ответ при выдаче (из `_deliver_grant`, такта протухания) | грант (отложенный) |
| `world_lock.release` {token} | `world` → корень, обычный | арбитр; чужой или протухший токен — `error` (сегодня — WARNING у корня и тишина у просителя) | подтверждение |
| `world_lock.withdraw` {token} | `world` → корень, обычный | арбитр; ответчик ждущего запроса снимается с ответом `error=Withdrawn` | подтверждение |
| `world_lock.expired` {token, world} | `world` → инициатор, `reply=False` | инициатор: INFO `world_lock.child_expired` (если фазы нет) | нет |

- `_run_locked`: `request_from_thread(freeze)` с дедлайном `world_lock_ack_deadline` → перепись готова / `missing` →
  `do` с остатком дедлайна операции → `local` → `thaw` с `world_lock_ack_deadline`. Ожидание — тропа ящика из потока
  цикла под `KernelLock` (луп стоит намеренно, как сейчас). `_collector` и `_pending` удаляются: ящик просителя гранта
  живёт до `queue_timeout` (дедлайн запроса `request` = `queue_timeout`; не дождался → `withdraw`, как сейчас).
- `expired` — запрос без ответа инициатору (идентичность инициатора известна держателю из `request.initiator`).
- `ack_thread.py`: `AckCollector` удаляется (его тело — `RequestBox` и перепись), `FreezeHolder` остаётся, его очередь
  команд и сигнал — `Mailbox`; файл остаётся узаконенным местом поточной тропы вместе с `requests.py`.
- Все contract-тесты и стенд лока 1.15а и freeze 1.15д остаются зелёными без правок смысла (меняется только то, как
  `Peer` изображает мир: объектами `WorldRequest`/`WorldReply` вместо волн; хелперы опоры `wave()`/`wave_from` →
  `request()`/`request_from`/`reply()`) — это и есть критерий, что переписан транспорт, а не поведение.

### 2.8 Тело чанка у другого мира — чтение окнами по запросам

- Вид запроса `chunks.read_window`: `payload = {chunk: id чанка (текст), offset, size}`, охват `world` (владелец —
  идентичность мира из заголовка вложенного кадра `FrameHeader.world`, где лежит запись тела). Обработчик у владельца
  (обычный): `kernel_find_chunk_anywhere_atomic(id)` → `chunk.read_async(offset, size)` → `result = bytes` (ответ не
  больше окна — настройка §2.12; просьба больше окна — `error`). Чанка нет (мир пожил, сообщение удалено) → `error =
  ChunkNotFoundError` — честный отказ; читатель делает чанк ошибочным (как при `missing_body = corrupted`).
- У инициатора: отложенное тело из линии ребёнка материализуется **блоком с удалённой подложкой**: не новый класс
  чанка (поверхность чтения чанка — одна), а третья подложка у менеджера блоков рядом с «свой файл» / «чужой файл»:
  `kernel_create_block_from_remote_async(size, head, fetch, *, name)` — `fetch(offset, size) → bytes` (корутина)
  даёт вызывающий (подсистема снимков — она знает мир, id чанка и зовёт `kernel_request_async`); менеджер блоков о
  каналах и мирах **не знает** (он стартует раньше их). Категория — вечно холодный, шапка — из записи тела
  (`DeferredPayload.head`), `try_read` на шапке мгновенен, за шапкой — `None`; `kernel_read_block_async` → `fetch`
  окнами; нагрев — копирование окнами в своп (как нагрев из файла) → обычный холодный блок в собственном файле;
  вместо отпечатка файла — пара «размер, знак тела» из записи: расхождение размера в ответе → блок ошибочный.
  Размещение `BodyLocation.placement = 'remote'` (`PLACEMENT_REMOTE`, четвёртое), путь — `None`, подсказка — `name`.
  Чем это не дубль: `DetachedBinaryChunk`/`FileBody` — для процесса **без** ядра (воркер), здесь ядро есть и блок
  нужен настоящий (температура, своп, флаг ошибочности).
- Снятие ограничения п.34: `make_binary_deferred_async` в материализации при отсутствии тела в коллекции и наличии
  мира-владельца (запись `CHILD_FRAME` даёт id комнаты → идентичность из заголовка кадра ребёнка) строит удалённый блок
  вместо `refuse`/`corrupted`; политика `missing_body` действует, только если владельца уже нет (`route` → `None` или
  `NoRouteError` на первом же окне).

### 2.9 Тела между процессами одной машины — файл по ссылке с удержанием

- Правило 010 «канал миров возит тела байтами» пересматривается (п.38; вердикт §8 В3): между процессами **одной
  машины** (не через стенку контейнера) тело из собственного файла системы (своп, blob) едет **ссылкой на файл под
  удержанием**: `encode_message_async` уже возвращает скоупы (`holds`) — канал их сегодня выбрасывает; теперь писатель
  держит их в словаре «id сообщения → скоупы» до подтверждения; получатель с ядром достраивает единицу (`unit.is_pending`
  → задача цикла → `unit.resolve_async()`; сегодня единица выбрасывается с WARNING), блок рождается **копией**
  (`kernel_create_block_from_file_async(path, want_cold=True)`, своп чужого ядра ссылкой не берётся — концепт 010
  сохраняется) и шлёт запрос `bodies.adopted` (`world` → `peer_identity` канала-источника, `payload = {message: id}`,
  обычный обработчик у отправителя: отпустить скоупы, `result = True`). Нет подтверждения к дедлайну → скоупы
  отпускаются с WARNING `channels.body_hold_expired` (файл мог уехать в своп позже — получатель увидит отпечаток и
  сделает чанк ошибочным; потеря честная, не молчаливая). Жетон — id сообщения; новых жетонов нет.
- Где решается «одна машина»: `same_machine` канала — у канала вниз из плана заказа (`RemotePlan.isolation ==
  process`), у канала вверх из доклада родителя (§2.5). `PackModes` канала: процесс на одной машине — `own_file_body
  = BODY_FILE_REF` с порогом `channel_body_file_ref_threshold` (меньше порога — байтами: маленькое тело дешевле
  скопировать, чем держать); контейнер и до доклада — `BODY_BYTES` как сейчас.
- Снимается запрет `modes.py` «ссылка на собственный файл — только процессу без ядра»: условие становится «адресат с
  ядром — только под удержанием с подтверждением» (режим `RECIPIENT_PROCESS_WITH_KERNEL` + `BODY_FILE_REF` требует
  `hold_until_adopted=True`); режим `durable_storage` не меняется.
- Доставка тел контейнерному ребёнку (1.15д, четыре режима) — не меняется; снимок при старте процессному ребёнку —
  как сейчас (пути blob, диск общий, blob система не удаляет).

### 2.10 Перечень процессов сети

- Вид запроса `processes.list`, охват `tree`; обработчик у каждого мира (обычный) — `sys.process.list(('parent',
  'path'))` своего процесса плюс `rooms.child_pids()`; ответ — кортеж `ProcessInfo` своего мира; инициатор складывает
  по мирам (`{world: (ProcessInfo…)}`). `FactsCollector` режима `all`: такт таймера (задача цикла вне замка) шлёт
  запрос с дедлайном не больше периода такта; слепок несёт, что собралось, плюс перечень неответивших миров — WARNING
  `snapshots.facts_partial` (вердикт §8 В4 (а): факты — наблюдение, кадр ждать не должен). Запись `PROCESS` кадра не
  меняется (режим перечня, pid, имя, жетон, родитель, путь) — мир-источник пишется в имя (`world:<идентичность>` —
  как `WORLD_NAME_PREFIX` сейчас).
- Второй потребитель — отладочная панель (`debug_snapshot` менеджера каналов показывает карту поддерева).

### 2.11 Заявка корню на толстый кусок глобальных — на запросах (вердикт §8 п.1)

- Сегодня: `BroadcastRequestTransport` — волна `globals.fat_request` вверх, корень кладёт во входящие своего
  хранилища, фон корня обслуживает и пишет ответ на доску в сегменте; ребёнок крутится в `_wait` и раз в
  `globals_request_resend` шлёт заявку снова (волна бест-эффорт). Это ручной «запрос с ответом».
- Теперь: `RequestLayerTransport(RootRequestTransport)` — `request_fat` у ребёнка: `request_from_thread('globals.fat',
  scope=world, target=корень, payload={store, pid, token, need}, deadline=request_deadline)` из потока акта (замка
  ядра не берёт — тропа ящика); у корня — как сейчас, во входящие (без транспорта). Обработчик у корня — поточный с
  отложенным ответчиком: заявка во входящие хранилища вместе с ответчиком; фон корня, обслужив заявку (слот доски
  заполнен: `FAT_READY` / `FAT_REFUSED`), отвечает `result = статус`. Ребёнок: ответ пришёл → читает доску, как сейчас
  (`_fat_answer`); дедлайн истёк без ответа → заявка повторяется (идемпотентно: у заявителя одна заявка — как сейчас
  дедупит корень), `NoRouteError` → `GlobalStoreStateError` «корень недоступен». Доска и `pool_mutex` не меняются —
  ответ по-прежнему **в сегменте** (когерентен физикой), запрос лишь будит корень и приносит статус; `resend` из
  `_wait` и настройка `globals_request_resend` снимаются; `FAT_REQUEST_WAVE`, `fat_request_payload`,
  `_send_fat_request`, `_on_fat_request_wave`, `set_request_sender` снимаются; `offer_fat_request` /
  `take_fat_requests` получают ответчик рядом с заявкой.
- Стенды и contract-тесты заявок 1.8 (`tests/contract/kernel/global_variables/`, стенд процессных комнат с
  толстыми кусками) — зелёные без правки смысла (меняется только транспорт в опоре, если она его изображала).

### 2.12 Настройки ядра (`kernel/settings.py`, `REQUEST_SETTING_SPECS`)

- `request_deadline` — умолчание длительности ожидания ответов (секунды): **19.92**. Замерший мир отвечает на чужие
  запросы только после «отомри», а стоит он до самоотпуска, поэтому умолчание обязано пережить самоотпуск с запасом
  на доставку (вердикт §8 п.9).
- `request_box_limit` — потолок живых ящиков у одного мира: **1992** (тысячи одновременных чтений окон при
  материализации большого снимка легальны; десятки тысяч — утечка клиента).
- `request_body_window_bytes` — потолок окна `chunks.read_window`: **16 МиБ** (тот же предел, что
  `snapshot_container_inline_chunk_bytes`: одна единица транспорта разумного размера).
- `channel_body_file_ref_threshold` — с какого размера тело между процессами одной машины едет ссылкой: **2 ×
  `transport_read_chunk_bytes`** (меньше — копировать дешевле).
- `channel_body_hold_deadline` — сколько отправитель держит файл до подтверждения: **= `request_deadline`**
  (отдельная настройка, потому что это удержание своп-файла, а не ожидание ответа).
- Инвариант при валидации (рядом с инвариантом самоотпуска): `request_deadline > world_lock_self_release +
  world_lock_ack_deadline`, иначе отказ старта с формулой и значениями.
- Снимается: `globals_request_resend`.

### 2.13 Новые и изменённые функции ядра

- `KernelChannelManager.kernel_request_async(kind, payload=None, *, scope, target=None, deadline=None, reply=True) →
  RequestOutcome`; `request_from_thread(...)` (только ядру, из потока, не из цикла); `register_request_handler(kind,
  handler, *, threaded=False)`; `route(world)`; `world_identity` / `world_identity_value` (переезжают от лока);
  `subtree()`; у `WorldChannel` — `peer_identity`, `same_machine`.
- `KernelBlockManager.kernel_create_block_from_remote_async(size, head, fetch, *, name)`; у `BodyLocation` —
  размещение `remote` (`PLACEMENT_REMOTE`).
- Менеджер лока: `_run_locked`, арбитр, двери — без изменения сигнатур; `_on_*` обработчики волн становятся
  обработчиками запросов; `_pending` и `_collector` удалены.
- `FactsCollector` режима `all` — через запрос; `SnapshotUnpackContext.make_binary_deferred_async` — источник
  «удалённый мир»; `KernelSnapshotManager.note_frozen_frame` / `wait_frozen_frames` — на `Mailbox` (сигнатуры те же).
- `sync.mailbox.Mailbox` (§2.3).
- Ошибки (`kernel/channels/errors.py`): `RequestError(ChannelError)`, `NoRouteError`, `RequestBoxLimitError`,
  `RequestDeadlineError`, `ReplyError` (обёртка текста ошибки в `replies`); у лока — `NotFrozenError(WorldLockError)`.

## 3. Contract-тесты — пишутся ДО кода (`tests/contract/sync/test_mailbox.py`, `tests/contract/kernel/process_rooms/requests/`, стенды `tests/stand/requests/`)

Опора — `Peer` на каналах в памяти (`memory_endpoint_pair`): `Peer` видит `WorldRequest` единицей и отвечает
`WorldReply` руками; второго ядра в процессе нет — сторона «получатель запроса» проверяется отдельно (ядро с каналом
вверх, `Peer` шлёт запросы, ловит ответы), как в тестах каскада. Хелперы опоры: `request(kind, **payload)`,
`reply(request, result=…, forwarded=…)`, `Peer.is_request(unit, kind)`, `Peer.is_reply(unit)`, `subtree_report(...)`.

0. **`Mailbox`** (слой): post из потока → `wait` в потоке по предикату; post из потока → `wait_async` в цикле
   (`set_from_thread`); дедлайн → `False`; `sanity` «нет» → `WaitExhaustedError`; `drain` отдаёт всё по порядку; без
   цикла — только поточная тропа; тест изоляции слоя (`test_layer_isolation`) видит новый файл.
1. **Запрос дереву с переписью**: два канала вниз, оба ответили с `forwarded=0` → `replies` по мирам, `missing` пуст;
   один молчит → по дедлайну `missing` = его источник; `Peer`-ребёнок докладывает `forwarded=2` и присылает три ответа
   (свой и двух «внуков») → готово раньше дедлайна; прислал два → по дедлайну `missing` называет недоложившего внука по
   идентичности (как `missing_worlds`); ответ после закрытия ящика — INFO `channels.late_reply`, не падение; у ядра с
   каналом вверх `tree`-запрос ушёл и вверх, и вниз, кроме источника.
2. **Получатель**: ядро с каналом вверх получает `WorldRequest(tree)` вида с обычным обработчиком → `WorldReply` с
   `result` и `forwarded` = число своих каналов, кроме источника; обработчик упал → `error` и WARNING
   `channels.request_handler_failed`; обработчик дольше дедлайна → `error = RequestDeadlineError`; незнакомый вид →
   `error` и WARNING `channels.unknown_request`; `reply=False` → ответа нет; поточный обработчик с отложенным
   ответчиком — ответ из другого потока позже; `responder.relay` пересылает и возвращает число.
3. **Адресная доставка**: три уровня (`Peer` играет внука за каналом ребёнка): доклад `attached` при присоединении
   дошёл до корня с полным перечнем; доклад родителя вниз задал `peer_identity`/`same_machine` канала вверх у ребёнка;
   `route` у корня: себя → `SELF`, внука → канал ребёнка, чужое → `None` и ответ `NoRouteError` инициатору без
   ожидания дедлайна; у середины: неизвестное → `UP`; отсоединение канала ребёнка (атомарное и по EOF) → доклад
   `detached` вверх и таблица без поддерева; ответ инициатору из поддерева — по таблице, ответ инициатору сверху —
   вверх; `world` к корню из ребёнка идёт вверх и исполняется у корня.
4. **Ящики**: потолок `request_box_limit` → `RequestBoxLimitError`; дедлайн считается от отправки; поточная тропа —
   `request_from_thread` из `spawn_thread`, пока цикл теста стоит (как в тестах лока); `kernel_request_async` из цикла.
5. **Лок на запросах**: весь `tests/contract/kernel/world_lock/` и `tests/contract/kernel/snapshots/test_freeze.py`
   зелёные с `Peer`, говорящим `WorldRequest`/`WorldReply` (единственная правка тестов — транспорт `Peer`); новое:
   незамерший мир отвечает на `do`/`thaw` ошибкой сразу; `release` чужим токеном — `error` у просителя; грант как
   отложенный ответ; `expired` без ящика; AST-тест поточной тропы расширен на `requests.py`; `AckCollector` и
   `_pending` в коде отсутствуют (тест-грепом по модулю).
6. **Кадры замера на `Mailbox`**: `test_freeze` (сторона держателя) зелёный без правок.
7. **Чтение окнами**: `chunks.read_window` у владельца — байты окна холодного чанка без подъёма в ОЗУ; просьба больше
   окна → `error`; чанка нет → `ChunkNotFoundError`; у инициатора — блок с удалённой подложкой: `read_async` собирает
   тело окнами через `fetch`, `try_read` на шапке мгновенен, за шапкой — `None`; размер в ответе разошёлся → блок
   ошибочный; нагрев — копия в своп, дальше чтение локальное, `body_location` → `own_file`; `fetch` упал (владелец
   ушёл) — чтение падает диагностируемо, чанк ошибочный; `BodyLocation.placement == 'remote'`.
8. **Снятие п.34**: материализация у родителя снимка, в чьей линии ребёнка тело отложено, — чанк с удалённым телом,
   `world_view` после вливания читает его байты через `Peer`-владельца; владельца нет (`NoRouteError`) → политика
   `missing_body` как в 1.15в.
9. **Файл по ссылке с удержанием**: канал с `same_machine` и телом больше порога → единица с `BODY_FILE_REF`, скоупы у
   отправителя открыты (`kernel_get_swap_state_atomic().held`); получатель достроил единицу, создал блок копией
   (`own_file`, холодный) и ответил `bodies.adopted` → скоупы закрыты; подтверждения нет → по
   `channel_body_hold_deadline` закрыты с WARNING `channels.body_hold_expired`; канал без `same_machine` — байтами
   всегда; тело меньше порога — байтами; `PackModes(process_with_kernel, own_file_body=file_ref)` без
   `hold_until_adopted` — `PackModesError`.
10. **Перечень процессов сети**: `processes.list` по дереву с `Peer`-ребёнком → слепок фактов режима `all` содержит
    процессы ребёнка под именем мира; ребёнок молчит → слепок без него и WARNING `snapshots.facts_partial`.
11. **Заявки глобальных на запросах**: `tests/contract/kernel/global_variables/` зелёные без правки смысла; новое: у
    ребёнка заявка уходит `WorldRequest('globals.fat', world → корень)`, ответ `FAT_READY` → чтение доски; ответа нет
    к дедлайну → повтор заявки, не бесконечный спин без заявки; `NoRouteError` → `GlobalStoreStateError`; корень
    отвечает после обслуживания фоном; `globals_request_resend` в настройках отсутствует (валидатор отвергает ключ).
12. **Стенды на процессах** (`tests/stand/requests/`): три уровня настоящих процессов — доклады поддеревьев дошли
    до корня, адресный запрос внуку и обратно; чтение тела чанка из внука окнами; тело файлом по ссылке между
    процессами (скоупы открыты → закрыты по подтверждению); контейнерный стенд (пробная ветка, включающая
    `container_enabled` у себя) — байты через стенку; `SIGSTOP` внука — запрос дереву собран с `missing` = внук.
13. **Старые стенды**: `tests/stand/world_lock/`, `tests/stand/snapshots/test_freeze_stand.py`,
    `tests/stand/snapshots/test_nesting_stand.py`, стенд глобальных с толстыми кусками, `tests/stand/process_rooms/` —
    зелёные без правок.
14. **Golden**: транспорт — по единице каждого нового вида (`tools/golden_transport.py`).

## 4. Чего в подэтапе нет

Запросы от модулей (дверь контекста) — вердикт §8 В6: нет; охват «мои дети» (клиента нет); очереди, приоритеты,
повторы на уровне слоя; доставка между машинами по сети (другой транспорт — после фазы 1); сжатие тел; изменение
формата кадра (запись тела не меняется: удалённый источник — свойство блока, не записи); хранилище снимков и всё, что у
модуля трассировки; пересмотр паузы и зеркалирования глобальных (остаются волнами — они и есть «громкое без ответа»);
ссылка на blob снимка без копии (§8 В3 (в) — отдельно, с модулем трассировки).

## 5. Чеклист «перед сдачей»

1. `CURRENT.toml`: `area = "kernel"`, `tz = "TZ_phase1_15e_requests_layer"`; модулей заход не трогает.
2. Contract-тесты §3 написаны и закоммичены ДО кода каждой части §9; падавшие чинились в коде.
3. Чеклисты `sync-primitives`, `kernel` §16, `kernel-lock` §13, `snapshots` §9, `serialization`, `block-manager`,
   `globals-manager`; аттракторы §7.
4. Поток читателя канала `KernelLock` не берёт (приём запроса, доклады, таблица, ящик — без замка; обычный обработчик
   — задача цикла с отсоединённым контекстом; поточный — без ожиданий).
5. Ни одного нового вида волны; ни одной новой очереди вне `WorldChannel`; `AckCollector`, `_pending` лока,
   `BroadcastRequestTransport`, `FAT_REQUEST_WAVE`, `globals_request_resend` удалены, не продублированы; ручных
   циклов «очередь + событие + дедлайн» в ядре не осталось — все на `Mailbox`.
6. Записка §10; навыки `sync-primitives` (новый примитив), `kernel-lock` (§7–§9 переписать под запросы), `snapshots`
   §4б (п.34 снят), `serialization` (формы тела между процессами), `block-manager` §7 (удалённая подложка),
   `globals-manager` (заявка на запросах); каталог событий — без изменений (новых событий нет); отчёт
   `phase1_15e_report.md` по форме `general-coding` §11; список правок канона §6 — в чат текстом «было → стало»;
   линтер, реестры, golden, SPDX, сторож; прогон 3.11 / 3.13 / 3.13t.

## 6. Расхождения с каноном, закрываемые этим ТЗ (правит архитектор после кода, по тексту исполнителя в чат)

1. Арх 006 — новый примитив `Mailbox` (две тропы побудки, Правило 3).
2. Арх 040 §5а — добавить слои «запросы с ответами» и «адресная доставка по таблицам поддеревьев» рядом с рассылкой;
   «подтверждения мирового лока — тоже волны» → запросы; заявки глобальных корню — запросы.
3. Арх 040 §5б — транспорт исполнительной фазы: запросы вместо волн; `AckCollector` → ящик запросов; поточная тропа
   — тропа ящика; незамерший мир отвечает ошибкой; грант — отложенный ответ.
4. Арх 040 §5 / записка `design_process_rooms.md` §6 — заявка на толстый кусок: запрос корню с поточной тропой, без
   повторной посылки; ответ — по-прежнему на доске сегмента.
5. Арх 075 §3 и таблица объектов в арх бутстрапа — виды `WorldRequest` 0x0406, `WorldReply` 0x0408, `SubtreeReport`
   0x0409; волны `world_lock.*` и `globals.fat_request` снять.
6. Арх 010 («канал миров возит тела байтами») и арх 078 §3 (режимы укладки) — файл по ссылке с удержанием между
   процессами одной машины; байты — через стенку контейнера; своп чужого ядра по-прежнему не источник ссылки.
7. Арх 090 §5–§6 — отложенные тела вложенных кадров достижимы (п.34 снят): удалённая подложка блока; факты режима
   `all` — по запросу дереву, слепок частичный с перечнем.
8. Арх 010 §4 / навык `block-manager` §7 — четвёртое размещение тела `remote` и дверь создания блока с удалённой
   подложкой.

## 7. Аттракторы этого подэтапа (сверх аттракторов навыков)

- **«Сделаю запрос волной с флагом „нужен ответ“»** → у волны путь — всем, у запроса — однозначный; дедуп волн
  запросу не нужен и вреден (повторный `tree`-запрос с тем же номером — ошибка клиента, не эхо).
- **«Ответ пошлю волной — дойдёт»** → ответ адресный: `route(initiator)`; волна-ответ будит каждый мир дерева.
- **«`tree` — это вниз»** → во все стороны, кроме источника: лок морозит все миры, не поддерево.
- **«Таблицу поддеревьев соберу pid-ами»** → pid внутри контейнера — чужое пространство имён; адрес — идентичность.
- **«Таблицу положу в снимок»** → живое состояние каналов; после загрузки дети доложатся сами.
- **«Инициатор под замком подождёт ответа `await`-ом»** → цикл стоит намеренно; тропа ящика из потока.
- **«Поздний ответ — ошибка»** → штатен: INFO и тишина, ящик уже снят.
- **«Напишу свой цикл „очередь + событие + дедлайн“ — он маленький»** → `Mailbox`; пятая копия не нужна.
- **«Ответчик обязан ответить в обработчике»** → грант отвечает через минуты; ответчик — объект, живёт в очереди.
- **«Удалённое тело — новый класс чанка»** / **«менеджер блоков сам спросит мир»** → поверхность чтения одна; новое —
  подложка блока с вызываемым, которое даёт тот, кто знает про миры.
- **«Файл по ссылке — отпущу скоуп после отправки»** → до подтверждения «усыновил» или дедлайна удержания; иначе
  своп уедет под ногами у получателя.
- **«Своп чужого ядра возьму ссылкой — он же на той же машине»** → концепт 010: только копией.
- **«Оставлю `AckCollector` рядом с ящиком „для лока“» / «оставлю волну заявки „на всякий случай“»** → две правды
  одного механизма; ящик — один, транспорт — один.
- **«Ретрай сделаю в слое»** → только `NoRouteError` и истёкший дедлайн клиент повторяет сам, и только там, где
  операция идемпотентна (заявка глобальных, маршрут); остальное — семантика клиента.
- **«Перепишу транспорт и заодно поправлю поведение»** → поведение лока, freeze и заявок не меняется; старые тесты —
  судья.

## 8. Вердикты архитектора (12.10.2026) — вопросы закрыты

Вопросы до старта и ответы:

- **В1. Адрес мира** — идентичность мира (а); таблица маршрутов — живое производное состояние, в снимок не входит,
  после восстановления собирается докладами заново; запрос «в полёте» при снятии теряется легально (090 §5).
- **В2. Доклады о поддереве** — (а) только вверх до корня; таблица — только для адресных запросов и маршрута ответов,
  перепись `tree` — по `forwarded`.
- **В3. Файл по ссылке** — (а): отправитель шлёт ссылку на свой файл под удержанием, получатель копирует файл → свой
  своп окнами, не поднимая тело в ОЗУ, отвечает «усыновил»; (в) blob без копии — отдельно, с модулем трассировки.
- **В4. Факты режима `all`** — (а): частичный слепок с перечнем неответивших, WARNING; кадр ждать не должен.
- **В5. Ящик просителя лока** — один потолок на все ящики.
- **В6. Запросы модулям** — нет.
- **В7. Числа** — по §2.12 (дедлайн поднят до 19.92 по п.9 ниже).

Уточнения по сверке с кодом (все приняты): п.1 `tree` во все стороны, охват «мои дети» убран; п.2 адрес корня
вычислим; п.3 доклад в обе стороны с `peer_identity` и `same_machine`; п.4 отложенный ответчик, две формы обработчиков;
п.5 незамерший мир отвечает ошибкой на `do`/`thaw`; п.6 `reply=False` у запроса; п.7 удалённая подложка блока с
вызываемым от снимков, блоки не знают каналов; п.8 скоупы укладки и `resolve_async` единицы, жетон — id сообщения;
п.9 `request_deadline` 19.92 и инвариант `> self_release + ack_deadline`. Ревизия на дубли: п.1 заявки глобальных —
часть Ж; п.2 `Mailbox` в `sync/`. Требование архитектора: **не сломать сделанное**.

## 9. Части и порядок (каждая: тесты до кода → код → быстрые прогоны → коммит)

- **А** — `Mailbox` в `sync/` (тесты §3 п.0); `FreezeHolder` и `wait_frozen_frames` на нём (§3 п.6 — старые тесты
  зелёные). Самая маленькая и самая рискованная для «не сломать» часть — идёт первой и прогоняется целиком.
- **Б** — объекты 0x0406/0x0408/0x0409, `RequestBox`, `Responder`, диспетчер, реестр обработчиков,
  `kernel_request_async` / `request_from_thread`, `SubtreeTable` и доклады, настройки, golden (§3 п.1–4, 14).
- **В** — лок на запросах: `AckCollector` и `_pending` удалены, опора тестов лока на объектах запросов (§3 п.5).
- **Г** — перечень процессов и факты режима `all` (§3 п.10).
- **Д** — чтение окнами, удалённая подложка блока, снятие п.34 (§3 п.7–8).
- **Е** — тело файлом по ссылке с удержанием (§3 п.9).
- **Ж** — заявка глобальных на запросах (§3 п.11).
- **З** — стенды на процессах (§3 п.12–13), записка §10, навыки, отчёт, полный прогон 3.11/3.13/3.13t, линтер,
  реестры, SPDX, сторож; правки канона §6 — в чат.
