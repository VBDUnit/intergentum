<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Ревью «канон ↔ код после заходов 1.11а–1.15е» (HEAD `fff7364`, main)

## §0. Что прочитано и что нет

**Прочитано целиком:** общий бриф; `discipline_plate.md`; списки правок канона исполнителей — `reports/phase1_11d_canon_edits.md` (756 строк), `reports/phase1_15e_canon_edits.md` (394 строки, включая раздел «Сверка внесённого канона С1–С12»); разделы «Что нашёл в канонах» всех 14 отчётов (`phase1_11a…15e_requests_layer_report.md`); ТЗ 1.15 §6; текущий канон: арх `090` целиком, арх `040` §1.1–1.3, §3 (двери, блокировка спавна), §5–§5б целиком, арх `030`, `070`, `075`, `045`, `043` целиком, арх `078` §3–§7 целиком, арх `085`; концепты `090`, `078`, `075`, `070` целиком, концепт `040` (§«Межпроцессная синхронизация», «Безопасность глобальных», строка о рассылке), концепт `041` (правило 1 — белый список), концепт `043` (грепом по маркерам правок 1.11г); арх-док модуля `bootstrap` (таблица «объект → ядерный вызов», §14); `docs_ru/dev/events_catalog_scopes.md`; реестры `GLOSSARY.md` (шапка, «Конфликты»), `SNAPSHOT_RECORDS.md`; `CURRENT.toml`, `master_plan.md` (строки 1.11–1.16, §9). Код — точечно, по каждому проверяемому контракту: `kernel/snapshots/{manager,cascade,context,records,settings,model}.py`, `kernel/channels/{kinds,manager,node}.py`, `kernel/world_lock/{manager,model,ack_thread}.py`, `kernel/globals/manager.py`, `kernel/modules/context.py` (перечень `KERNEL_ONLY_DOORS`), `kernel/settings.py` (все `*_SETTING_SPECS`), `kernel/serialization/structural/kinds.py`, `kernel/serialization/format.py`, `kernel/acts/builtin/{stdio,proc}/__init__.py`, `kernel/multimodal/{manager,chain,effectors}.py`, `kernel/config.py`, `kernel/tools/manager.py`, `kernel/entities/chunks.py`, `launch/main.py`, `tools/lint/rules_imports.py`, `modules/bootstrap/` (состав). Навыки `snapshots`, `serialization`, `multimodal-manager`, `effectors`, `modules`, `tools`, `kernel`, `kernel-lock` — скриптом (все `kernel_*(…)` против `def` в коде) плюс чтение спорных мест.

**Автоматические сверки:** `def kernel_*` по `kernel/` (253 имени) против упоминаний в `docs_ru/canon` (208); обратно; все строки-события `'*_atomic'/'*_non_atomic'` кода против канона/каталога/глоссария; все имена настроек из `kernel/settings.py` (103) против канона; коды оповещений из констант и прямых вызовов `kernel_notify_atomic` против канона; `python tools/update_registries.py` + `git status`; `python tools/canon_guard.py check`; `python -m unittest tests.contract.repo.test_glossary tests.contract.repo.test_canon_guard`.

**Не прочитано:** арх `010`, `011`, `041_external`, `042*`, `044`, `050`, `060`, `080` — только грепом по именам из списков правок; арх-доки модулей (кроме bootstrap) — только грепом; записки `docs_ru/design/*`; тела тестов областей 1.11–1.15 (это не моя лупа — моя область канон ↔ код); `CANON_MANIFEST.toml` вручную (проверен инструментом).

---

## §1. Находки

Нумерация `КК-NN` (канон↔код). Серьёзность: **А** — канон прямо сейчас противоречит коду в контракте (имя, сигнатура, механика); **Б** — устаревший/противоречивый текст, который введёт следующего исполнителя в ошибку; **В** — мелочь; **?** — нужен вердикт.

### КК-01. Двери загрузки снимка: канон не знает материализации, сигнатура двери устарела (А)
**Где:** `docs_ru/canon/architecture/kernel/architecture_090_snapshots.md:165` («Три двери, один вход»). **Что:** канон пишет `kernel_set_snapshot_long_atomic(i_frame, p_frames[], параметры) по материализованному миру` — противоречие внутри фразы; дверь `kernel_materialize_snapshot_async` **не упомянута ни в одном файле канона** (0 вхождений; `GLOSSARY.md` §«Конфликты» тоже числит её «есть в коде, нет в доках»). Код: `kernel/snapshots/manager.py:564` `async def kernel_materialize_snapshot_async(self, i_frame, p_frames=(), bodies=None, params=None)`, `:570` `def kernel_set_snapshot_long_atomic(self, materialized, params=None)`, `:579` `kernel_create_room_from_snapshot_long_atomic(self, materialized, params, emitter_activity_id, isolation=…)`, `:589` `kernel_apply_snapshot_to_room_async(self, room_id, materialized, params=None)`. Там же дверь (2): «контейнеру — ЧЕТЫРЕ режима тел (`embed`/`skip`/`limit`+`bodies_limit`/`hot_only`, §2)» — это политика тел **снятия** (`CaptureSettings.bodies`, `kernel/snapshots/settings.py:42`), а доставка тел контейнеру в коде — настройка `snapshot_container_bodies` с режимами `refuse/inline/mount/stub` (`kernel/settings.py:274`) и пределами `snapshot_container_inline_*`. Это ровно правка С5 из `phase1_15e_canon_edits.md` — **не применена**. **Предложение:** внести С5 как есть (три двери + `kernel_materialize_snapshot_async` отдельной фазой 1, режимы контейнера по настройке).

### КК-02. «Мир с удалёнными комнатами»: канон описывает несуществующий исход «линия чужая (pid)» (А)
**Где:** `architecture_090_snapshots.md:172`. **Что:** «ищется живая линия (pid + идентичность мира)… (3) линия чужая (pid совпал, идентичность — нет): отказ целиком… линии детей берутся из заголовка кадра и журнала процессов». В коде линия ребёнка — записи `CHILD_FRAME` (0x0206) по id комнаты; три исхода — линия есть / нет линии у комнаты от комнатного тула (свежий мир, WARNING `snapshots.child_line_missing`) / нет линии у комнаты от программной двери (тело-обрыв); pid не участвует. Это же корректно описано в **арх `030` §4.2:72** (правка 10 применена) — то есть `030` §4.2 и `090` §6 сейчас противоречат друг другу внутри канона. Правка С6 — **не применена**. Код: `kernel/snapshots/load.py` (воскрешение по линиям), оповещение `snapshots.child_line_missing` есть в канонe только в `030`.

### КК-03. Состав I-кадра и запись `child_frame`: pid и старая «одна копия ленты» (А)
**Где:** `architecture_090_snapshots.md:16` («состояние оболочки (жива ли оболочка process/container: pid + идентичность мира)»), `:18` («лента едет РОВНО ОДИН раз — у корневой, у записи комнаты поле ленты пусто»), `:47` (`child_frame` — «объект транспорта 0x0405: идентичность мира, pid, номер кадра, вид, байты»). **Код/реестр:** `SNAPSHOT_RECORDS.md` `ACTIVITY` 0x0102 — «состояние оболочки процессной комнаты (ordered/connecting/attached)», лента `None` у локальной комнаты и у процессной комнаты в выборке сквозного контекста, иначе у процессной — лента-зеркало; `CHILD_FRAME` **0x0206** — «id комнаты у родителя, вид, номер, база, байты; идентичность мира — в заголовке вложенного кадра», pid нет (`kernel/snapshots/records.py`). Правки С1 и С2 — **не применены**. Та же дырка в **арх `078` §3.5:151** (0x0102 без поля состояния оболочки) и в **арх-доке bootstrap:150** («готовые байты кадра + pid»; С12 не применена).

### КК-04. Freeze: порядок «снять I — ждать детей» в каноне обратный коду (А)
**Где:** `architecture_090_snapshots.md:153`: «поток-держатель каждого мира снимает свой I и ЖДЁТ кадров ПРЯМЫХ детей… складывая их в кадр». **Код:** `kernel/snapshots/cascade.py:249-272` `capture_frozen`: сначала `manager.wait_frozen_frames(token, expected, wait)` (ждёт кадры прямых детей с жетоном, не дольше `wait`), **затем** `_capture_i_long_atomic` — кадры детей уже в журнале и ложатся **внутрь** I. Разница не косметическая: при порядке канона I каждого уровня не содержал бы детей. Правка С4 (и 6 из первого списка) — **не применена**; ограничение «не дольше половины остатка дедлайна» в каноне тоже отсутствует (`CHILD_WAIT_SHARE` в коде).

### КК-05. Режим каскада `any/full` описан не по коду; «правило асимметрии букв» устарело (А)
**Где:** `architecture_090_snapshots.md:146` («`any` — снять кадр с любого живого контекста; `full` — строгий снимок всего дерева (freeze, сорт 3)»), `:148` («родитель сгенерил I → ВСЕ дети генерят только I»), `:142-144` (первый абзац §5 — «объектом транспорта вниз… вкладывает в свой поток с pid»). **Код:** `kernel/snapshots/context.py:193` — `REQUEST_FULL if by_interval else REQUEST_ANY`, `:198` — явный I → `REQUEST_FULL`, `:217` — P → `REQUEST_ANY`; freeze — операция лока `snapshots.capture_i`, не режим команды (`manager.py:437-478`). ТЗ 1.15 §6 п.2 прямо требовало заменить «родитель I → все дети I» на «запрос каскадирует без изменений» — **не заменено**; правка С3 — **не применена** (абзац «Каскад — адресные объекты» внесён архитектором в старой редакции).

### КК-06. Настройки матрёшки и снимков отсутствуют в каноне (А)
**Где:** `architecture_090_snapshots.md` §2 (:66-83) и §5:155 («потолок очереди — настройка», без имени). **Код:** `kernel/settings.py:267-283` — `snapshot_child_frame_queue`, `snapshot_container_bodies`, `snapshot_container_bodies_overflow`, `snapshot_container_inline_chunk_bytes`, `snapshot_container_inline_total_bytes`, `container_bodies_dir`; `:253` `kernel_integrity_check`; `:262` `snapshot_facts_period`. Ни одно из восьми имён не встречается в `docs_ru/canon/` (автосверка всех 103 настроек). Правка 5.4 списка 1.15е — **не применена**. Сюда же оповещение `snapshots.child_frame_dropped` (0 вхождений) и `snapshots.mirror_failed` (ERROR у ребёнка при упавшей команде каскада, коммит `ff3b15f`; 0 вхождений).

### КК-07. Мировой лок: «инициатор ОТМЕНЯЕТ операцию» безусловно — против кода и против `090` §5 (А)
**Где:** `architecture_040_kernel.md:633-636` («Цена неудачной исполнительной фазы… инициатор ОТМЕНЯЕТ операцию и немедленно рассылает «отомри»»), `:642` («неполные — WARNING»). **Код:** `kernel/world_lock/manager.py:313-335` — `_run_locked(…, abort_on_incomplete=True)`: «свойство операции (ТЗ 1.15 §1 п.37)»; снимок зовёт с `abort_on_incomplete=False` (`kernel/snapshots/manager.py:467-468`), и `090` §5:153 честно говорит «снимок ВСЁ РАВНО собирается». Итог: `040` §5б и `090` §5 сейчас противоречат друг другу, а переключатель — свойство операции — в каноне не назван. Правки 2.1/С9 — **не применены**. Оповещения `world_lock.results_incomplete` (`manager.py:344`) и `world_lock.thaw_incomplete` (`:357`) — в каноне нет.

### КК-08. «Падение держателя»: канон обещает волну `world_lock.holder_failed`, которой нет (А)
**Где:** `architecture_040_kernel.md:661-664`: «мир шлёт вверх волну `world_lock.holder_failed` (токен, идентичность мира, причина)… арбитр корня снимает держателя с очереди». **Код:** `kernel/world_lock/ack_thread.py:91-95` — `holder_failed` это **оповещение** WARNING в своём мире, исход держателя `OUTCOME_EXPIRED` → инициатору уходит запрос `world_lock.expired` (`model.py:26`, `reply=False`), «как при самоотпуске»; арбитр не участвует (грант у инициатора). Правка С8 — **не применена**. Там же §5б внутренне не сведён под 1.15е: шапка (`:619-620`) говорит «все служебные сообщения лока — запросы… отдельных видов объектов у лока нет», а ниже (`:646-647`, `:656`, `:661`) по-прежнему «волны исполнительной фазы (freeze/frozen/do/done/thaw/thawed/expired)», «шлёт вверх волну `world_lock.expired`», и «читатель кладёт ответ в почтовый ящик инициатора и сетит ПОТОЧНЫЙ примитив» (теперь это `Mailbox` ящика запросов). Такт «(3)» в перечислении тактов пропущен (`:639-642`: (1), (2), (4)). Имя запроса `world_lock.release` (`model.py:21`) в каноне только как слово «release» без вида.

### КК-09. Потоки канала мира: канон описывает «дожить до самоотпуска» и «канал повреждён, мир живёт» — код закрывает канал (А)
**Где:** `architecture_040_kernel.md:604-608` (§5а «Потоки канала из отсоединённого контекста [дожить до самоотпуска]») и `:390-392` (§3: «потоки из отсоединённого контекста продолжают жить до самоотпуска»). **Код:** `kernel/channels/node.py:189-192` `_thread_failed`: WARNING `channels.thread_failed` (оповещение, не волна) и `self._close(CLOSE_THREAD_FAILED)` — канал **закрывается**; «отсоединённый контекст» в коде — про рождение потоков под замком присоединения (`kernel_attach_world_channel_atomic`, `manager.py:222`), а не про жизнь после отвязки. Правки С7 и С10 — **не применены**; архитектор внёс противоположную редакцию.

### КК-10. Зеркалирование глобальных: канон всё ещё отдаёт его модулю `bootstrap` (А)
**Где:** `architecture_040_kernel.md:484-488` («канонический пользователь `kernel_set_global_variable_atomic` — модуль bootstrap… служебный слой канала… остаётся за bootstrap, и ИМЕННО он ответственен за синхронизацию переменных в докере»), `:503` («приёмник по локальному событию применяет `kernel_set_global_variable_atomic`»), `:600-602` («разбор прибывших — читатели объектов… bootstrap — у собственного канала»); `architecture_module_bootstrap.md:88` (§14 «Исполнитель зеркалирования… применяет ЧУЖИЕ значения, приехавшие волнами»), `:139-145` (таблица: `broadcast` → bootstrap делает дедуп и пересылку). **Код:** волну зеркала разбирает ядро — `kernel/globals/manager.py:171` `channels.register_wave_handler(MIRROR_WAVE, self._on_mirror_wave)`, `:213-218`; дверь `kernel_set_global_variable_atomic` — в `KERNEL_ONLY_DOORS` с комментарием «канонический пользователь «bootstrap в контейнере» снят — зеркалит ядро» (`kernel/modules/context.py:74-76`); в `modules/bootstrap/` нет ни одного упоминания `broadcast`/`Wave`/`kernel_set_global_variable`. Это пункт 2 «Что нашёл в канонах» отчёта 1.14 — **не применён**; тянется с 1.14 через 1.15. `events_catalog_scopes.md:68` (строка 35 «приёмник рамок (bootstrap-почтальон → ядро)») — тот же анахронизм.

### КК-11. Запись тела 0x0044: «читатель принимает и версию 1» рядом с «одна текущая версия» (А)
**Где:** `architecture_078_binary_serialization.md:171`: «Читатель принимает и версию 1 (…): у вида структуры — ОДНА ТЕКУЩАЯ ВЕРСИЯ… «чужая версия — ошибка» без исключений». **Код:** `kernel/serialization/structural/kinds.py:67` `BODY_VERSION = 2`, `:363` — пять полей версии 2, иначе `StructureError`; версии 1 нет. Правка С11 — **не применена** (архитектор слил «было» и «стало» в одну фразу).

### КК-12. `kernel_get_current_tool_atomic` в арх `044` и в навыке `tools` — в коде `kernel_find_current_tool_atomic` (А)
**Где:** `architecture_044_kernel_tools.md:47`, `:161`; `.claude/skills/tools/SKILL.md:77` (тот же старый вызов), тогда как §16 того же навыка (`:164`) называет правильное `kernel_find_current_tool_atomic`. **Код:** `kernel/tools/manager.py:660`, `kernel/modules/context.py:831`. Глоссарий числит `kernel_find_current_tool_atomic` «есть в коде, нет в доках».

### КК-13. Арх `070`: несуществующая дверь `kernel_create_room_atomic`, «флаг slave», объекты ядра у bootstrap (Б)
**Где:** `architecture_070_lifecycle.md:57`, `:62` (`kernel_create_room_atomic(emitter=None, root=…)` — такой функции нет; арх `030` §1:10-13 даёт `kernel_create_tool_room_atomic`/`kernel_create_agent_room_atomic` и прямо пишет «`kernel_try_create_room_atomic` / `kernel_create_room_async` упразднены»); `:86` («тощий argv slave-процесса (флаг slave, …)») против `:24-25` и `075` §6 («флаг slave упразднён»); `:75` (§4: bootstrap через `pop_object_async` получает «рассылку, finish, слепок глобальных») против `078` §3.5:169 (ядерные 0x0400/0x0403 «разбирает ядро в потоке читателя; владельческие — только 0x0401, 0x0402, 0x0407»). Отдельно `:30` — «чтение конфигов: `error_processing.toml`» — `launch/main.py:18`: «Файла политик ошибок (`error_processing.toml`) пока нет… точка входа его не читает» (пункт 1.14 №5 не применён; политика — заход 1.16).

### КК-14. Концепт `090` не поспевает за архитектурой и противоречит сам себе (Б)
**Где:** `concept_090_snapshots.md:7` и `:74` («Загрузка — две операции ядра») — арх `090` §6 и код: три двери + отдельная материализация; `:33` («I-кадр родителя тянет I-кадры всех детей», «служебные рамки») — ТЗ 1.15 §6 п.2/п.8 требовали «поток родителя несёт кадры детей» — не внесено; `:83` («Паспорт машины… ядро сверяет хеши и отдаёт разбор различий») против `:106` того же файла («паспорт машины — забота модуля») и ТЗ §6 п.1; `:74` («глобальные — множество «НЕ ТРОГАТЬ» (по умолчанию — пауза мира)») против арх `090` §6:175 («не вливаются все имена с префиксом `kernel_`», вердикт В-7 1.15в).

### КК-15. Концепт `078` против арх `075`/`078` и кода (Б)
**Где:** `concept_078_binary_serialization.md:5` («конверт рамки у гейта — СОБСТВЕННЫЙ и замороженный: его магии обязаны быть невалидным UTF-8») — арх `075`:5-6 и §3.1:53-57: единица нативного протокола — ровно один блок `078`, прежние магии «история»; `:38` («комната (активность + вложенные)», «блоб модульного состояния (имя модуля + непрозрачные байты — внутрь никто не смотрит)») — арх `078` §3.5:153 (0x0104 зарезервировано: вложенной записи комнаты нет), `:155` и `SNAPSHOT_RECORDS` `MODULE_STATE` («значение набора 078, не байты: сериализует ядро»). Арх `078` §3.2 не знает типа «запись» `0x0022` (`kernel/serialization/format.py:59` `T_RECORD = 0x0022`; пункт 1 отчёта 1.11а — не применён), §4:187-188 по-прежнему `serialize`/`deserialize` без постфиксов (код: `kernel_serialize_non_atomic`, `kernel_deserialize_non_atomic`, `…_stream_…`, `…_value_…` — все четыре в «Конфликтах» глоссария; вопрос висит с 1.7а).

### КК-16. Слой запросов есть в архитектуре, но концепция о нём молчит (Б/?)
**Где:** `concept_040_kernel.md:17` — единственная строка о межмировом обмене («Глобальная рассылка… волна… fire-and-forget»), концепт `030` — ничего; коммит `19c96db` с заголовком «В концепцию добавлено описание механик слоя запросов» на деле тронул только `architecture_006/010/040/078/090` и bootstrap. Арх `040` §5а:598 утверждает «разговоры с ответами идут слоем запросов; подтверждения мирового лока и заявки глобальных корню — запросы» — для концепта это новая сущность уровня «что», а не «как». Концепт `040` §«Межпроцессная синхронизация» (:208-247) — старое «предложение по реализации» (страницы 16 МБ, seqlock); оно помечено как предложение, но соседствует с арх `040` §5.1 (кластеры фиксированного объёма, список держателей, `globals.fat` запросом) без ссылки «устарело».

### КК-17. Белый список «мимо актов»: концепт `041` ↔ плашка ↔ линтер (Б/?)
**Где:** `concept_041_external_acts.md:556-562` — белый список: сборка до менеджера актов, тела встроенных актов, два файла `006`, `kernel/transport/channel.py`, `kernel/workers/executor.py`, код внешней среды, небезопасные модули. **Линтер** держит больше: `tools/lint/rules_imports.py:65` `KERNELLESS_SIDE_FILES = ('kernel/serialization/structural/detached.py', 'kernel/transport/channel.py', …)`, `:262` исключение для `kernel/transport/text_protocol.py` (`base64` ради data-URI) со ссылкой на ТЗ 1.11б, `:57` `PRE_ACTS_WORLD_FILES = ('kernel/notifications.py', 'kernel/bootlog.py')`. `detached.py` и `text_protocol.py` в каноне отсутствуют (0 вхождений) — пункты 3 (1.11а) и 2 (1.11б) **не применены**; источник правила линтера ссылается на ТЗ, не на канон (аттрактор «ТЗ становится каноном»). Плашка п.6 и `general-coding:211` формулируют запрет без упоминания белого списка — читатель плашки не узнает, что исключения вообще легальны.

### КК-18. Арх `043`/`045`: канон ≈ код, но отдельные имена не доехали (В)
Арх `043` после замены файла целиком совпадает с кодом по всем 16 дверям менеджера (`kernel/multimodal/manager.py:162-361`), `try_invoke`/`try_run`/`try_iterate`/`async_session`/`failed_link`/`SyncAttemptRefusedError`/`read_all_or_refuse` — есть в коде и в каноне. Не доехало: оповещение `multimodal.tokens` (в коде, 0 в каноне); поле ошибки `last_mark` (`chain.py:347`) канон описывает словами («последняя метка хода»), имени нет; двери `kernel_retire_effectors_of_async`, `kernel_discard_effector_atomic`, `kernel_delete_all_effectors_of_atomic` (`manager.py:260-279`) — внутренние, в каноне нет (см. таблицу §2в). Арх `045` §7: восемь событий `worker_*_non_atomic` в каноне есть, но **в `events_catalog_scopes.md` и `GLOSSARY.md` их нет** (пункт 11 отчёта 1.11г «внесу сам» — не внесён).

### КК-19. Арх `010` §6: поверхность бинарного чанка `body_location_atomic` / `body_token` не названа (В)
**Где:** `architecture_010_message.md` — 0 вхождений `body_location`/`body_token`; **код:** `kernel/entities/chunks.py:252` `body_token`, `:267` `body_location_atomic`, `:271` `hold_body_atomic` (последний в каноне есть, `:176`). Пункт 6 отчёта 1.11а не применён; `DetachedBinaryChunk` и `detached.py` в каноне тоже отсутствуют.

### КК-20. `stdio.self` в каталоге актов не помечен приватным (В)
**Где:** `architecture_041_builtin_acts.md:54` («синхронный, голый, `local`; потребитель — `bootstrap`»). **Код:** `kernel/acts/builtin/stdio/__init__.py:188-189` — `visibility=PRIVATE`. Пункт 3 отчёта 1.14 — не применён. Остальные строки `stdio.*`/`proc.*`/`sys.executable`/`sys.cpu_count` коду соответствуют (`proc/__init__.py:49` `spawn(argv, cwd=None, env=None, new_group=False, …)`, `:94` `kill(talon, tree=False, …)`).

### КК-21. Устаревшие маркеры в каноне, которые код обогнал (В)
`architecture_078_binary_serialization.md:219` («⬜ Эталонные реализации (Python stdlib + JS) с кросс-тестами») и `:253` («⬜ TODO: код референс-кандидата (Python) — Typhon-сессия пришлёт») — реализация 078 в ядре с 1.7а, golden-набор `tests/golden/serialization_078/` есть; `architecture_041_builtin_acts.md:149` («⬜ Точные сигнатуры каждого имени — при написании модулей-поставщиков») — сигнатуры `stdio.*`/`proc.*` уже в таблице; `architecture_030_room.md:82` («До тех пор `container` допустимо реализовывать как «process с TODO-обвязкой»») и `:91` («⬜ Контейнерный вариант — по первому потребителю») — в коде есть `container_enabled/runtime/image/memory/cpus/pids_limit/shm_size` (`kernel/settings.py`, `kernel/rooms/launch.py`, `rooms/manager.py:82`), ни одно из семи имён в каноне не встречается; `architecture_075_stdio_protocol.md:22` и `concept_075:14,81` — «пул (`043`)» вместо `045`; арх `040` §1.1:27-35 — у семи подсистем пометка «(TODO)» на файлы архитектуры, которые давно написаны.

### КК-22. Навыки (В/Б)
- `tools`: §16 — из 22 имён 21 существует с теми же параметрами (пробы: `kernel_register_tool_atomic`, `kernel_register_simple_tool_atomic`, `kernel_register_tool_room_tool_atomic(name, description, arguments, root, aliases, group, meta, visible, required, default_timeout, timeout_text)`, `kernel_update_tool_atomic(name, changes)`, `kernel_delete_tool_async`, `kernel_set_tool_enabled_atomic(name, enabled)`, `kernel_add_tool_call_message_atomic(activity_id, tool_name, arguments, meta)`, `kernel_delete_activity_async(activity_id, cancel)`, `kernel_create_tool_room_atomic(emitter_activity_id, params, isolation, meta)`, `kernel_find_current_tool_atomic`, `kernel_get_current_activity_atomic` и др.); 22-е — `kernel_language` (настройка, не функция; ложный срабатыватель). Единственная ошибка — строка `:77` со старым `kernel_get_current_tool_atomic` (КК-12).
- `kernel-lock:85` «инициатор ОТМЕНЯЕТ операцию» — безусловно, при том что `:136` того же навыка знает `abort_on_incomplete=False` у снимка; `:99` «собеседник `Peer` изображает мир волнами `world_lock.*`» — после 1.15е это запросы (`request_from_thread`, `model.py:21-27`).
- `snapshots`: сигнатуры (`kernel_materialize_snapshot_async(i_frame, p_frames=(), bodies=None, params=None)`, `kernel_create_room_from_snapshot_long_atomic(materialized, params, emitter_activity_id, isolation)`, `capture_i_frame(grant_token)`, `_run_locked(…, abort_on_incomplete=False)`) — совпадают с кодом; навык точнее канона (КК-01, КК-04).
- `serialization`, `modules` (`get_i_state(ctx, capture, tool_activities)`, `kernel_config_async(**changes)`), `multimodal-manager`, `effectors` — расхождений с кодом не найдено (`kernel_multimodal` в двух навыках — имя пакета, не функции).

### КК-23. `CURRENT.toml` и генплан (?)
`docs_ru/dev/TZ/CURRENT.toml`: `area = "kernel"`, `tz = "TZ_phase1_15e_requests_layer"` — маркер по-прежнему открывает ядро под 1.15е, хотя отчёт `fff7364` фиксирует «влито в main». `master_plan.md` вообще не несёт признака «сдан/не сдан» по строкам (ни ✅, ни «состояние»): строка 1.15 (`:43`) описывает е-0 и е как «утверждено 12.10.2026», строка 1.16 (`:44`) — как план; ТЗ `TZ_phase1_16_errors_and_guards.md` уже лежит в `TZ/`. Состояние «1.15 сдан, 1.16 не начат» из этих двух файлов **не читается** — его знает только git-лог. Реестры: `python tools/update_registries.py` → `git status` пуст — перегенерированы на HEAD; печать канона: `canon_guard.py check` — «151 файлов, все совпадают».

---

## §2. Канон ↔ код: таблицы

### §2а. Применены ли заявленные правки исполнителей

Легенда: ✅ применено; ≈ применено иначе/частично; ❌ не применено (канон и код расходятся сейчас); — не канон (каталог/навык/линтер).

**`phase1_15e_canon_edits.md` (приложение к 1.15д) и сверка С1–С12**

| Пункт | Адрес канона | Статус | Примечание |
|---|---|---|---|
| 1.1 таблица bootstrap: волны лока одной строкой | `architecture_module_bootstrap.md:139-151` | ≈ | строк `world_lock_*` нет, но строка `broadcast` по-прежнему делает bootstrap разборщиком волн (КК-10) |
| 1.2 `launch_params`/`apply_snapshot`/`capture_command`/`child_frame` | `:147-150` | ≈ | `launch_params`, `apply_snapshot` — да; `capture_command` старым перечнем, `child_frame` «+ pid» (С12 ❌) |
| 1.3/1.4 сценарии, `restore_state` | `:25`, `:155` | ✅ | |
| 2.1 `world_lock.aborted` + «отмена — свойство операции» | `architecture_040_kernel.md:636` | ≈ | перечень неответивших — да; свойство операции — ❌ (КК-07) |
| 2.2 такт «делай X»: `register_operation`, жетон, порядок локальной части | `:639-642` | ≈ | локальная часть «после сделано и до отомри» — ✅; `register_operation`, имена `activities.exists_many`/`snapshots.capture_i` в §5б — ❌ (0/1 вхождений) |
| 2.3 `holder_failed`, доклады по источнику | `:661-664` | ❌ | волна вместо оповещения (КК-08) |
| 3 двери вливания с сигнатурой `kernel_pour_room_atomic`, attach/detach | `:386-392` | ≈ | сигнатура — ✅; описание attach/detach — старое (С10 ❌, КК-09) |
| 4.1 «Три двери, один вход» | `architecture_090_snapshots.md:165` | ❌ | КК-01 |
| 4.2 «Мир с удалёнными комнатами» | `:172` | ❌ | КК-02 |
| 5.1 состояние оболочки, одна копия ленты | `:16-18` | ❌ | КК-03 |
| 5.2 `child_frame` поля | `:47` | ❌ | КК-03 |
| 5.3 `through` описание | `:68` | ≈ | зеркала и id каскада — да; «повтор `create` при присоединении» — в §5:146 в иной редакции |
| 5.4 настройки матрёшки | §2 | ❌ | КК-06 |
| 6 freeze | `:153` | ❌ | порядок обратный (КК-04) |
| 7 команды и кадры объектами | `:142-146` | ≈ | второй абзац есть, первый старый (КК-05) |
| 8.1 запись тела версии 2, без версии 1 | `architecture_078:171` | ❌ | КК-11 |
| 8.2 таблица 0x0400 + абзац о зоне | `:158-169` | ✅ | дополнена 0x0406/0x0408/0x0409 по 1.15е |
| 9 клиенты рассылки §5а | `:601-602` | ✅ | |
| 10 `030` §4.2 воскрешение | `architecture_030_room.md:72` | ✅ | дословно |
| С1–С12 | см. выше | ❌ кроме С10-частично | ни одна из двенадцати сверок «внесено не по коду» не внесена: С1 ❌, С2 ❌, С3 ❌, С4 ❌, С5 ❌, С6 ❌, С7 ❌, С8 ❌, С9 ❌, С10 ❌, С11 ❌, С12 ❌ |

**`phase1_11d_canon_edits.md` (1.11г)**

| Пункт | Адрес | Статус |
|---|---|---|
| 1.1–1.13 концепт `043` (удаление двумя способами, «Структура», «Сеанс эффектора и поток», LINQ, маршрутизатор только явно, стоковые, оценщик o200k, класс внешней среды) | `concept_043_kernel_multimodal.md` | ✅ (маркеры найдены; «Разрешить ли автоконверт» и глаголы `decode_` ушли; перечень стоковых в концепте — без имён, имена в арх §8) |
| 2 арх `043` целиком | `architecture_043_multimodal.md` | ✅ (плюс «третий круг»: `try_*`, `async_session`, `failed_link`) |
| 3.1–3.4 арх `045` | `architecture_045_worker_pool.md:12-17, 26, 48, 55-84` | ✅ |
| 4.1 зона 0x0300–0x030C | `architecture_078:` §1 | ✅ |
| 4.2 «сторона без ядра идентификаторов не порождает» | `:139-140` | ✅ |
| 5.1 `AsyncObjectPool` при ждущих / 5.2 поток пула отпускает задачу | `architecture_006:118, 135` | ✅ |
| 6.1/6.2 `proc.spawn(new_group)`, `proc.kill(tree)` | `architecture_041_builtin_acts.md:65, 67` | ✅ |
| 7.1 код внешней среды в белом списке | `concept_041:559-560` | ✅ |
| 8.1–8.4 `str.token_count_in_range`, `ctx.multimodal`, концепт 042 | `042_builtin`, `042_rules_engine`, `concept_042:104` | ✅ |
| 9 `040` §6.3 `tokens.py`, `type_hints.py` | `architecture_040` §6.3 | ✅ |
| 10 концепт audio | `concept_module_audio.md:37, 51-53` | ✅ (вариант А) |
| 11 каталог событий: `kernel_delete_effector_async`, `worker_*` | `events_catalog_scopes.md` | — ❌ не внесено (строка 32 без async-пары, раздела «Пул воркеров» нет) |

**Разделы «Что нашёл в канонах» отчётов**

| Отчёт | Пункт | Статус |
|---|---|---|
| 1.11а | 1 тип «запись» 0x0022; §4 без постфиксов | ❌ / ❌ (КК-15) |
| 1.11а | 2 арх 043 §8а без ByteBlock | ✅ |
| 1.11а | 3 `detached.py` в белом списке | ❌ (КК-17) |
| 1.11а | 4 удержание файлов тел — общий механизм | ✅ (`010:176`, концепт 090:18) |
| 1.11а | 5 карантин: талон приватного акта — владельцу | ≈ (`041_external:30`: «ссылку на карантин подставляет сам ExternalAct»; правило «публичный — вызывающему» явно не найдено) |
| 1.11а | 6 `body_location_atomic`/`body_token`, `DetachedBinaryChunk` | ❌ (КК-19) |
| 1.11а | 7 «кадр = записи структурного слоя в блоке» | ✅ (`090:131-133`) |
| 1.11б | 1 домены `stdio`/`proc` | ✅ |
| 1.11б | 2 `channel.py` / `text_protocol.py` в белом списке | ✅ / ❌ (КК-17) |
| 1.11б | 3 `process_spawn_block_count()` | ✅ (`040:406`) |
| 1.11б | 4 `070` §2 шаг 1 перенаправление stdout | ✅ |
| 1.11в | 1 арх 045; 2 концепт 043 пул; 3 `AsyncObjectPool`/`PoolClosedError`; 4 `executor.py`; 5 `sys.executable`; 6 `Kernel.cpu_count`; 7 зона 0x0300; 8 `launch/`; 9 `callables.py`; 10 внутрипроцессный режим | ✅ все (6 — как `kernel_local_cpu_count`, совпадает с кодом) |
| 1.11г | 1–15, 17–19 | ✅ (см. выше); 16 линтер — — (источник правил всё ещё ТЗ: `rules_imports.py:262`) |
| 1.12 | 1 `KernelFileSystemManager` снят; 2 `fs.file.read`; 3 `@путь`/`max_depth` 4; 4 `sys.time.local`; 5–8 | ✅ (`040:39-41, 756, 772`) |
| 1.13 | `module_loading_atomic`/`module_loaded_atomic`, целостность (`__pycache__`, правило включения), `modules.<имя>`, `kernel_get_module_meta_atomic` | ✅ (`060:127, 203, 266-289`); гейт имени `kernel` для модулей — не найден в `060` (❌, В) |
| 1.14 | 1 bootstrap — ядро читатель и зеркало | ❌ (КК-10) |
| 1.14 | 2 `040` §5.1–5.2 `kernel_set_global_variable_atomic` не дверь bootstrap | ❌ (КК-10) |
| 1.14 | 3 `stdio.self` приватный | ❌ (КК-20) |
| 1.14 | 4 `030` §4 флаги режимов | ≈ (`030:13` `IsolationNotSupportedError` есть; настройки `container_*` — нет, КК-21) |
| 1.14 | 5 `error_processing.toml` не читается | ❌ (КК-13) |
| 1.15а | §5б запросы вместо «объектов поверх рассылки»; четыре такта | ✅/≈ (КК-08: остатки «волн») |
| 1.15а | `broadcast_arrived_atomic` задачей цикла | ✅ (`040:648-649`); имя события в каталоге строкой 35 без имени и со старым эмитентом (—) |
| 1.15а | хеш ядра | ✅ (`090:23-24`) |
| 1.15б | §1.2 виды записей, `kernel_local_environment`, события 28–29а, крючок и сборщик фактов, `timeout_counters`, `frame_collected_atomic`, склейка чанков | ✅ (`090:36-47, 24, 80-82, 130`; `044:269`; `010`) — дверь `kernel_concatenate_text_chunks_atomic` в каноне не названа (только метод; В) |
| 1.15в | все 8 | ✅ (`090:175-177, 182-188, 199-201`; `040:386`; `078:156-157`) |
| 1.15г | 1 `message_text_extended` | ✅ (`090:36-39`); 2 версия 2 — ≈ (КК-11); 3 `kernel_pour_text_extension_atomic` | ✅ |
| 1.15е-0 | `060` сигнатуры с `capture` | ✅ (`060:139-147`); `040` §1.1 `KernelConfig` и порядок | ✅ (`:37, 44`); `080` §2 `kernel.task_failed` | ✅ (`:27`); `070` §2 п.3 | ✅ (`:36`) |
| 1.15е | 1 bootstrap имена | ≈ (КК-10, С12); 2 §5б | ≈ (КК-07/08); 3 §3 двери | ≈ (КК-09); 4 двери загрузки | ❌ (КК-01); 5 `shell_state`, одна копия ленты, `CHILD_FRAME`, настройки | ❌ (КК-03, КК-06); 6 freeze | ❌ (КК-04); 7 линии | ❌ (КК-02); 8 зона 0x0400, `older_versions` снят | ✅/❌ (КК-11); 9 потоки канала | ❌ (КК-09) |
| 1.15е (запросы) | 1 `Mailbox` в 006 | ✅ (`006:52`); 2–3 §5а/§5б | ✅/≈; 4 `globals.fat` | ✅ (`040:530`); 5 `075` §3 виды 0x0406/8/9 | ❌ в `075` (в `078` §3.5 ✅); таблица bootstrap | ✅ (`:146`); 6 ссылка на собственный файл | ✅ (`078:143`); 7 тела вложенных кадров | ✅ (`090:204`); 8 блок с удалённой подложкой | ✅ (`010:70`) |

### §2б. Прямые расхождения контрактов (сводно)

| Канон (адрес) | Код (адрес) | Суть |
|---|---|---|
| `090:165` `kernel_set_snapshot_long_atomic(i_frame, p_frames[], параметры)` | `snapshots/manager.py:570` `(materialized, params=None)` | сигнатура; фазы 1 нет в каноне |
| `090:165` дверь (2) «четыре режима тел embed/skip/limit/hot_only контейнеру» | `settings.py:274-283` `snapshot_container_bodies: refuse/inline/mount/stub` | другая настройка и другие значения |
| `090:172` живая линия по pid, исход «линия чужая → отказ» | `snapshots/load.py` (линии = записи 0x0206; три исхода) | механика |
| `090:16`, `078:151` состояние оболочки «pid + идентичность» | `records.py` `ACTIVITY`: `ordered/connecting/attached` | поле записи |
| `090:18` «лента ровно один раз у корневой» | `records.py` ACTIVITY: лента-зеркало у процессной комнаты вне выборки | правило |
| `090:47` `child_frame` = 0x0405 с pid | `records.py` `CHILD_FRAME` 0x0206, без pid | запись ≠ объект |
| `090:153` «снимает I и ждёт детей» | `cascade.py:249-272` ждёт детей, потом I | порядок |
| `090:146` `full` = freeze | `context.py:193-198` `full` = явный/интервальный I | семантика |
| `090:148` «родитель I → все дети I» | `cascade.py` запрос каскадирует как есть | правило снято ТЗ §6 п.2 |
| `090` §2 (нет имён) | `settings.py:253-283` восемь настроек | отсутствуют |
| `040:633-636` отмена безусловна | `world_lock/manager.py:313-335` `abort_on_incomplete` | свойство операции |
| `040:661-664` волна `holder_failed` | `ack_thread.py:91-95` оповещение + запрос `expired` | механика/вид |
| `040:604-608`, `:390-392` канал после падения потока «повреждён, мир живёт», потоки «доживают» | `channels/node.py:189-192` канал закрыт; потоки рождаются из отсоединённого контекста | механика |
| `040:484-488, 503`, bootstrap `:88, :145` зеркало — bootstrap | `globals/manager.py:171, 213`; `context.py:74-76` | владелец механики |
| `078:171` читатель принимает версию 1 | `structural/kinds.py:67, 363` только версия 2 | формат |
| `078` §3.2 нет 0x0022 | `format.py:59` `T_RECORD = 0x0022` | тип базового слоя |
| `078:187-188` `serialize`/`deserialize` | `writer.py:284, 304`, `reader.py:292-337` `kernel_*_non_atomic` | имена/постфиксы |
| `044:47, 161` `kernel_get_current_tool_atomic` | `tools/manager.py:660` `kernel_find_current_tool_atomic` | имя |
| `070:57, 62` `kernel_create_room_atomic` | нет; `030:10-13` две двери | имя |
| `070:75` bootstrap получает рассылку и слепок | `078:169`, `channels/node.py` — ядерные объекты в потоке читателя | адресат |
| `070:30` читается `error_processing.toml` | `launch/main.py:18` не читается | старт |
| `041_builtin:54` `stdio.self` без «приватный» | `acts/builtin/stdio/__init__.py:188-189` `PRIVATE` | видимость |
| `030:82, 91` контейнер — «process с TODO-обвязкой» | `settings.py` `container_*`, `rooms/manager.py:82` | реализация есть |
| `concept_090:7, 74` «две операции» | три двери + материализация | концепт |
| `concept_090:33` «I родителя тянет I детей» | `cascade.py` | концепт |
| `concept_078:5` собственный конверт рамок | `075` §3.1 | концепт |
| `concept_078:38` комната вложенная, блоб байтами | `078:153, 155` | концепт |

### §2в. Публичные `kernel_*` функции кода, которых нет в каноне (82 имени; совпадает с §«Конфликты» глоссария)

Из области заходов 1.11–1.15 (остальные — блоки/глобальные/акты, более ранние заходы): `kernel_materialize_snapshot_async`, `kernel_release_all_capture_contexts_of_atomic` (снимки); `kernel_attach/detach_world_channel_atomic` — в каноне есть; `kernel_has_stdio_handle_atomic`, `kernel_check_stdio_handle_is_captured_atomic`, `kernel_try_capture_stdio_handle_atomic`, `kernel_release_stdio_handle_of_atomic` (каналы, 1.14); `kernel_create_launched_room_atomic`, `kernel_configure_room_root_atomic`, `kernel_advance_world_epoch_atomic`, `kernel_delete_room_contents_long_atomic`, `kernel_wait_activity_gone_async`, `kernel_finish_activity_atomic`, `kernel_place_message_atomic`, `kernel_add_message_if_absent_atomic`, `kernel_concatenate_text_chunks_atomic` (активности, 1.13–1.15); `kernel_serialize_non_atomic`, `kernel_serialize_value_non_atomic`, `kernel_deserialize_non_atomic`, `kernel_deserialize_stream_non_atomic`, `kernel_deserialize_value_non_atomic`, `kernel_register/find_structure_kind_non_atomic` (078/1.11а); `kernel_create_binary_chunk_from_bytes_atomic`, `…_from_file_async`, `…_from_remote_async`, `kernel_register_remote_block_atomic`, `kernel_create_block_from_remote_async` (последняя в `010:70` есть); `kernel_retire_effectors_of_async`, `kernel_discard_effector_atomic`, `kernel_delete_all_effectors_of_atomic`, `kernel_retire_tools_of_async`, `kernel_discard_tool_atomic`, `kernel_delete_all_tools_of_atomic`, `kernel_stop_tool_executions_of_atomic`, `kernel_delete_event_kinds_of_atomic`, `kernel_unsubscribe_all_of_atomic`, `kernel_delete_all_acts_of_atomic`, `kernel_unshadow_all_of_atomic`, `kernel_unregister_all_public_functions_of_atomic` (журнал регистраций 1.13); `kernel_get_module_hashes_atomic`, `kernel_get_module_settings_atomic`, `kernel_update_module_settings_async`, `kernel_register/unregister_public_function_atomic` (1.13); `kernel_replace_settings_atomic` (1.15е-0; `040:37` называет только крючок `_apply_config`); `kernel_find_current_tool_atomic`, `kernel_find_activity_atomic`, `kernel_get_activities_of_tool_atomic`. Полный список — `GLOSSARY.md:1851-1936`.

### §2г. Имена канона, которых нет в коде

`kernel_get_current_tool_atomic` (`044`), `kernel_create_room_atomic` (`070`), `kernel_create_activity` (упоминание), `kernel_wait_world_resumed_async` (`040:494`, `020`), `kernel_get_environment_diff_atomic`, `kernel_get_error_counters_atomic`/`kernel_report_error_atomic` (`080` — 1.16, легально), `kernel_load_module_async`/`kernel_unload_module_async`/`kernel_reload_module_async` (`060:228-233` помечены «заморожено»; арх-доки модулей typhon_heavy/python_scripts/safe_shell подписываются на `after_kernel_load_module_async` — чужая область), `kernel_update_tool_async` (mcp_tools), `kernel_render_text_non_atomic`/`kernel_generate_variant_text_non_atomic` (арх-доки модулей — отчёт 1.12 это уже отметил), `kernel_hold_swap_files_atomic`/`kernel_release_swap_files_atomic` (`010:179` — как упразднённые, легально), `kernel_try_create_room_atomic`/`kernel_create_room_async` (`030:13` — как упразднённые, легально), `kernel_local_cpu_count`/`kernel_language`/`kernel_hash`/`kernel_local_environment` — глобальные, в коде есть.

### §2д. События, настройки, оповещения

| Вид | В коде, нет в каноне/каталоге |
|---|---|
| События | `worker_started/died/stopped/discarded/task_started/task_finished/acquired/released_non_atomic` — в каноне `045` есть, **нет в каталоге и глоссарии**; `after_kernel_add_message_if_absent_atomic` — нет нигде; `snapshot_loading_atomic` — есть в каталоге, в каноне только `snapshot_loaded_atomic` (`050:62`); `system_shutting_down_atomic`, `broadcast_arrived_atomic` — есть в каноне, в каталоге без имени (строки 25, 35) |
| Настройки (1.11–1.15) | `snapshot_child_frame_queue`, `snapshot_container_bodies`, `snapshot_container_bodies_overflow`, `snapshot_container_inline_chunk_bytes`, `snapshot_container_inline_total_bytes`, `container_bodies_dir`, `snapshot_facts_period`, `kernel_integrity_check`, `channel_owner_buffer_messages`, `channel_write_queue_messages`, `broadcast_dedup_window_age`, `broadcast_dedup_window_size`, `broadcast_max_bytes`, `container_enabled/image/runtime/memory/cpus/pids_limit/shm_size`, `modules_init_warning`, `structural_file_ref_threshold`, `rules_max_reason_bytes`, `rules_sync_check_warning` (+ 25 `block_*`/`globals_*` более ранних заходов) |
| Оповещения | `activities.exists_many` (имя операции лока), `snapshots.mirror_failed`, `snapshots.child_frame_dropped`, `bootstrap.apply_snapshot_failed`, `world_lock.results_incomplete`, `world_lock.thaw_incomplete`, `multimodal.tokens`, `kernel.boot`, `kernel.integrity_disabled`, `kernel.integrity_unchecked`, `launch.main`, `stdio.write_sync` |
| Глобальные | `kernel_hash`, `kernel_local_environment`, `kernel_local_cpu_count`, `kernel_language`, `kernel_pause` — все пять в каноне есть; `kernel_catalog_capacity`/`kernel_cluster_bytes`/`kernel_max_clusters` (код `globals/`) — в каноне нет (заход 1.8, вне диапазона) |

### §2е. Противоречия внутри канона (задача 3)

| Где | Против чего | Суть |
|---|---|---|
| `040` §5б:633-636 | `090` §5:153 | отмена при неполном «замри»: всегда / снимок не отменяет |
| `040` §5б:619-620 | `040` §5б:646-647, 656, 661 | «все сообщения лока — запросы» / «волны исполнительной фазы», «волна expired/holder_failed» |
| `040` §5а:604-608 | `040` §3:390 и код | потоки канала «доживают после отвязки» / «рождаются из отсоединённого контекста под замком» |
| `040` §5.1:484-488 | `040` §5а:598-602, bootstrap §14, `context.py` KERNEL_ONLY | зеркало — bootstrap / ядро |
| `090` §6:172 | `030` §4.2:72 | воскрешение детей: pid-линия с отказом / три исхода по линии `child_frame` |
| `090` §6:165 | `090` §2:69, `040` §1.2 | «четыре режима тел контейнеру» — это режимы захвата |
| `090` §1.2:47 | `078` §3.5:163, `SNAPSHOT_RECORDS` | запись `child_frame` = объект 0x0405 / отдельная запись 0x0206 |
| `090` §5:146 | `090` §5:153 | `full` = freeze / freeze = операция лока |
| `078` §3.5:171 | там же | версия 1 принимается / одна текущая версия |
| `078` §3.5:151 | `090` §1.1:16 и реестр | поля 0x0102: без состояния оболочки / с ним |
| `070` §4:75 | `078` §3.5:169 | bootstrap читает рассылку и слепок / это ядерные объекты |
| `070` §5:86 | `070` §2:24-25, `075` §6 | «флаг slave» / флаг упразднён |
| `070` §3:57, 62 | `030` §1:10-13 | `kernel_create_room_atomic` / две двери |
| концепт `090`:83 | концепт `090`:106, ТЗ §6 п.1 | паспорт машины сверяет ядро / забота модуля |
| концепт `090`:7, 74, 33 | арх `090` §6, §5 | две операции / три двери; «I родителя тянет I детей» / поток несёт кадры |
| концепт `090`:74 | арх `090` §6:175 | «НЕ ТРОГАТЬ: пауза» / префикс `kernel_` |
| концепт `078`:5, 38 | арх `075` §3.1, арх `078` §3.5:153-155 | собственный конверт рамок / один блок 078; вложенная комната, блоб байтами / нет |
| концепт `041` п.1:556 | плашка п.6, `general-coding:211`, `rules_imports.py:65, 262` | белый список: семь мест / «никаких исключений» / линтер знает ещё `detached.py`, `text_protocol.py`, `notifications.py` |
| концепт `040`:17 | арх `040` §5а:598-610 | только волны / слой запросов, подтверждения лока — запросы |
| концепт `075`:14, 81; арх `075`:22 | арх `045` | пул — «043» / «045» |
| `040` §1.1:27-35 «(TODO)» | файлы `050`, `041`, `044`, `042`, `043`, `090` написаны | устаревшие пометки |
| `078` §7:219, 253 ⬜ | `kernel/serialization/`, `tests/golden/serialization_078/` | устаревшие ⬜ |
| `030` §4.3:82, §6:91 | `settings.py` `container_*`, `rooms/launch.py` | «контейнер — TODO» / реализован |

---

## §3. Тесты области (канон ↔ код)

- **`tests/contract/repo/test_glossary.py`, `test_canon_guard.py`** — 25 тестов, зелёные; `canon_guard.py check` — 151 файл, печать совпадает; `update_registries.py` — без изменений на HEAD. Сильное: реестр глоссария уже **сам находит** 82 функции «есть в коде, нет в доках» (`GLOSSARY.md` §«Конфликты», 86 записей) — то есть расхождение §2в видно автоматически. Слабое: по замыслу «конфликт — не ошибка сборки», и ни один тест не падает при росте этого списка; за пять заходов он вырос до 86 и никто его не читал (в отчётах 1.11–1.15 на него ссылок нет). Нет и сверки обратной стороны (имя в каноне без кода — `kernel_get_current_tool_atomic`, `kernel_create_room_atomic`) — генератор глоссария отсеивает «семейные упоминания» и «снесено», но не «не существует».
- Настройки: генератор глоссария считает «Настройки: 400», но 58 имён из `kernel/settings.py` в каноне отсутствуют (§2д) — реестр их получает из кода, канон — нет; теста «настройка кода ↔ строка канона» нет.
- Каталог событий `events_catalog_scopes.md` — не канон и не реестр: правится руками, строки 25/35 без имён, пула воркеров нет; линтер имён событий (`tools/lint`, правило по скоупу) его читает, но полноты не проверяет.
- Дублей тестовых помощников и тестов-грепов исходников в этой области не искал (вне лупы).

---

## §4. Что сделано хорошо

- Арх `043` (замена файла целиком) и арх `045` — канон совпадает с кодом по всем дверям, гейтам, настройкам и событиям, включая «третий круг» (`try_*`, `async_session`, `failed_link`); навыки `multimodal-manager`/`effectors` ссылаются на канон, а не на ТЗ.
- Арх `078` §3.5 зона 0x0400 — полная и точная таблица девяти видов с делением «ядерные/владельческие» (`:158-169`), совпадает с `kernel/channels/kinds.py:30-39` до поля.
- Арх `040` §5а «Слой запросов» (`:610`) — один абзац, но он точен по именам, охватам, настройкам и инварианту; арх `006` `Mailbox` внесён; арх `010` §4 четвёртое размещение `remote` и `hold_until_adopted` — по коду.
- Арх `030` §4.2:72 (воскрешение из снимка) и арх `060` «Обязательные функции» (`capture` вторым аргументом) — внесены дословно по спискам исполнителей.
- Навык `snapshots` точнее канона: сигнатуры материализации, порядок freeze и `abort_on_incomplete=False` в нём верны — следующий исполнитель, читающий навык, не ошибётся; ошибётся читающий канон.
- Реестры перегенерированы, печать канона цела, `CANON_MANIFEST` актуален.

---

## §5. Вопросы архитектору

1. **Сверка С1–С12 из `phase1_15e_canon_edits.md` не внесена целиком.** Это двенадцать мест в `040`/`078`/`090`/bootstrap, где текст, внесённый в `eb2ce73`, расходится с кодом 1.15д (порядок freeze, поля записей, двери загрузки, линии детей, потоки канала, падение держателя, версия записи тела). Варианты: (а) внести С1–С12 как есть — код не меняется; (б) считать внесённую редакцию вердиктом и переделывать код (freeze «сначала I, потом дети» ломает вложенность кадров; «читатель принимает версию 1» требует кода совместимости, который вердиктом 1.15д снят); (в) часть так, часть иначе. Рекомендация — (а): исполнитель сверял каждый пункт с кодом и прогонами, а внесённая редакция содержит и внутренние противоречия (`090` §6:165 «(i_frame, p_frames[]) по материализованному миру»).
2. **Кто хозяин зеркалирования глобальных и разбора волн — ядро или bootstrap?** В коде с 1.14 — ядро (обработчик волны у менеджера глобальных, дверь только ядру); арх `040` §5.1–5.2 и арх-док bootstrap §14 и таблица объектов по-прежнему говорят «bootstrap». Если вердикт 1.14 в силе — три места канона правятся; если нет — код 1.14/1.15 нарушает канон, и это надо сказать явно.
3. **Отмена операции мирового лока при неполном «замри» — свойство операции?** Код и `090` §5 говорят «да» (снимок продолжает), `040` §5б:633 — «всегда отменяет». Рекомендация — внести С9/2.1: переключатель — свойство операции, у проверки активностей — отмена, у снимка — продолжение с пометкой когерентности.
4. **Слой запросов в концепции.** Арх `040` §5а описывает запросы с ответами, охваты и таблицу поддерева как механику ядра, концепт `040` знает только волны. Нужен ли абзац концепции (что это и зачем, без имён) рядом со строкой о рассылке — или слой запросов считается «как», а не «что»? Рекомендация — абзац в концепт `040` («разговоры с ответами — слой запросов; подтверждения лока и заявки корню — запросы»), иначе плашка п.1 обяжет следующего исполнителя задавать этот вопрос снова.
5. **Белый список «мимо актов».** Линтер держит исключения для `detached.py`, `text_protocol.py`, `notifications.py`, `bootlog.py`, которых в концепте `041` нет (есть `channel.py`, `executor.py`); источник правила в линтере — ТЗ 1.11б. Либо дописать их в белый список концепта (рекомендую — отчёты 1.11а/1.11б так и просили), либо убрать из линтера и переписать код. Плашка п.6 при этом не упоминает, что белый список существует, — стоит ли одной фразы «кроме белого списка концепта 041»?
6. **Паспорт машины в концепте `090`.** Строка 83 говорит, что ядро сверяет хеши машины при загрузке, строка 106 — что паспорт вне ядра (вердикт 1.15 §1 п.1–4). Снять абзац «Паспорт машины» или переписать как обязанность модуля трассировки?
7. **`CURRENT.toml` после сдачи.** Маркер по-прежнему `area=kernel, tz=1.15e`. Если 1.15 закрыт, а 1.16 не открыт — нужно ли нейтральное значение (например, `area = "none"`), чтобы сторож не считал любые правки ядра легальными «по 1.15е»? И нужен ли в генплане явный признак «сдан» по строкам — сейчас его нет, и состояние проекта из `master_plan.md` не читается.
8. **Имена `kernel_get_current_tool_atomic` (арх `044`, навык `tools:77`) и `kernel_create_room_atomic` (арх `070` §3)** — существуют только в документах. Переименовать в каноне по коду (`kernel_find_current_tool_atomic`; две двери `030`) или переименовать код? Рекомендация — канон по коду: имена кода уже сверены навыками и тестами.
9. **82 функции «есть в коде, нет в доках»** (глоссарий §«Конфликты»). Это не только внутренние двери: `kernel_materialize_snapshot_async`, `kernel_concatenate_text_chunks_atomic`, `kernel_serialize_non_atomic` и семейство, `kernel_*_stdio_handle_*`, двери модульных настроек — публичная поверхность `ModuleContext`. Нужен ли регламент «каждая дверь `ModuleContext` — строка в арх-доке своей подсистемы» и тест, падающий на новом конфликте этого вида? Без него список будет расти по заходу.
