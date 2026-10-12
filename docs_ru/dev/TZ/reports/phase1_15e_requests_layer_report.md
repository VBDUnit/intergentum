<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Отчёт захода 1.15е — слой запросов поверх рассылок

> ТЗ — `docs_ru/dev/TZ/TZ_phase1_15e_requests_layer.md` (переписано под вердикты §8 и утверждено 12.10.2026; части А–З
> §9). Записка — `docs_ru/design/design_snapshots_and_world_lock.md` §10 (10.1–10.7). Маркер `CURRENT.toml` —
> `area = "kernel"` весь заход. Правки канона — только в чат архитектору, дословно «было → стало» (в репозиторий не
> кладутся; вносит архитектор руками). Имя файла отчёта — с суффиксом `requests_layer`: `phase1_15e_report.md` занят
> отчётом 1.15д (буквы отчётов 1.15 сдвинуты на одну относительно букв подэтапов: г → `15d`, д → `15e`).
> Тесты — до кода по каждой части (падали — проходят).

## Сделано

### А. Примитив `Mailbox` (`sync/mailbox.py`) — коммит `1577154`

- `Mailbox(name, *, loop=None, quantum=None)`: `post(item)` из любого потока, `wait(predicate, sanity, deadline, *,
  floor_check=True)` из потока ОС, `wait_async(...)` из цикла, `size()`, `drain()`, `attach_loop(loop)`,
  `debug_snapshot()`; дедлайн истёк — `False`, `sanity` «нет» — `WaitExhaustedError`, поточный `wait` из потока цикла —
  `FloorViolationError` в отладке (`floor_check=False` — осознанный обход, см. Ж). Композиция `ConcurrentQueue` +
  `ManualResetEvent` + `AsyncManualResetEvent`, не новый `WaitablePrimitive`.
- Переведены без изменения поведения: очередь команд `FreezeHolder`, ожидание кадров детей `wait_frozen_frames` /
  `note_frozen_frame`.

### Б. Объекты, ящик, диспетчер, таблица поддерева — коммиты `8cb2da4`, `ece6e3d`

- `kernel/channels/kinds.py`: `WorldRequest` 0x0406, `WorldReply` 0x0408 (с `initiator` — уточнение ТЗ §2.2),
  `SubtreeReport` 0x0409; `kernel/channels/scopes.py`: `SCOPE_TREE` / `SCOPE_WORLD` / `SCOPE_ROOT` (отдельно от
  видов — иначе кольцо импортов с подсистемой снимков, см. «Не сделано/заметки»); `kernel/channels/errors.py`:
  `RequestError`, `NoRouteError`, `RequestBoxLimitError`, `RequestDeadlineError`, `UnknownRequestError`, `ReplyError`,
  `error_text`.
- `kernel/channels/routing.py`: `SubtreeTable` (`add`, `remove_worlds`, `remove_channel`, `route(world, own, uplink)` →
  `ROUTE_SELF` / канал / `ROUTE_UP` / `None`).
- `kernel/channels/requests.py`: `RequestBox` на `Mailbox` (перепись «ожидаемое = отправлено + Σforwarded»),
  `Responder` (`relay`, одноразовый `reply`), `RequestDispatcher` (обычные обработчики — задачей цикла с дедлайном,
  поточные — в потоке читателя; свой ответ — в канал-источник, транзит — по маршруту к инициатору; `late_reply`,
  `reply_unroutable`, `unknown_request`, `request_handler_failed`).
- `KernelChannelManager`: `world_identity` (идентичность хранилища + pid), `route`, `subtree`,
  `register_request_handler(kind, handler, *, threaded=False)`, `kernel_request_async(kind, payload=None, *, scope,
  target=None, deadline=None, reply=True)`, `request_from_thread(..., floor_check=True)`; доклады о поддереве: вверх при
  старте, вниз при присоединении (`same_machine` из плана заказа), пересылка докладов снизу до корня, `detached` при
  отсоединении и закрытии канала; `WorldChannel.peer_identity` / `same_machine`. Настройки `REQUEST_SETTING_SPECS`
  (`request_deadline` 19.92, `request_box_limit` 1992, `request_body_window_bytes` 16 МиБ,
  `channel_body_file_ref_threshold` 2 МиБ, `channel_body_hold_deadline` 19.92; инвариант `request_deadline >
  world_lock_self_release + world_lock_ack_deadline`).

### В. Мировой лок на запросах — коммит `ea1eae2`

- Такты «замри» / «делай X» / «отомри» — запросы дереву поточной тропой (`request_from_thread`, охват `tree`);
  поточные обработчики, `FreezeHolder(manager, request, channel, responder)` пересылает «замри» через ответчик и
  отвечает «залочился» с `forwarded`; «делай X» — результат / текст ошибки; незамерший мир — `NotFrozenError` в ответе;
  «отмер» — запрос `expired` без ответа обратным путём. Грант / освобождение / отзыв — адресно корню (охват `root`);
  грант — отложенный ответ арбитра (`_waiting`: токен → ответчик); корень сам себе — `_LocalGrant` без запросов.
- Сняты: `AckCollector`, `_pending`, `_collector`, `send_wave` (тест в `test_settings_and_layout.py` стережёт);
  `CARRIER_DEADLINE_CEILING` переехал в `world_lock/model.py` (кольцо импортов).
- Опора тестов лока (`tests/contract/kernel/world_lock/_support.py`) говорит объектами запросов; старые тесты и стенды
  зелёные без правки смысла.

### Г. Перечень процессов сети — коммит `89ebdc7`

- `kernel/snapshots/facts.py`: `PROCESSES_REQUEST = 'processes.list'`, обработчик `list_processes_async`
  (регистрируется в `KernelSnapshotManager._start`), `_network_processes_async` — запрос дереву из такта сборщика
  (дедлайн — не больше периода и `request_deadline`), ключи `(мир, pid)`, имена `world:<идентичность>/<имя>`,
  WARNING `snapshots.facts_partial` при молчавших / недошедших / ошибках в ответах.

### Д. Тело чанка у другого мира (снятие п.34) — коммит `ce120e0`

- `kernel/blocks/model.py`: `PLACEMENT_REMOTE = 'remote'` (четвёртое в `PLACEMENTS`), `RemoteSource(name, fetch)`;
  `ByteBlock._remote`, `is_remote`, `_set_file(backing, *, drop_remote=False)` (файл и снятие подложки — одной записью
  под замком блока).
- `KernelBlockManager`: `kernel_create_block_from_remote_async(size, head, fetch, *, name)` (категория по размеру;
  шапка из записи, короче нашей или `None` — доспрашивается у источника; не больше шапки — вечно горячий без
  подложки), `kernel_register_remote_block_atomic`, `_read_remote_async` / `_fetch_window_async` (окна не больше
  `request_body_window_bytes`; окно не того размера или исключение источника — `kernel_mark_block_corrupted_atomic`
  + `BlockReadError` с причиной), `_copy_remote_to_swap_async` (нагрев: копия окнами в своп, хеши — если кусок
  таблицы умещается в окно; своп выключен — отказ в `kernel_decide_temperature_atomic`),
  `kernel_get_block_body_location_atomic` → `BodyLocation('remote', size, None, …)`; `kernel_read_block_async` берёт
  подложку до закрепления файла.
- Снимки: `CHUNK_WINDOW_REQUEST = 'chunks.read_window'` (`materialize.py`), обработчик `_read_chunk_window_async` у
  `KernelSnapshotManager` (чанк по идентификатору в любой ленте, `read_async` окна без подъёма в ОЗУ;
  `WindowTooLargeError`, `ChunkNotFoundError` — в `kernel/snapshots/model.py`; идентификатор не по форме — тот же
  `ChunkNotFoundError`); `SnapshotUnpackContext(…, owner=None)` — `owner = FrameHeader.world + pid` кадра, если не свой;
  `_from_remote`: тела нет в коллекции, у чанка есть идентификатор, `channels.route(owner)` есть → чанк с удалённым
  телом (окна — `kernel_request_async(CHUNK_WINDOW_REQUEST, {chunk, offset, size}, scope=world, target=owner)`;
  нет ответа — `RequestDeadlineError`, ошибка в ответе — `ReplyError` → блок ошибочный); синхронная ветка —
  `PackNeedsAsyncError`; иначе — политика `missing_body` как в 1.15в. Захват чанка с таким телом (`capture.py`,
  структурный `context.py`) — как с телом в собственном файле.
- `KernelActivityManager.kernel_create_binary_chunk_from_remote_async(size, head, fetch, *, name, type_hint,
  extension, identifier)` — только ядру (`KERNEL_ONLY_DOORS`).

### Е. Тело файлом по ссылке с удержанием между процессами одной машины — коммит `ce120e0`

- `PackModes.hold_until_adopted`: ссылка на собственный файл адресату с ядром — только с ним; хранилищу — никогда
  (тексты отказов называют адресата). Транспортные протоколы: `encode_message[_async](message, modes=None)` — режимы
  на одну передачу.
- Отправитель (`WorldChannel.send_message_async`): `same_machine` и нативный протокол → режимы «ссылка не меньше
  `channel_body_file_ref_threshold`»; скоупы — `KernelChannelManager.hold_bodies(message_id, holds, channel)` ДО
  постановки в очередь; `bodies.adopted` (`BODIES_ADOPTED_REQUEST`, `payload = {message: id}`, обработчик
  `_on_bodies_adopted` → `release_body_holds` → были ли скоупы) либо дедлайн `channel_body_hold_deadline` задачей
  цикла на `AsyncManualResetEvent.try_wait_for` с WARNING `channels.body_hold_expired`; при остановке — все скоупы
  отпускаются; `debug_snapshot()['body_holds']`.
- Получатель (`WorldChannel._dispatch` / `_resolve_chain_async`): достраиваемая единица и всё сообщения и
  владельческие объекты за ней — в цепочку канала (`Lock` на микросекунды: решение «в цепочку или напрямую» неделимо
  с её опустошением), задача цикла разбирает по порядку; ядерные объекты цепочку минуют; после доставки —
  `bodies.adopted` соседу по `peer_identity` (нет соседа или маршрута — WARNING `channels.body_adopt_failed`).
  `KernelUnpackContext(kernel, *, adopt_own_files=False, adopt_failed=None)`: усыновление — `KernelActivityManager.
  kernel_create_binary_chunk_from_held_file_async(path, fingerprint, …)` (только ядру) → `kernel_create_block_from_
  file_async(path, want_cold=True, link=False, fingerprint=…)` — копия в свой своп (больше порога — вечно холодная,
  `kernel_register_cold_block_atomic(…, category)`), отпечаток из записи сверяется до чтения; файл другой / исчез —
  `make_corrupted_stub` (общий с `_absent` материализации), `adopt_failed(причина)` → WARNING
  `channels.body_adopt_failed`, сообщение доставляется с ошибочным чанком.
- Собеседник тестов `Peer` — с усыновлением (изображает соседний мир); `make_channels_kernel(uplink_endpoint=)`.

### Ж. Заявка корню на толстый кусок — коммит `ce120e0`

- `kernel/globals/model.py`: `FAT_REQUEST = 'globals.fat'`, ключи нагрузки, `FAT_ANSWER_READY / REFUSED / PENDING`,
  `store_root_identity(store)` (идентичность корня хранилища вычислима — pid корня есть в идентичности хранилища).
  `kernel/acts/builtin/global/requests.py`: `RequestLayerTransport` (`request_fat` → ответил ли корень | `None` у
  корня; `pending_fat`; `defer_fat`). `FatRequest(pid, token, size, responder=None)`.
- Ребёнок: `GlobalsHooks.send_fat_request` → `KernelGlobalVariablesManager._send_fat_request` →
  `request_from_thread(FAT_REQUEST, …, scope=world, target=store_root_identity(store), floor_check=False)`;
  `NoRouteError` / `ReplyError` → `GlobalStoreStateError`. Пул (`ensure_room`): ответ пришёл → ждёт доску (`_wait`
  без `resend`), ответа нет к дедлайну — повтор заявки (идемпотентна), корень мёртв — `_check_alive`.
- Корень: поточный обработчик `_on_fat_request` (чужое хранилище / не корень — `GlobalStoreStateError` в ответе)
  → входящие с ответчиком; `ClusterPool.maintain` обслуживает и копит ответы (`_answer_fat` → `_fat_answers`),
  `flush_fat_answers` шлёт их ПОСЛЕ отпускания ворот хранилища (`GlobalStore.maintain`) — укладка ответа берёт замки
  слоя ниже ворот по иерархии, под воротами их брать нельзя (сторож иерархии замков это поймал в тесте); доске нет
  места — `defer_fat` во входящие до следующего прохода.
- Сняты: `FAT_REQUEST_WAVE`, `fat_request_payload`, `_on_fat_request_wave`, `resend` в `_wait`, `resend_interval`
  крючков, настройка `globals_request_resend` (неизвестный ключ — отказ валидатора). Стенд процессных комнат
  (толстая переменная ребёнка) и `test_processes` менеджера глобальных — зелёные без правки смысла.

### З. Сдача

- Стенд `tests/stand/requests/test_requests_stand.py` на настоящих процессах (`launch.main`, бутстрап, фикстура
  `boot_tools` + новый тул `boot_cold_body(size)`): тело ребёнка зеркалом родителю ссылкой на файл под удержанием →
  копия в свопе родителя; кадр ребёнка сквозным контекстом с отложенным телом → родитель материализует кадр ребёнка и
  читает тело окнами у него (`PLACEMENT_REMOTE`, шапка мгновенно); перечень процессов режима `all` — процессы ребёнка
  под именем мира. Стенд нашёл две настоящие ошибки (ниже).
- Записка §10.1–10.7; навыки `sync-primitives` (Mailbox), `kernel` (слой запросов), `kernel-lock` (§8–9 на
  запросах), `snapshots` (владелец, окно тела, `facts_partial`), `serialization` (`hold_until_adopted`,
  усыновление, режимы на передачу), `block-manager` (удалённая подложка, `link` / `fingerprint`, `remote`),
  `globals-manager` (заявка запросом); ТЗ §2.8 уточнено под код; записка `design_process_rooms.md` §6 — транспорт
  заявки.

### Найденное стендом и полным прогоном (диагноз → подтверждение → правка)

1. **Доклад родителя в трубе до старта ребёнка.** Поток-читатель канала вверх стартует в конструкторе, а поле
   `_uplink` менеджера присваивается после; доклад родителя, лежащий в stdin ещё до рождения ядра, разбирался раньше
   присвоения и принимался за доклад снизу: флаг «та же машина» не ставился (тела шли байтами), родитель попадал в
   таблицу поддерева. Подтверждено шпионом над разбором единиц в стенде; воспроизведено contract-тестом
   `test_parent_report_already_in_the_pipe_before_start_marks_the_uplink` (доклад записан в трубу до создания ядра).
   Правка: канал вверх узнаётся по источнику `SOURCE_UPLINK`, не по тождеству с полем (`_on_report`, `channel_closed`).
2. **Ответ заявителю из-под ворот хранилища.** Фон корня отвечал на `globals.fat` прямо в `maintain` под воротами
   хранилища (уровень 99990), а укладка ответа берёт замок реестра видов структурного слоя (уровень 10) — сторож
   иерархии замков остановил поток фона. Правка: ответы копятся и уходят после ворот (`flush_fat_answers`).
3. **Кольцо импортов `kernel.channels.kinds` ↔ `kernel.snapshots`** (виды канала тянут настройки снимков, факты и
   материализация тянут охваты) — ловилось только в свежем процессе (дети `multiprocessing`); охваты вынесены в
   `kernel/channels/scopes.py`.
4. **Сторож этажей у синхронного акта.** Акт `global.var.set` синхронный по канону и ждёт кусок в том потоке, где
   его позвали, — у настоящего ребёнка это поток цикла (тул — корутина); спин по сегменту так ждал и до 1.15е, а
   ящик запросов бил `FloorViolationError`. Правка: `floor_check=False` в этой единственной точке с комментарием
   (ответ приносит читатель канала, не этот цикл — самодедлока нет). См. вопрос 2.

5. **Стенд freeze с остановленным ребёнком брал грант с длительностью операции по умолчанию.** Полный прогон 3.11:
   грант протух у арбитра до освобождения (`WorldLockTokenError`); тик сторожа протухания ждал замок ядра 7 с — столько
   шла операция под нагрузкой (остановленный ребёнок стоит операции 2 × `world_lock_ack_deadline` по построению, плюс
   кадры), а умолчание 5 с протухает через 6 с. Отдельно тест проходил за 9 с. Длительность операции под грантом по
   канону знает вызывающий — стенд теперь просит 8 с явно (`OPERATION_DEADLINE`, меньше самоотпуска детей 9 с);
   три прогона подряд зелёные. Код ядра не менялся.

6. **Тест заморозки «внук без кадра» отвечал «сделано» без переписи.** Полный прогон 3.13t: в пометке когерентности
   рядом с `grand_room` оказался `a/grand`. Механизм: ящик запроса считает ожидаемые ответы по полю `forwarded`
   (перепись дерева, часть В); тест слал «сделано» от мира `a` с `children=0`, хотя `a` переслал «делай X» внуку —
   ящик закрывался на первом ответе, и ответ внука приходил к уже разобранному такту, а внук попадал в «без доклада».
   На GIL-сборках оба ответа ложились в ящик до пробуждения ждущего, на 3.13t ждущий просыпается сразу — провал
   8 из 8. Настоящий держатель перепись шлёт всегда; тест приведён к протоколу (`children=1`, как соседний тест
   исполнительной фазы). Код ядра не менялся.

## Не сделано

- Golden-образцы новых видов канала (0x0406/0x0408/0x0409) не добавлены: golden структурного слоя сегодня не покрывает
  и прежние виды канала (0x0400–0x0405) — образца нет; формат видов закреплён contract-тестами round-trip
  (`test_requests.py`, `test_routing.py`). Если golden на виды канала нужен — отдельной строкой в ТЗ.
- Обмен двух настоящих миров в одном процессе тестов невозможен (`KernelAlreadyAliveError`: одно ядро на процесс) —
  сторона-владелец в contract-тестах части Д/Е изображается `Peer` либо вторым ядром, погашенным до материализации;
  настоящий обмен — стенд на процессах.
- В ТЗ §2.11 сказано «`set_request_sender` снимается»: оставлен — это единственный шов между актами хранилища (ниже
  менеджера) и менеджером каналов (стартует позже глобальных); снято всё остальное по списку.

## Вопросы архитектору

1. **Заявка на толстый кусок при полной доске ответов.** Что это: у корня есть доска с ограниченным числом слотов,
   где он отвечает детям на заявки «дай кусок под большую переменную». Сейчас, если все слоты заняты, заявка кладётся
   обратно во входящие и обслуживается следующим проходом фона (период `globals_maintenance_period`), а ребёнок ждёт
   ответа до дедлайна запроса (19,92 с) и повторяет заявку. Варианты: (а) как сделано — ждать слот без ответа (ребёнок
   повторит, корень дубль не создаст); (б) отвечать сразу «доска полна» и повторять заявку с паузой у ребёнка.
   Рекомендую (а): ответ лишь будит ребёнка, правда на доске, лишних запросов не рождается.
2. **Синхронный акт глобальных ждёт корень в потоке цикла события.** Что это: запись большой глобальной переменной из
   корутины тула ребёнка ждёт, пока корень выделит кусок памяти, — и ждёт блокирующе в потоке цикла, останавливая весь
   цикл ребёнка на это время (так было и до 1.15е — спин по сегменту; теперь это ожидание ящика запросов с выключенным
   сторожем этажей). Варианты: (а) оставить — акт по канону атомарный и синхронный, ожидание редкое (только при нехватке
   места) и ограничено дедлайном; (б) завести асинхронную дверь записи глобальных (`kernel_global_set_async`), чтобы
   корутина ждала не блокируя цикл. Рекомендую (а) сейчас и (б) отдельной строкой генплана, если ожидание окажется
   заметным на стендах нагрузки.
3. **Что отвечает мир, который не корень хранилища, на чужую заявку.** Сейчас — ошибка в ответе
   (`GlobalStoreStateError`), запрос адресный, так что это случай расхождения таблиц. Альтернатива — пересылать корню
   по своей таблице. Рекомендую оставить ошибку: адресная доставка уже идёт по таблице, пересылка на уровне обработчика
   — дубль механики.

## Что нашёл в канонах (правки «было → стало» — выданы архитектору в чат, не в репозиторий)

1. Арх 006 §3 — нет `Mailbox`.
2. Арх 040 §5а — «подтверждения мирового лока — тоже волны»; нет слоёв «запросы с ответами» и «адресная доставка по
   таблицам поддеревьев».
3. Арх 040 §5б — такты исполнительной фазы и грант описаны волнами; `AckCollector`.
4. Арх 040 §5 / записка процессных комнат §6 — заявка на толстый кусок волной с повтором по `globals_request_resend`
   (записка исправлена — она не канон).
5. Арх 075 §3 и таблица объектов арх бутстрапа — нет видов 0x0406/0x0408/0x0409; строка `world_lock.*` описывает волны.
6. Арх 010 §4 / арх 078 §3 — «ссылка на собственный файл — только процессу без ядра».
7. Арх 090 §5–§6 — тела вложенных кадров детей недостижимы (п.34); перечень «все» без запроса дереву.
8. Арх 010 §4 — три размещения тела; нет блока с удалённой подложкой.

## Новые имена

Проверено по коду, что готового нет (ревизия на дубли — записка §10.1):

- `sync.mailbox.Mailbox` — нет примитива с двумя тропами побудки (`AsyncAutoResetEvent` будит только цикл,
  `ManualResetEvent` — только поток; ящик — композиция обоих над `ConcurrentQueue`).
- `kernel/channels/`: `WorldRequest`, `WorldReply`, `SubtreeReport`, `SCOPE_*` (`scopes.py`), `RequestBox`,
  `RequestOutcome`, `Responder`, `RequestDispatcher`, `SubtreeTable`, `ROUTE_SELF` / `ROUTE_UP`, ошибки слоя,
  `KernelChannelManager.kernel_request_async` / `request_from_thread` / `register_request_handler` / `route` /
  `subtree` / `world_identity` / `hold_bodies` / `release_body_holds`, `BODIES_ADOPTED_REQUEST`, `KEY_MESSAGE`,
  `_BodyHoldEntry`; `WorldChannel.peer_identity` / `same_machine` / цепочка достройки.
- `kernel/world_lock/`: `_LocalGrant`, `_waiting`, `send_expired`; `FreezeHolder` — на ответчике.
- `kernel/snapshots/`: `PROCESSES_REQUEST`, `world_text`, `WORLD_NAME_PREFIX`, `CHUNK_WINDOW_REQUEST`, `KEY_CHUNK` /
  `KEY_OFFSET` / `KEY_SIZE`, `ChunkNotFoundError`, `WindowTooLargeError`, `SnapshotUnpackContext.owner`.
- `kernel/blocks/`: `PLACEMENT_REMOTE`, `RemoteSource`, `ByteBlock.is_remote`,
  `kernel_create_block_from_remote_async`, `kernel_register_remote_block_atomic`,
  `kernel_create_block_from_file_async(link=, fingerprint=)`, `kernel_register_cold_block_atomic(category=)`.
- `kernel/activities/`: `kernel_create_binary_chunk_from_remote_async`, `kernel_create_binary_chunk_from_held_file_async`
  (оба — только ядру).
- `kernel/serialization/structural/`: `PackModes.hold_until_adopted`, `KernelUnpackContext(adopt_own_files=,
  adopt_failed=)`, `make_corrupted_stub`; `encode_message[_async](message, modes=None)` у протоколов.
- `kernel/globals/`: `FAT_REQUEST`, `KEY_STORE` / `KEY_PID` / `KEY_TOKEN` / `KEY_NEED`, `FAT_ANSWER_*`,
  `store_root_identity`, `FatRequest.responder`, `RequestLayerTransport` (вместо `BroadcastRequestTransport`),
  `ClusterPool.flush_fat_answers` / `_answer_fat` / `_check_alive`, `RootRequestTransport.defer_fat`.
- Настройки: `request_deadline`, `request_box_limit`, `request_body_window_bytes`, `channel_body_file_ref_threshold`,
  `channel_body_hold_deadline`; снята `globals_request_resend`.
- Оповещения: `channels.late_reply`, `channels.reply_unroutable` (INFO); `channels.unknown_request`,
  `channels.request_handler_failed`, `channels.body_hold_expired`, `channels.body_adopt_failed`,
  `snapshots.facts_partial` (WARNING).
- Исключение линтера на `requests.py` не понадобилось: поточная тропа целиком на примитивах слоя `sync/`.

## Тесты

- `tests/contract/sync/test_mailbox.py` — 16.
- `tests/contract/kernel/process_rooms/requests/`: `test_requests.py` — 22 (перепись, дедлайн и молчавшие, поздний
  ответ, адресный запрос, потолок ящиков, поточная тропа, настройки), `test_receiver.py` — 14 (обычный и поточный
  обработчики, ответчик, ошибки, маршрут ответов), `test_routing.py` — 10 (доклады, таблица, `route`, отсоединение,
  доклад родителя в трубе до старта), `test_processes.py` — 3, `test_remote_bodies.py` — 9 (окно у владельца,
  блок с удалённой подложкой, нагрев копией, материализация кадра чужого мира, политика без маршрута),
  `test_body_refs.py` — 10 (режимы, отправитель: ссылка / байты / дедлайн / подтверждение; получатель: копия, порядок,
  изменённый файл), `test_globals_fat.py` — 3.
- Старые: `world_lock/` (опора на запросах), `process_rooms/` (доклад при присоединении), `snapshots/`,
  `block_manager/`, `structural_serialization/` (тексты отказов режимов), `modules_manager/test_context.py` (двери
  только ядра), `globals_manager/` — зелёные.
- Стенды: `tests/stand/requests/` (1, настоящие процессы), `tests/stand/process_rooms/` (11, толстая переменная
  ребёнка — на запросах), `tests/stand/snapshots/` (8), `tests/stand/world_lock/` (4) — зелёные.
- Полные прогоны `python -m tests` — см. чеклист.

## Чеклист

- [x] Тесты до кода по каждой части; падали — проходят.
- [x] Линтер `python3 tools/lint/run.py` — 0 нарушений; `python tools/add_license_headers.py --check` — 0 файлов;
      `python tools/update_registries.py` — реестры перегенерированы (глоссарий, механики, записи кадра,
      `kernel_table.toml`).
- [x] Сторож канона `python3 tools/canon_guard.py guard --base main` — только `kernel`, чужих областей не тронуто.
- [x] Канон не правлен; правки — приложением дословно.
- [x] Полный прогон 3.11 — 1964 тестов, OK (skipped=4), 882 с.
- [x] Полный прогон 3.13 — 1964 тестов, OK (skipped=4), 887 с.
- [x] Полный прогон 3.13t — 1964 тестов, OK (skipped=4), 899 с.
- [ ] В `main` — только по слову архитектора.
