---
name: snapshots
description: Как пользоваться и как писать подсистему снимков системы (кодовое имя FMAOS; канон — концепт и арх 090, арх 078 §3; записка design_snapshots_and_world_lock.md §4–§7; спецификация кадра design_snapshot_frame_format.md). Load when code captures frames of the world (I/P), creates or releases a capture context, participates in snapshots from a module (get_i_state / get_p_state / per-tool pair), handles the frame events, writes or reads a frame on disk, or touches kernel/snapshots/ (journal with cursors, hooks of managers, meta change reporter, bodies policy, facts collector, records of the frame). Assumes `general-coding`, `kernel`, `serialization`; `modules` for the module side. Loading of frames (1.15в) and the nesting of worlds (1.15д) are not here yet.
---
<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->

# Как снимать снимки мира (заход 1.15б)

> Навык для исполнителя-модели без контекста документации. Предполагает `general-coding`, `kernel`, `serialization`; для модульной стороны — `modules`. Канон: концепт `concept_090_snapshots.md`, арх `architecture_090_snapshots.md`, арх 078 §3 (структуры и зона кадра); записка `docs_ru/design/design_snapshots_and_world_lock.md` §4–§7; формат кадра — `docs_ru/design/design_snapshot_frame_format.md`; реестр записей — `docs_ru/dev/registries/SNAPSHOT_RECORDS.md`. Порядок чтения перед задачей: концепт 090 → арх 090 → арх 078 §3 → записка §5–§6 → этот навык → код `kernel/snapshots/` по именам.

> **Статус: сверен с кодом захода 1.15б** (снятие в одном процессе). Загрузка (1.15в) и матрёшка (1.15д) — следующие заходы; здесь их нет.

## 0. Когда брать этот навык

Когда код снимает кадры (контекст захвата, I/P), пишет или читает кадр на диске, подписывается на события кадра, участвует в снимке со стороны модуля (функции состояния), или правит `kernel/snapshots/` и его швы в менеджерах (крючки журнала, репортёр меты). Не брать для сериализации как таковой (`serialization`) и для транспорта.

## 1. Локальная плашка дисциплины

Глобальная плашка — `general-coding` §0; плашки `kernel` и `serialization` действуют. Пять догм компонента:

1. **Постулат снимков — по построению, не по аккуратности.** Кадр несёт снимки сущностей, никогда ссылки: под замком снимаются лёгкие снимки (пары меты, неизменяемые чанки, поля), укладка идёт вне замка только по ним. Живой объект в плане кадра — ошибка устройства.
2. **Под замком — микросекунды на запись.** Атомарная фаза: журнал от курсора, схлопывание, снимки, опрос состояний модулей с замером. Никаких актов (кроме атомарных), никакой укладки, никакого рождения идентификаторов. Стенд держит медиану под замком в миллисекундах на сотни записей.
3. **Один журнал — много курсоров.** Контексты независимы: свой курсор, своя база, своя память опроса модулей, своё множество уже отданных тел. Журнал обрезается по самому отстающему; потолок — обрезка с головы и честная потеря базы у отстающего (его следующий кадр — I).
4. **Тела — по политике, никогда «как получится».** Вложить / не вкладывать / до N байт / только горячие; невложенное тело едет записью тела формы `deferred` со знаком, размером и расположением, а владелец кадра читает его через чанк под открытым скоупом тела до `frame.release()`.
5. **Хранение на диске — не ядро.** Ядро умеет записать один кадр и его тела в указанное место и прочитать их; где лежат кадры, как именуются, как чистятся — модуль трассировки (фаза 2).

## 2. Что уже есть — таблица «не изобретай»

| Нужно | Бери |
|---|---|
| снять кадр | `ctx.kernel_create_capture_context_atomic(CaptureSettings(...))` → `CaptureContext`: `capture_frame()` (I при нужде, иначе P), `capture_i_frame()` → `(хвостовой P \| None, I)`, `try_capture_p_frame()` → P или `None` (базы нет); асинхронные двойники `*_async` (холодные тела читаются окнами, не поднимаясь в ОЗУ) |
| настройки | `CaptureSettings(rooms, through, module_state, bodies, bodies_limit, bodies_head, notifications, processes, facts, i_frame_interval, facts_period)`; `bodies_head=True` — отложенное тело везёт шапку (первые байты в размер шапки блока, без нагрева; сторона без ядра читает её как обычный диапазон); меняемые у живого контекста — `MUTABLE_SETTINGS` (`i_frame_interval`, `facts_period`) через `context.update_settings(**)`; неверная форма — `CaptureSettingsError` |
| кадр | `Frame`: `kind` (`FRAME_I`/`FRAME_P`), `number`, `base`, `time`, `bytes` (один блок 078; вырожденный P — `EMPTY_MAGIC`), `records` (записи кадра), `bodies` (кортеж `DeferredBody(token, size, reason, chunk, location)`), `is_degenerate`, `lock_seconds`, `pack_seconds`, `release()` (закрыть скоупы отложенных тел; забытый кадр — WARNING `snapshots.frame_leaked`) |
| записи кадра | `kernel.snapshots.records`: метки `LABEL_*`, строители (`header`, `activity`, `feed`, `message_added`, …, `state_of_kernel`, `defer_body`), аксессоры (`parse_header`, `activity_feed`, `feed_messages`, `message_chunks`, `message_meta`, `meta_pairs`, `message_of`, `activity_of`, `appended_chunks`, `message_text`), таблица `RECORDS` (источник реестра) |
| события | `CAPTURE_CONTEXT_CREATING` (`capture_context_creating_atomic`; вето → `CaptureVetoedError`), `FRAME_COLLECTED` (`frame_collected_atomic`: под замком в конце атомарной фазы — снимки собраны, укладка впереди; нагрузка `FrameCollectedPayload(context_id, owner, kind, number, base, plan)`, только чтение), `FRAME_CAPTURED` (`frame_captured_atomic`; подменяемо поле `records` — цензура и дополнение; не по форме → `FrameSubstitutionError`, база контекста потеряна), `FRAME_RELEASED` (`frame_released_non_atomic`: вид, номер, размер) |
| кадр на диск / с диска | `ctx.kernel_write_snapshot_async(frame, путь кадра, каталог тел)` (тела файлами `<знак>.body` раньше кадра, существующие не переписываются), `ctx.kernel_read_snapshot_async(путь, каталог тел)` → `(SnapshotFrameI \| SnapshotFrameP, {знак: путь тела})` |
| хеш ядра и среда | `kernel.code_hash`, `kernel.environment` (заголовок кадра); глобальные `kernel_hash`, `kernel_local_environment`; таблица `kernel_table.toml` (`tools/kernel_table.py`), настройка `kernel_integrity_check` |
| перечень процессов | акт `sys.process.list(fields=())` → `ProcessInfo(pid, name, start, parent, path)`; дочерние миры — `kernel.rooms.child_pids()` |
| диагностика | `kernel.snapshots.contexts_count()`, `journal_state()` (`entries`, `head`, `floor`, `weight`, `overflows`), `facts_state()` (`collections`, `running`, `pids(mode)`) |

## 3. Устройство — одной фразой о каждом файле

`kernel/snapshots/`: `model.py` — константы (`FRAME_*`, `BODIES_*`, `PROCESSES_*`, `FACT_*`, `DEFERRED_*`), три события с нагрузками, ошибки; `settings.py` — `CaptureSettings`; `records.py` — записи кадра (см. §2); `journal.py` — `ChangeJournal` (входящая очередь без замка + нумерованная лента под `KernelLock`); `hooks.py` — `SnapshotHooks` (`note_*` менеджеров, `report_meta` репортёра меты, оценка веса); `facts.py` — `FactsCollector` (таймер, слепок `Facts` в `Atomic`, разность перечней процессов → журнал); `capture.py` — снимки под замком (`capture_message`/`capture_activity`), укладчик `SnapshotPackContext` с политикой тел, `Selection`, опрос состояний `StateCollector`/`StateRecorder`, схлопывание `coalesce` → план `Planned`, укладка плана `build_planned(_async)`; `context.py` — `CaptureContext`, `Frame`, `Captured` (итог атомарной фазы); `storage.py` — `SnapshotWriter`/`SnapshotReader`, `SnapshotFrameI/P`; `manager.py` — `KernelSnapshotManager` (`snapshots`; в `SUBSYSTEMS` после `multimodal`, перед `modules`): двери контекстов, `_capture_p_atomic`, `_capture_i_long_atomic` (потолок 60 с, `check_deadline` между активностями), `_frame_captured_atomic`, хранение.

**Швы в чужих файлах** (все — «есть крючок — зови, нет — тишина»): `KernelActivityManager.attach_snapshot_hooks` (`_register`, `_delete_one`, `_place`, `_take_out`, `_change(append=)`; адрес ленты — `_feed_address`: у комнаты с корневой записи адресуют корневую), `KernelNotifications.attach_snapshot_hooks` (`kernel_notify_atomic`), `KernelGlobalVariablesManager.attach_snapshot_hooks` → `GlobalsHooks.snapshot_hooks` (из тела акта, не из стока), репортёр меты `kernel.entities.meta.set_change_reporter` (под замком ключа; `Meta(carrier=…)` у модуля), `KernelToolManager.timeout_counters()`, `KernelModuleManager.call_state`/`collect_states` (кадр `module_function`, замер атомарным актом монотонных часов, `STATE_MISSING` при падении), `ModuleContext`: `kernel_create_capture_context_atomic`/`kernel_release_capture_context_atomic` (журнал `JOURNAL_CAPTURE_CONTEXT`: не освобождённый модулем контекст снимает ядро при выгрузке с WARNING `modules.registration_auto_removed`), `kernel_get_module_hashes_atomic`, `kernel_write/read_snapshot_async`.

## 4. Две фазы снятия — что где происходит

**Атомарная** (`snapshots.capture_p` / `snapshots.capture_i`): `journal.drain()` → база есть и не потеряна? (нет → P невозможен: `capture_frame` отдаёт I, `try_capture_p_frame` — `None`) → записи от курсора → `coalesce` (канон 090 §1.3: жизненный цикл активностей не схлопывается; сообщение по ключу — родилось в окне → одна запись конечного вида, только добавки в конец → `MESSAGE_APPENDED`, иначе `MESSAGE_CHANGED`; мета — первое «было» и последнее «стало», тождество не пишется, носитель, записанный целиком, мету отдельно не возит; глобальные — переход; оповещения и процессы — все по порядку) → опрос состояний модулей и тулов (`get_p_state(ctx, tool_activities, prev_i, prev_p_list)` — `None` значит «не менялось», записи нет и память не растёт) → слепок фактов (если новее отданного) → заголовок → событие `frame_collected_atomic` (план — для чтения) → курсор на голову, обрезка журнала. I: снимки всех активностей выборки (лента комнаты с корневой — у корневой, у комнаты `None`), глобальные, состояния `i` (память опроса сбрасывается, множество отданных тел очищается), состояние ядра, оповещения интервала, факты и процессы.

**Укладка** (вне замка, в контексте): план → записи `SnapshotPackContext` (`RECIPIENT_DURABLE_STORAGE`, дедуп тел, `META_ALL`, `keep_ids`, `generate_ids=False`) через входы «мета снимком» структурного слоя; политика тел: `skip` → всё отложено; `embed` → байтами, кроме уже отданных контексту с последнего I (`known`) и холодных при синхронной укладке (`cold`); `limit`/`hot_only` — по размеру/температуре; тело в чужом файле — ссылкой с отпечатком. Значения состояний проверяются на 078 (чужой тип — ERROR `snapshots.module_state_invalid`, запись выброшена). Затем событие «кадр снят» отдельной атомарной операцией, байты (`kernel_serialize_non_atomic`; пустой план — `EMPTY_MAGIC`), `Frame`, событие «кадр отдан» вне замка.

## 5. Сторона модуля — что обязан знать автор модуля

- Контекст захвата — ресурс модуля: создал — освободи (`context.release()` или `ctx.kernel_release_capture_context_atomic`) в `unload`; забытый снимет ядро с предупреждением.
- Функции состояния зовутся под замком: быстро, без актов (кроме атомарных), без ожиданий; ядро меряет (`snapshot_module_state_warning`, WARNING `snapshots.slow_module_state`), падение — ERROR `snapshots.module_state_failed` и кадр без записи модуля. `prev_i`/`prev_p_list` — твои же объекты, ядро внутрь не смотрит. Лямбда `tool_activities()` отдаёт тул-активности выборки твоего модуля (без комнат); пер-туловая пара зовётся по каждой из них.
- Оповещения ядра — тоже события интервала: контекст с `notifications=True` возит их все (и ERROR о твоём же падении) — P не будет вырожденным, пока кто-то шумит.
- Вето на создание контекста и подмена записей кадра — для модулей безопасности; подменять можно только кортежем записей зарегистрированных меток.

## 6. Настройки ядра

`kernel_integrity_check` (сверка кода ядра с таблицей при сборке), `snapshot_module_state_warning` (порог замера, 20 мс), `snapshot_journal_max_bytes` (потолок журнала, 64 МиБ), `snapshot_facts_period` (период фактов, 5 с).

## 7. Коды оповещений подсистемы

`snapshots.journal_overflow` (WARNING), `snapshots.slow_module_state` (WARNING), `snapshots.module_state_failed` (ERROR), `snapshots.module_state_invalid` (ERROR), `snapshots.tool_owner_absent` (INFO), `snapshots.frame_leaked` (WARNING), `snapshots.facts_failed` (ERROR); ядро: `kernel.integrity_unchecked`, `kernel.integrity_disabled` (INFO).

## 8. Как тестировать

Опора — `tests/contract/kernel/snapshots/_support.py` (`make_snapshot_kernel`, `context`, `records(frame, label)`, `header`, `unpack(bytes)` стороной без ядра, `feed_texts`); фикстуры модулей — `tests/_dummies/snapshots/` (`stateful`: счётчик, медленный с `HOLD`, падающий с `BROKEN`; `creator`; `invalid`). Проверять: постулат (мутация после снятия не видна и по записям, и по байтам), схлопывание, политику тел (скоупы: `kernel_get_swap_state_atomic().held`), события, оповещения ровно в одном кадре, факты и процессы на настоящем дочернем процессе, хранение (тела раньше кадра, своп публичными актами не читается). Golden — `tests/golden/snapshots/` (`tools/golden_snapshots.py --check`), реестр записей — `tools/update_registries.py`. Стенды — `tests/stand/snapshots/`: производительность (медиана под замком ≤ 10 мс на 100×200 сообщений, 2 Гц, два контекста) и хаос с оракулом (`test_chaos_oracle_stand.py`: теневая модель мира у мутаторов-корутин, накат записей I+P на реплику и сравнение с тенью на каждом кадре, потоки ОС мимо тени — инварианты; новая операция над лентой — новая ветка мутатора и тени, новая P-запись — ветка накатчика `Replica.apply_p`).

## 9. Чеклист «перед сдачей»

1. Новая запись кадра — в `RECORDS` (`records.py`) с версией и полями; golden-случай с ней; реестр перегенерирован.
2. Новая запись журнала — вид в `journal.py`, `note_*` в `hooks.py` с оценкой веса, ветка в `coalesce`, оба `build_planned`.
3. Под замком ничего не уложено и не прочитано с диска; идентификаторы не родились.
4. Скоупы тел: каждое отложенное тело — ровно один открытый скоуп, закрывается `release()`; тесты — `held` вернулся к нулю.
5. Асинхронный и синхронный путь дают одинаковые записи, кроме холодных тел (`cold` ↔ байты).

## 10. Аттракторы исполнителя

- **«Уложу записи под замком, так проще отдать событию»** → укладка структурного слоя — десятки замков и акты на сообщение; событие «кадр снят» — отдельная короткая атомарная операция по готовым записям.
- **«Сохраню в журнал копию сообщения»** → журнал держит ссылки, а снимок снимается при выдаче кадра (конечный вид); копия на каждое изменение — память и дубли.
- **«Тело большое — положу его размер в вес журнала»** → тело держит блок, не журнал; вес — цена ссылки.
- **«Мета изменилась мимо замка ядра — возьму замок в репортёре»** → репортёр работает под самым внутренним замком; его единственный выход — очередь без замка.
- **«Кадр не меняется — верну прошлые байты»** → вырожденный P — четыре байта `EMPTY_MAGIC`, номер растёт.
- **«Сделаю свой формат файла кадра»** → кадр — один блок 078; формат — `design_snapshot_frame_format.md`, читатель по нему.
