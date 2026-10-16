<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Записка проекта: транспорт между процессами (заход 1.11б)

> Записка исполнителя к заходу 1.11б. Решения архитектора и архитектура целиком — в ТЗ
> `docs_ru/dev/TZ/TZ_phase1/TZ_phase1_11b_transport_protocol.md` (§1–§2), которое до правки канона 075 является первоисточником
> по вопросам транспорта. Здесь — то, чего в ТЗ нет: раскладка кода по файлам, как сущности собираются из того, что
> уже есть, перебор состояний в деталях реализации, новое и почему существующее не подошло. История прежнего
> гибридного протокола и суть пересмотра — `design_stdio_transport.md` §11.

## 0. Четыре сущности, одна фраза о каждой

- **`Transceiver`** — отправить и принять *сообщение* или *объект*; знает канал, протокол и функцию «собеседник жив»; больше ничего.
- **`TransportProtocol`** — единица обмена ↔ байты; чистый. `TextTransportProtocol` для чужих программ и человека, `NativeTransportProtocol` для своих (поток блоков 078 с записями структурного слоя 11а).
- **`TransportChannel`** — байты ↔ внешний мир. `ActStdioChannel` поверх актов `stdio.*` по талонам; `DescriptorChannel` поверх сырых дескрипторов — только там, где ядра нет.
- **`ChildProcess`** — запуск, каналы, живость, завершение, хвост stderr — поверх актов `proc.*` и `stdio.*`. Ортогонален приёмопередатчику; сделан в этом заходе, потому что нужен всем потребителям транспорта.

## 1. Раскладка кода

```
kernel/transport/
  __init__.py          экспорт публичных имён
  errors.py            TransportError и наследники
  channel.py           TransportChannel, ActStdioChannel, DescriptorChannel
  pipe_wait.py         wait_readable — ожидание данных в трубе, один лист на канал без ядра и тела `stdio.*` (1.15ж, 4.11)
  protocol.py          TransportProtocol, TransportCapabilities, TransportDecoder, DecodedUnit, UNIT_MESSAGE/UNIT_OBJECT,
                       screen_units — общий разбор готовых единиц двух стеков канала (1.15ж, 4.11)
  text_protocol.py     TextTransportProtocol (+ кодирование/разворот `\v`, заглушка, data-URI)
  native_protocol.py   NativeTransportProtocol (+ потоковый разрез конверта 078)
  transceiver.py       Transceiver
  child_process.py     ChildProcess
kernel/acts/builtin/proc/__init__.py    proc.spawn / alive / alive_async / wait / kill
kernel/acts/builtin/stdio/__init__.py   stdio.self / read.begin / read.next / read.finish / write / close
kernel/acts/names.py                    PROC_*_ACT_NAME, STDIO_*_ACT_NAME, PROC_ACT_NAMES, STDIO_ACT_NAMES
kernel/acts/results.py                  ProcessHandles, StdioHandles (+ в RECORDS)
kernel/acts/errors.py                   ProcessSpawnBlockedError
kernel/kernel.py                        kernel_block_process_spawn_atomic / kernel_unblock_process_spawn_atomic / process_spawn_block_count
kernel/settings.py                      transport_* (в EXTRA_SETTING_SPECS)
tools/golden_075.py, tests/golden/transport_075/   эталоны обоих протоколов
tools/transport_dump.py                 печать дампа нативного потока человеку
tests/contract/kernel/transport_075/    contract-тесты (ТЗ §4)
tests/stand/transport/                  echo_native_child.py, echo_text_child.py и тесты стенда
tests/chaos/transport/                  медленный слой
```

Правило импортов: `channel.py`, `protocol.py`, `text_protocol.py`, `native_protocol.py`, `transceiver.py`, `errors.py`
**не импортируют** `kernel.kernel`, `kernel.acts`, `kernel.system_acts` на уровне модуля — ими пользуется сторона без
ядра (воркер 11в). Ядро они получают объектом в конструкторе (`ActStdioChannel(kernel, …)`, `Transceiver(…, kernel=…)`)
и зовут у него только `acts.kernel_get_act_atomic`, `notifications.kernel_notify_atomic`, `settings`, `event_loop`,
`is_alive`. `child_process.py` ядро получает так же. `DescriptorChannel` проверяет присутствие менеджера актов через
`sys.modules.get('kernel.system_acts')` и его `is_bound()` — без импорта.

## 2. Как сущности собираются из существующего

- **Нативная единица** = `kernel_serialize_non_atomic((род, *bodies, нагрузка), compress=…)`, где `bodies` и нагрузка —
  от `PackContext(pack_modes, kernel)` (11а): `pack_message_non_atomic`/`pack_message_async`, `pack_value_non_atomic`/
  `pack_value_async`, затем `finish_non_atomic() → PackResult(bodies, hold_id)`. Ничего нового в сериализации не пишется.
- **Разрез потока блоков** — свой маленький автомат по константам `kernel/serialization/format.py`
  (`START_MAGIC`, `EMPTY_MAGIC`, `VERSION`, `END_MAGIC`, разбор vint длины — тем же правилом, что `format.read_vint`);
  `kernel_deserialize_stream_non_atomic` не берётся: он работает над целым буфером и умеет *пропускать* битые блоки
  (ресинхронизация), что транспорту запрещено решением архитектора; но его правило «vint длины после версии и
  флагов» — то же.
- **Восстановление** — `KernelUnpackContext(kernel)` или `DetachedUnpackContext()` (11а): `feed_body_non_atomic`,
  `unpack_non_atomic`/`unpack_async`, `unpack_value_non_atomic`/`unpack_value_async`, `make_text_chunk`, `make_message`.
- **Заглушка бинарного чанка** — `Chunk.visible_name` (канон 010 §6), без своей формы.
- **Ожидания** — `AsyncQueue.dequeue(sanity, quantum)` слоя 006; блокирующие шаги актов — `run_blocking` с
  `deadline_sanity` из `kernel/acts/builtin/_shared.py`; задачи — `kernel/tasks.py` при ядре, `sync.tasks.spawn_task` без.
- **Талоны** — `QuarantineStore.issue_talon/by_talon/revoke_talon`, как у `fs.*`.
- **Гейт блокировок `proc.spawn`** — обёртка с ядром, как `_guard` у `fs.*` (`KIND_WRAPPED`, `_wrapper_for(kernel, name)`).
- **Хвост stderr** — `collections.deque` байтовых порций с подрезкой до лимита; задача чтения — та же тройка
  `stdio.read.*` по талону stderr. Та же задача отдаёт слушателю строк (`on_stderr_line`, заход 1.11г) каждую
  законченную строку без перевода строки, незаконченную — по концу потока; `wait_stderr_async(timeout)` — дождаться
  конца потока (процесс вышел), чтобы последние строки попали в хвост и к слушателю до отчёта об исходе.

## 3. Перебор состояний — детали реализации (к ТЗ §2.10)

| Ситуация | Что происходит |
|---|---|
| `send_*` и задача чтения одновременно | Запись в канал — под `AsyncLock` приёмопередатчика (одна единица целиком); чтение — своя задача; блокирующие шаги обоих — в пуле потоков, цикл свободен. |
| `pop_message_async` ждёт, приходит объект | Объект ложится в свою очередь, ожидающий сообщения спит дальше до кванта; «чужая» единица никого не будит зря и не теряется. |
| `alive()` ложна, очередь непуста | Выдаётся единица: `sanity` проверяется только при пустой очереди (сначала `try_dequeue`, затем ожидание). |
| Конец потока от канала | Декодер `finish()`; единицы — в очереди; флаг `closed(reason='eof')`; ожидающие просыпаются в пределах кванта и получают либо единицу, либо `TransportClosedError`. |
| Ошибка протокола в задаче чтения | Оповещение `transport.protocol_error` (если ядро), `closed(reason='protocol_error')`, исключение запоминается и отдаётся всем ожидающим и последующим вызовам. |
| `close_async` при идущей записи | Замок записи берётся закрытием; текущая единица дописывается или падает ошибкой канала; затем канал закрыт. |
| Повторный `close_async` | Тихий. |
| `send_*` после закрытия | `TransportClosedError(reason)` сразу. |
| Отправка объекта через текстовый протокол | `TransportCapabilityError` до касания канала. |
| Исключение укладки (чужой тип в объекте) | `UnsupportedValueError` 11а вызывающему; приёмопередатчик жив, в канал ничего не ушло (кодирование — до записи). |
| Исключение восстановления (незнакомая метка записи) | `UnknownStructureError` 11а — это не порча потока: единица выброшена, оповещение `transport.unit_dropped` *(1.15ж, пакет 1.4; раньше — `transport.decode_diagnostic`)*, приёмопередатчик жив (поток синхронен: блок прочитан целиком). |
| Единица не дочиталась (чужой файл подменён между укладкой и приёмом, тело не читается) | *(1.15ж, пакет 1.4)* `StructureError`/`BlockError`/`OSError` из достройки единицы — беда единицы, не потока: единица выброшена с WARNING `transport.unit_dropped`, следующая доходит, приёмопередатчик жив. |
| Задача чтения упала не по протоколу (ошибка канала, отозванный талон) | *(1.15ж, пакет 1.4; арх 075 §2)* WARNING `transport.reader_failed`, `closed(reason='reader_failed')`, ожидающим и последующим вызовам — `TransportClosedError(reader_failed)` с причиной падения в `__cause__`, в ближайший квант; `CancelledError` не перехватывается. Конец потока у канала — только пустое чтение, `BrokenPipeError` и своё закрытие; иная ошибка дескриптора — именно эта тропа. |
| `send_*` ждёт замок записи, приходит `close_async` | *(1.15ж, пакет 1.4)* Ожидание прервано закрытием — `TransportClosedError(reason)`, не ошибка слоя `sync/`. |
| Ребёнок молчит | `stdio.read.next` возвращает пустые байты по таймауту; задача чтения крутится квантами с `sanity` «приёмопередатчик открыт и ядро живо». |
| `ChildProcess.close_async` при живом ребёнке | Закрыть stdin (конец потока ребёнку) → `terminate_async(kill_timeout)` (ждать выхода; не вышел — убить, ждать ещё раз; вышедшего сам не убивать) → дочитать хвост stderr и идущее чтение канала до конца потока ребёнка (каждое — не дольше `kill_timeout`) → закрыть stdout/stderr, погасить талоны. *(1.15ж, пакет 4.1; арх 075 §5)* `terminate_async` — единственная дверь завершения: комнаты и пул зовут её, своих копий «ждать — убить — ждать» нет. В корутине — только асинхронные двойники актов (`proc.spawn_async`, `proc.kill_async`, `stdio.close_async`; имя — `act_names.async_twin`); синхронный `kill_non_atomic` — для жнеца без цикла. |
| `proc.wait` отдал код | Талон процесса погашен актом; `ChildProcess` помнит `exit_code`; `alive_non_atomic()` отвечает `False` без акта. |
| Остановка ядра при живом приёмопередатчике | Задача чтения завершается по `sanity` (ядро живо); процесс — владельцу; ядро процессы не убивает (ТЗ §2.7). |

## 4. Новое — и почему существующее не подошло

| Новое | Почему не существующее |
|---|---|
| `kernel/transport/` целиком | Транспорта в ядре нет; прежний канон 075 отменён. |
| Акты `proc.*`, `stdio.*` | Домены каталога без тел; `fs.*` работает с файлами, не с процессами и пайпами. Имена `stdio.self`, `stdio.close` — новые в каталоге (ТЗ §6 п.6). |
| `ProcessHandles`, `StdioHandles` | Результаты актов — именованные кортежи по вердикту S-15; старых форм для процессов нет. |
| `kernel_block_process_spawn_atomic` / `unblock` / `process_spawn_block_count` | В каноне 040 §3.1 есть, в коде не было. |
| Настройки `transport_*` | Новые параметры ядра; стиль `block_*`. |
| Автомат разреза конверта 078 в `native_protocol.py` | `kernel_deserialize_stream_non_atomic` требует целый буфер и ресинхронизирует; транспорту нужен потоковый разрез без пропусков. Константы и правило vint — общие. |
| `tools/golden_075.py`, `tools/transport_dump.py` | Оснастка; генераторы golden — по одному на набор, как `golden_078*`. |

**Два стека канала и общее у них (ТЗ 1.15ж, пакет 4.11; вердикты 2.3, 3.3, 9.7).** Приёмопередатчик (задача цикла,
для детей без мира — воркер, точка входа) и канал мира (`kernel/channels/node.py`, потоки ОС читателя и писателя) —
два узаконенных стека с границей «знает ли стек миры». Общее сведено в одно: разбор готовых единиц —
`screen_units(units, dropped=, diagnosed=)` в `protocol.py` (ошибочная — доклад и мимо, диагностики годной — доклад,
годные — дальше; этажа функция не знает, доклады — вызываемые стека); ожидание данных в трубе — лист `pipe_wait.py`
без импортов системы, поимённо в белом списке концепта 041 (`KERNELLESS_SIDE_FILES`) и в перечне листов, которые
телам актов звать можно (правило линтера `kernel_layer_direction`); очередь «из любых потоков — корутине» — существующий ящик слоя
`sync.mailbox.Mailbox`, дополненный выдачей по одной (`try_take`), побудкой без посылки (`wake`), снимком и
приклейкой цикла первым асинхронным ожиданием (новый класс не заведён: ящик уже клал из любого потока и будил
корутину). Чтение и запись у двух сторон разные (голый дескриптор против `io.FileIO` с проверкой закрытия) и
остались своими.

Переиспользовано без изменений: оба слоя сериализации, карантин и талоны, `run_blocking`, `AsyncQueue`, `AsyncLock`,
`ReadWriteSet`, дверь задач, оповещения, `Chunk.visible_name`, `deadline_sanity`, образец обёртки `_guard`.

## 5. Правки канона

Список для архитектора — ТЗ §6 (075 целиком; 070, 030, 040 §5а, 043 §8а, 041_builtin, 041 §9; генплан; записка
истории; ТЗ 11в). В отчёте захода — те же пункты с готовыми формулировками по факту реализации.
