<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Отчёт захода 1.15е — слой запросов поверх рассылок

> ТЗ — `docs_ru/dev/TZ/TZ_phase1/TZ_phase1_15e_requests_layer.md` (переписано под вердикты §8 и утверждено 12.10.2026; части А–З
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

## Вопросы архитектору (вердикты получены 12.10.2026)

> Вердикты: 1 — (а), как сделано; 2 — (а) сейчас, асинхронная дверь — отдельной строкой генплана, когда ожидание
> станет заметным на стендах нагрузки, инструкция для исполнителя — ниже, раздел «Как завести асинхронную дверь записи
> глобальных»; 3 — оставить ошибку.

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

## Как завести асинхронную дверь записи глобальных (инструкция по вердикту к вопросу 2)

> Для исполнителя без контекста этого захода. Читать ДО кода: концепт 040 «Менеджер глобальных переменных», арх 040
> §5/§5а/§5.2, навыки `general-coding`, `kernel`, `globals-manager`, `sync-primitives`, `kernel-lock`; код —
> `kernel/globals/manager.py`, `kernel/globals/hooks.py`, `kernel/acts/builtin/global/{store,pool,requests}.py`,
> `kernel/channels/manager.py` (`kernel_request_async`, `request_from_thread`), `kernel/channels/requests.py`.
> Когда браться: оповещения `acts.world_stalled` / `acts.atomic_lies` по акту `global.var.set` на стендах нагрузки
> (сторож честности `kernel/acts/guard.py`) либо замер стенда показал, что цикл ребёнка стоит на записи толстых
> переменных заметное время. Без такого сигнала дверь не нужна — вердикт архитектора.

### 0. Что происходит сейчас и почему это терпимо

Путь записи большой переменной из корутины тула ребёнка (мира, у которого хранилище открыто по имени, а корень —
родительский процесс):

1. тул зовёт `kernel_global_set_atomic(name, value)` — это атомарная операция ядра (`@atomic_operation('globals.set')`,
   `kernel/globals/manager.py`): замок ядра взят на всё время вызова;
2. внутри — синхронный атомарный акт `global.var.set` (`kernel/acts/builtin/global/__init__.py`, `KIND_ATOMIC`,
   `SYNC`): по канону 041 §2 атомарный акт «только спрашивает ОС/процесс из памяти», потому он и разрешён из-под
   замка;
3. тело акта — `GlobalStore.write` под воротами хранилища (`_gate`, уровень `LEVEL_GATE`, лист иерархии замков) →
   `_place` → `ClusterPool.ensure_room(need, fat)`;
4. места нет и кусок толстый → `RequestLayerTransport.request_fat` → крючок `send_fat_request` → менеджер глобальных
   `_send_fat_request` → `channels.request_from_thread(FAT_REQUEST, …, scope=SCOPE_WORLD, target=корень,
   floor_check=False)`: **блокирующее ожидание ответа корня в потоке цикла**, до `request_deadline` (19,92 с) на
   попытку, с повтором; на время ожидания ворота хранилища отпущены (`gate_released`), а **замок ядра — нет**: цикл
   ребёнка и все его атомарные операции стоят;
5. корень принимает запрос в потоке читателя канала (`_on_fat_request`, `threaded=True`), кладёт заявку во входящие,
   фон корня (`GlobalStore.maintain`, период `globals_maintenance_period`) занимает слот доски ответов в сегменте,
   создаёт кусок, после отпускания ворот отвечает статусом (`flush_fat_answers`); ответ приезжает ребёнку в потоке
   читателя его канала и будит ждущего (`Mailbox.post`) — самодедлока нет, цикл ребёнка для ответа не нужен;
6. ребёнок читает статус с доски (`_wait(ready, refused)`: `SpinWait` по сегменту) и кладёт переменную.

Терпимо, потому что: ожидание возникает только при нехватке места под толстую переменную (обычные куски фон корня
держит свободными заранее, 2..4 каждым тактом), ограничено дедлайном и повторами с проверкой живости корня, а сам акт
по канону синхронный. Нетерпимо станет, когда толстые записи пойдут потоком: каждая стоит циклу ребёнка от одного
такта фона корня (`globals_maintenance_period`) до `request_deadline`, и на это время замирают все тулы процесса.

### 1. Что именно строить — одна фраза

**Асинхронная дверь `kernel_global_set_async(name, value)`, которая НЕ ждёт под замком: пробует положить без
ожидания; если места нет — шлёт заявку корню асинхронной тропой слоя запросов (`kernel_request_async`), ждёт ответ
вне замка, затем повторяет попытку положить. Сам синхронный акт `global.var.set` и атомарная дверь
`kernel_global_set_atomic` не меняются ни на байт** (канон: акт атомарный и синхронный; модули, зовущие его из
синхронных обработчиков, продолжают работать как сейчас).

Почему так, а не иначе:

- **Не «вынести синхронный акт в поток пула» (`run_blocking`).** Соблазн: `await run_blocking(lambda: act.run(…))`
  — три строки. Ямы: (1) `act.run` зовётся мимо двери `kernel_global_set_atomic`, то есть мимо кадра операции ядра,
  события операции и журнала зеркалирования — переменная ляжет в сегмент, а миры с другим хранилищем зеркала не
  получат (см. `_drain_tick`/`MIRROR_WAVE` в менеджере глобальных); (2) поток пула слоя занят до 19,92 с на каждую
  толстую запись — пул общий для всего ядра, десять таких записей и пул пуст; (3) сторож честности всё равно считает
  акт лжецом (замер идёт внутри `act.run`). Это заплатка, не решение.
- **Не делать акт `global.var.set` асинхронным и не заводить второй акт `global.var.set_async`.** Канон 041: акты
  глобальных — атомарные акты, это их право звать из-под замка и из синхронных обработчиков; второй акт — дубль тела
  (укладка, журнал, события) с расхождением при первой правке (плашка п.18).
- **Не переносить ожидание внутрь менеджера каналов или ящика запросов.** Ящик уже умеет обе тропы
  (`wait_from_thread` / `wait_async`); решение «ждать или нет» — у хранилища, в `ensure_room`, и только там.
- **Ожидание — асинхронной тропой слоя запросов, не новой механикой.** `kernel_request_async(FAT_REQUEST, payload,
  scope=SCOPE_WORLD, target=корень)` уже существует (`kernel/channels/manager.py`), обработчик корня
  `_on_fat_request` тот же, нагрузка та же (`KEY_STORE/KEY_PID/KEY_TOKEN/KEY_NEED`), идемпотентность та же
  (`_take_fat_slot`: повтор от того же pid+жетон не дублируется). Новых видов запросов, настроек, волн — ноль.

### 2. Шаги

**Шаг 1 — тесты до кода** (`general-coding` §13; слой — contract, каталог
`tests/contract/kernel/process_rooms/requests/test_globals_fat.py` рядом с тестами части Ж; образец устройства —
`test_root_serves_the_request_and_answers_ready_after_the_board_is_filled`):

1. «Дверь не блокирует цикл»: ядро-ребёнок с `Peer` в роли корня; тул-корутина зовёт `kernel_global_set_async` с
   толстым значением (больше `cluster_bytes − overhead`, см. `GlobalStore._need`); параллельно в том же цикле тикает
   `AsyncPeriodicTimer` слоя с периодом 0,0905 с; пока `Peer` молчит (корень «думает»), таймер обязан сделать ≥ 3
   тика — это и есть доказательство, что цикл не стоит. Затем `Peer` отвечает `WorldReply` со статусом `FAT_READY`,
   предварительно заполнив слот доски в сегменте (как корень делает в `_take_fat_slot`/`_activate`) — запись
   завершается, переменная читается `kernel_global_get_atomic`.
2. «Отказ корня — честная ошибка»: `Peer` отвечает `FAT_REFUSED` (слот со статусом отказа) → `GlobalStoreFullError`
   из двери, цикл не стоял.
3. «Корень не ответил к дедлайну — повтор, не вечное ожидание»: `request_deadline` в настройках теста 0,19 с; `Peer`
   молчит на первый запрос и отвечает на второй; дверь дожидается второго; число запросов у `Peer` — 2.
4. «Корень мёртв — ошибка»: `Peer` закрывает канал → `GlobalStoreStateError` (как у `_check_alive`).
5. «На корне дверь кладёт сразу»: ядро-корень (`make_channels_kernel` без uplink), `kernel_global_set_async` с толстым
   значением — ни одного запроса в канал, переменная лежит (корень обслуживает себя на месте, `_wait` у корня).
6. «Обычная (не толстая) переменная при пустом пуле»: дверь ждёт прохода фона корня без запроса — см. шаг 4 ниже.
7. Полнота дверей контекста: `kernel_global_set_async` в `ModuleContextProtocol` и в `ModuleContext` с `@async_door`;
   contract-тест полноты (`tests/contract/kernel/modules_manager/test_context.py`, сверяет `KERNEL_ONLY_DOORS` и
   `CONTEXT_SHAPED_DOORS` с методами менеджеров) должен пройти без правки списков.
8. Стенд на настоящих процессах: `tests/stand/requests/test_requests_stand.py` — добавить сценарий «ребёнок пишет
   толстую переменную асинхронной дверью из тула, пока его же цикл обслуживает другой тул» (вторая корутина, которая
   считает тики, как в п.1). Стенд — в медленный слой, как соседние.

**Шаг 2 — попытка без ожидания в хранилище** (`kernel/acts/builtin/global/pool.py`, `store.py`):

- `ClusterPool.ensure_room(need, fat, strict=False, *, wait=True)`: при `wait=False` ни `request_fat`, ни `_wait` не
  зовутся; если места нет — поднять `GlobalStoreNeedsRoomError(need, fat)` (новый класс в
  `kernel/globals/errors.py`, наследник `GlobalVariableError`, несёт `need` и `fat` полями). Ветка «толстый, и ответ
  на доске уже `FAT_READY`» — вернуть как сейчас (ответ корня уже есть, ждать нечего); ветка «на доске `FAT_REFUSED`»
  — `GlobalStoreFullError` как сейчас (`_fat_refused` чистит слот).
- `GlobalStore.write(folded, blob, *, wait=True)` → `_write_unguarded(…, wait)` → `_place(…, wait)` → `ensure_room(…,
  wait=wait)`. Исключение выходит из-под ворот штатно (`with self._gate.held(...)` отпускает).
- Телу акта `global.var.set` — аргумент `wait` НЕ добавлять: аргументы акта идут через границу типов и видны модулям
  (`ActArgument`); вместо этого «без ожидания» передаётся контекстной переменной хранилища (`contextvars.ContextVar`
  в `store.py`, по образцу флагов З-10 в `kernel/action_context.py`), которую ставит только асинхронная дверь на время
  вызова атомарной двери. Почему: сигнатура акта — контракт с модулями и с затенением, менять её ради внутреннего
  режима ядра нельзя; контекстная переменная копируется в кадр акта штатно.

**Шаг 3 — дверь в менеджере глобальных** (`kernel/globals/manager.py`, рядом с обёртками §5.2):

```
async def kernel_global_set_async(self, name, value):
    while True:
        try:
            with store_no_wait():                       # контекстная переменная шага 2
                return self.kernel_global_set_atomic(name, value)
        except GlobalStoreNeedsRoomError as room:
            await self._wait_for_room_async(room.need, room.fat)
```

`_wait_for_room_async(need, fat)`:

- `fat` и мы корень → ничего не ждать: следующий `kernel_global_set_atomic` обслужит себя на месте (`_wait` у корня
  зовёт `_maintain_unguarded`); на всякий случай ограничить число кругов (например, 9) и после — `GlobalStoreFullError`
  с текстом «корень не нашёл места за N попыток», иначе кольцо «нет места → обслужить → нет места» было бы вечным;
- `fat` и мы ребёнок → `outcome = await channels.kernel_request_async(FAT_REQUEST, payload, scope=SCOPE_WORLD,
  target=store_root_identity(store))` с той же нагрузкой, что у `_send_fat_request` (вынести сборку нагрузки и разбор
  ответа в одну функцию менеджера `_fat_payload(store, pid, token, need)` / `_fat_answer_of(outcome, root)` и звать её
  из обоих путей — плашка п.18, не копировать); `NoRouteError` → `GlobalStoreStateError` «корень недоступен»;
  `ReplyError` → `GlobalStoreStateError`; корень не ответил (`root not in outcome.replies`) → проверить живость
  (`store.sanity()`, как `_check_alive`) и повторить запрос; ответил → вернуться в цикл двери: следующий
  `kernel_global_set_atomic` увидит на доске `FAT_READY` (вернёт) либо `FAT_REFUSED` (`GlobalStoreFullError`) либо
  `FAT_CREATING`/`FAT_PENDING` → снова `GlobalStoreNeedsRoomError` → снова запрос (идемпотентен);
- не `fat` (обычный кусок, пул пуст) → ждать проход фона корня: нет запроса, который можно послать (фон корня
  пополняет пул сам), поэтому ждать квантами `AsyncManualResetEvent.try_wait_for(квант)` с проверкой `store.sanity()`
  между ними (образец — `_expire_body_holds_async` в `kernel/channels/manager.py`; `asyncio.sleep` в ядре не
  пишется), квант — `globals_maintenance_period`; выход — свежий отказ корня (номер прохода `H_REFILL_SERVED` ≥
  запомненного + 2, флаг `FLAG_EXHAUSTED`) → `GlobalStoreFullError`, иначе повторная попытка положить. Логику
  «свежести отказа» не переписывать: вынести из `ensure_room` в метод пула `refill_refused_since(fresh)` и звать из
  обоих путей.

Дедлайн всей двери — не вводить отдельный: у каждого запроса есть `request_deadline`, живость корня проверяется
между повторами; «вечного ожидания» нет по построению, как и у синхронного пути.

**Шаг 4 — двери контекста** (`kernel/modules/context.py`, `protocol.py`): делегат `kernel_global_set_async` с
`@async_door`, зовущий `await self._invoke_async(self._kernel.globals.kernel_global_set_async, name, value)`; в
протоколе — сигнатура. Линтер `context_door_match` и тест полноты дверей проверят сами.

**Шаг 5 — навык и каталог**: `.claude/skills/globals-manager/SKILL.md` — абзац «две двери записи: атомарная (ждёт
корня в вызывающем потоке) и асинхронная (ждёт вне замка; ею пользуются корутины тулов при толстых записях)»;
`docs_ru/dev/events_catalog.md` — если дверь рождает событие операции (`declare_operation_events`), строка туда;
реестры — `python tools/update_registries.py`. Правка канона (арх 040 §5.2 — перечень обёрток) — архитектору в чат
«было → стало», не в репозиторий.

**Шаг 6 — сдача**: линтер, SPDX, полный прогон 3.11/3.13/3.13t (ожидания с квантами — гонки видны только на 3.13t,
см. находку 6 этого отчёта), отчёт захода.

### 3. Ямы, в которые не наступать

1. **`await` под замком ядра.** Дверь — `async def` вне `@atomic_operation`; внутри неё атомарная дверь зовётся как
   обычная функция. Сторож замка бьёт `await` под замком диагностируемой ошибкой — но только в отладочных режимах,
   в боевом это тихий фриз. Проверять тестом п.1.
2. **`floor_check=False` — не копировать.** Единственное узаконенное место — `_send_fat_request` синхронного пути;
   асинхронная дверь ждёт `wait_async`-тропой через `kernel_request_async`, где сторож этажей включён и прав.
3. **Контекстная переменная «без ожидания» обязана сниматься в `finally`** и ставиться только на время вызова
   атомарной двери: протечёт — синхронный акт из другого места начнёт бросать `GlobalStoreNeedsRoomError` вместо
   ожидания, и это сломает модули, которые про дверь не знают.
4. **Не держать ворота хранилища через `await`.** Ворота — замок поточного этажа уровня-листа; каждая попытка положить
   берёт и отпускает их внутри атомарной двери. Между попытками никаких замков хранилища у двери нет — иначе
   `maintain` корня (у корня) или закрытие хранилища встанут.
5. **Состояние между попытками не кешировать.** После ожидания `_place` перечитывает всё заново (так написано в
   `gate_released`); дверь не должна «запоминать» индекс куска, слот доски или номер прохода и подсовывать их второй
   попытке — только `need`/`fat` из исключения, и то лишь чтобы знать, какой заявкой ждать.
6. **Идемпотентность заявки — по `pid` + жетон старта процесса** (`World.current()`), не по случайному номеру запроса:
   корень различает повтор по ним (`_take_fat_slot`). Новый жетон на каждый повтор = два слота доски на одного
   заявителя.
7. **Корень — не ребёнок.** У корня `request_fat` не шлёт ничего (`return None`) и обслуживает заявку на месте под
   своими воротами; асинхронной двери у корня запрос слать некому и незачем — иначе `NoRouteError` (маршрута к самому
   себе через канал нет) превратится в ложное «корень недоступен».
8. **Доска ответов конечна (`FAT_SLOTS` = 16).** При полной доске корень откладывает заявку до следующего прохода и
   не отвечает (вердикт 1); дверь увидит «не ответил к дедлайну» и повторит — это штатно, не ошибка. Не заводить
   «ответ „доска полна“» и не добавлять настроек повтора (`globals_request_resend` снята 1.15е намеренно).
9. **Сторож честности.** Атомарный акт `global.var.set` при `wait=False` перестаёт ждать — хорошо; но синхронный путь
   остаётся и остаётся «лжецом» под нагрузкой — это осознанно (вердикт 2а). Не глушить `acts.atomic_lies` для этого
   акта: он сигнал, что модуль зовёт синхронную дверь там, где нужна асинхронная.
10. **Журнал изменений и зеркалирование** живут в атомарной двери/акте: асинхронная дверь обязана класть переменную
    только через `kernel_global_set_atomic`, тогда события операции, журнал и волна зеркала — на месте бесплатно.
    Прямой вызов `store.write` из двери — потеря зеркал у контейнерных миров.
11. **Остальные двери записи** (`update`, `increment`, `add`, `kernel_set`) тоже могут упереться в место (новое
    значение больше старого). Не плодить по асинхронной двери на каждую: сначала одна `kernel_global_set_async`, по
    первому реальному потребителю — общий асинхронный обёртчик «попытка без ожидания → ожидание → повтор», куда
    передаётся атомарная дверь. Писать его сразу «впрок» — нарушение `general-coding` §5 (по первому клиенту).
12. **Тесты с двумя живыми ядрами в одном процессе невозможны** (`KernelAlreadyAliveError`): корень в contract-тестах
    изображает `Peer` (`tests/contract/kernel/process_rooms/_support.py`), настоящий корень — только стенд на
    процессах. Статусы доски `Peer` обязан писать в сегмент сам, как это делает `ClusterPool` корня
    (`_take_fat_slot` → `_activate`): ответ на запрос лишь будит, правда — на доске.
13. **Числа.** Период таймера-свидетеля в тестах и число тиков — из физики (`globals_maintenance_period` теста,
    `request_deadline` теста), с комментарием почему; константы без объяснения не проходят ревью (`general-coding` §5.2).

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
- [x] В `main` — по слову архитектора (12.10.2026, fast-forward).
