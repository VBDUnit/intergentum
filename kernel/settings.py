# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настройки ядра — неизменяемый объект; значения даёт до-ядерный `main` (чтение файлов — до ядра, 070 §2)."""
import os

from kernel.language import AUTO, LANGUAGE_SETTINGS
from sync.settings import DEBUG_MINIMAL, DEBUG_MODES, DEBUG_OFF

#: Классы изменяемости настроек извне (ТЗ 1.15е-0 §3; дверь — `kernel_config_async`): `live` — применяется сразу и
#: пишется в файл; `restart` — пишется, действует после перезапуска; `fixed` — извне не меняется.
CONFIG_LIVE = 'live'
CONFIG_RESTART = 'restart'
CONFIG_FIXED = 'fixed'
CONFIG_CLASSES = (CONFIG_LIVE, CONFIG_RESTART, CONFIG_FIXED)

#: Реакции настроек менеджера блоков — одно имя на всю систему (ТЗ 1.15ж, пакет 4.9: S-11): владелец значения —
#: таблица настроек, читатели сравнивают с константой, не с литералом.
REACTION_WARN = 'warn'
REACTION_RAISE = 'raise'
REACTION_REFUSE = 'refuse'
REACTION_IGNORE = 'ignore'
REACTION_KEEP_HOT = 'keep_hot'

KIB = 1024
MIB = 1024 * KIB
GIB = 1024 * MIB

#: Настройки менеджера блоков (концепт 010 «Менеджер блоков»; арх 040 §6.2; `design_block_manager.md` §3.12):
#: имя → (значение по умолчанию, проверка). Физика каждого числа — комментарием рядом с ним.
BLOCK_SETTING_SPECS = {
    # Шапка блока — копия первых байт, резидентная всегда: 4 КиБ покрывают сигнатуры форматов и заголовки с
    # размерами (концепт 010 «Шапка блока»).
    'block_header_size': (4 * KIB, 'positive_int'),
    # Порог вечной холодности: больше 1 ГиБ в ОЗУ не поднимается никогда (концепт 010 «Вечно холодные»).
    'block_always_cold_threshold': (GIB, 'positive_int'),
    # Пороги включения фоновой статистики: 30 % ОЗУ машины ИЛИ 32 ГиБ — любой (концепт 010).
    'block_swap_start_percent': (30, 'percent'),
    'block_swap_start_bytes': (32 * GIB, 'positive_int'),
    # Целевая нагрузка: min(50 % ОЗУ, 32 ГиБ) — выше охлаждаем, ниже «цель − гистерезис» греем (концепт 010).
    'block_swap_target_percent': (50, 'percent'),
    'block_swap_target_bytes': (32 * GIB, 'positive_int'),
    # Гистерезис цели: min(2 % ОЗУ, 1 ГиБ) — мёртвая зона против дребезга у границы (концепт 010).
    'block_swap_hysteresis_percent': (2, 'percent'),
    'block_swap_hysteresis_bytes': (GIB, 'positive_int'),
    # Период фонового такта — минута (концепт 010 «Частота фоновой проверки»).
    'block_swap_period': (60.0, 'positive_seconds'),
    # Реакция на флаг «ошибочный»: `warn` — чтение с предупреждением, `raise` — исключение (арх 010 §4).
    'block_corrupted_reaction': (REACTION_WARN, (REACTION_WARN, REACTION_RAISE)),
    # Предупреждений о чтении ошибочного блока — не больше N на блок за такт (вердикт 1.6 п.8): шторм не сигнал.
    'block_corrupted_warnings_per_tick': (1, 'positive_int'),
    # Кусочный хеш — по умолчанию выключен: ресурсоёмок (концепт 010 «Проверка хеша файла»).
    'block_hash_check': (False, 'bool'),
    # Потолок размера блока для таблицы хешей: 4 ГиБ (вердикт 1.6 п.9) — выше только отпечаток.
    'block_hash_max_size': (4 * GIB, 'positive_int'),
    # Кусок хеша и окно ввода-вывода: 4 МиБ (вердикт 1.6 п.4) — дочитывать до границы куска не дольше долей секунды.
    'block_chunk_size': (4 * MIB, 'positive_int'),
    # Верхняя граница разового чтения: 1 ГиБ (концепт 010 «Чтение чанка»: исключить чтение слишком больших объёмов).
    'block_max_read_bytes': (GIB, 'positive_int'),
    # Каталог свопа (абсолютный путь); `None` — своп выключен (WARNING при старте).
    'block_swap_dir': (None, 'optional_str'),
    # Своп выключен, а блок из байт вечно холодный: `refuse` — отказ, `keep_hot` — горячим с WARNING (вердикт п.12).
    'block_no_swap_policy': (REACTION_REFUSE, (REACTION_REFUSE, REACTION_KEEP_HOT)),
    # Бюджет своп-двойников горячих блоков: по умолчанию равен цели (32 ГиБ); сверх — удаляются давние (вердикт п.10).
    'block_swap_twin_budget': (32 * GIB, 'non_negative_int'),
    # Запись в файл под блоком-ссылкой публичным актом: `warn` — оповещение (по умолчанию), `refuse` — отказ (040 §6.2).
    'block_linked_file_write': (REACTION_WARN, (REACTION_WARN, REACTION_REFUSE)),
    # Изменение наблюдаемого файла помечает блок ошибочным — по умолчанию выключено (концепт 010 «Меры защиты»).
    'block_watch_marks_corrupted': (False, 'bool'),
    # Разделяемый лок файла-ссылки на POSIX — по умолчанию выключен: дескриптор на каждую ссылку (вердикт п.5).
    'block_link_shared_lock': (False, 'bool'),
    # Потолок числа наблюдений ОС за файлами (своп-файлы и файлы-ссылки вместе): 512 — заведомо ниже лимитов
    # подписок ОС; при заполнении ссылка вытесняет наблюдение за своп-файлом (вердикт архитектора, отчёт 1.6 в. 4).
    'block_watch_limit': (512, 'positive_int'),
    # Ссылке не хватило наблюдения и вытеснять нечего: `ignore` — молча, `warn` — WARNING (по умолчанию),
    # `raise` — отказ создать блок-ссылку. Наблюдение — помощь, не защита: сверка отпечатков работает и без него.
    'block_watch_exhausted_reaction': (REACTION_WARN, (REACTION_IGNORE, REACTION_WARN, REACTION_RAISE)),
}
BLOCK_SETTINGS = tuple(BLOCK_SETTING_SPECS)

#: Настройки менеджера глобальных переменных (арх 040 §5; навык `globals-manager` §10). Раскладку сегмента
#: определяет корень при создании: дети берут её из шапки сегмента, а не из своих настроек.
GLOBALS_SETTING_SPECS = {
    # Имя сегмента глобальных: `None` — мы корень и создаём сегмент сами; иначе — подключиться к корню по имени
    # из конфигурации запуска (070 §2).
    'globals_segment': (None, 'optional_str'),
    # Объём кластера — единицы синхронизации: 1 МиБ (арх 040 §5.1, вердикт v26.53-kh).
    'globals_cluster_bytes': (MIB, 'positive_int'),
    # Политика кусков: свободных меньше 2 — выделить, больше 4 — освободить (навык §2).
    'globals_min_free_clusters': (2, 'positive_int'),
    'globals_max_free_clusters': (4, 'positive_int'),
    # Предел числа кластеров обычного хранилища: 256 × 1 МиБ — четверть гигабайта переменных; толстые — тоже номера.
    'globals_max_clusters': (256, 'positive_int'),
    # Ёмкость каталога: 65 536 записей (сотни–тысячи переменных с запасом; потолок концепта — 1 090 592).
    'globals_catalog_capacity': (65536, 'positive_int'),
    # Ядерное хранилище (правило несмешивания): переменных единицы — кластер 64 КиБ, до 16 кластеров, каталог 1024.
    'globals_kernel_cluster_bytes': (64 * KIB, 'positive_int'),
    'globals_kernel_max_clusters': (16, 'positive_int'),
    'globals_kernel_catalog_capacity': (1024, 'positive_int'),
    # Слотов держателей на замок: читатели — по процессу (десятки процессов, 64 — запас на порядок); ожидающие
    # писатели — по процессу (16).
    'globals_reader_slots': (64, 'positive_int'),
    'globals_writer_slots': (16, 'positive_int'),
    # Порог долгого удержания замка: 10 с при удержании в микросекунды. Живой держатель замок не теряет — ожидающий
    # выдаёт предупреждение `globals.long_hold` (вердикт 1.8, вопрос 9: смерть — только pid + жетон старта).
    'globals_long_hold_threshold': (10.0, 'positive_seconds'),
    # Период фона корня (пул 2/4, заявки детей, heartbeat корня): 20 мс — ребёнок ждёт кусок не дольше десятков мс.
    'globals_maintenance_period': (0.02, 'positive_seconds'),
    # Старое значение в нагрузке события изменения — выключено: его добыча стоит лишнего чтения (арх 040 §5.3).
    'globals_old_value_in_event': (False, 'bool'),
    # События на чтениях — выключены: иначе шторм на горячем пути; включаются для отладки и аудита (арх 040 §5.3).
    'globals_read_events': (False, 'bool'),
    # Срок дыры в нумерации волн зеркала (ТЗ 1.15ж, пакет 6.6): писателей у хранилища несколько, их волны идут разными
    # каналами и обгоняют друг друга — дыра обычно закрывается за такт стока (запасной период 1 с) плюс доставку.
    # Дыра дольше 9,05 с — волна потеряна (писатель умер между записью и стоком, волна не влезла в рассылку): запрос
    # слепка у корня хранилища-источника.
    'globals_mirror_gap_timeout': (9.05, 'positive_seconds'),
    # Период наблюдателя паузы мира (ТЗ 1.15з §2.1–2.2): паузу, поставленную соседом по сегменту, процесс узнаёт
    # только чтением флага — события о чужой записи у него нет. Раз в период флаг читается (одно чтение сегмента), на
    # переходе рабочие часы начинают или кончают стоять, ждущие снятия будятся. Погрешность часов и задержка
    # «отмирания» — не больше периода; 0,1992 с глазом не видно, а опрос — пять чтений в секунду.
    'globals_pause_poll_period': (0.1992, 'positive_seconds'),
}
#: Движок деревьев утверждений (заход 1.9; концепт 042; арх 042 §3, §5, §7).
RULES_SETTING_SPECS = {
    # Предельный размер сериализованного объяснения провала: 64 КБ (концепт 042 «Проброс причины»), дальше —
    # усечение хвоста с явной пометкой.
    'rules_max_reason_bytes': (64 * KIB, 'positive_int'),
    # Диагностика лживых деклараций sync_allowed: синхронная проверка в синхронном контексте дольше порога —
    # предупреждение. 0 — выключено (концепт 042: «система вправе, но не обязана»; по умолчанию выключено).
    'rules_sync_check_warning': (0.0, 'non_negative_seconds'),
    # Плейсхолдер ВНУТРИ текста параметра узла: выключено — простая склейка движка (строки и числа); включено — рендерер
    # текста ядра (заход 1.12) с его возможностями; синтаксис `{{global.*}}` общий. Рендерер неатомарен и под замком
    # запрещён — узел с таким параметром снимает у дерева «можно синхронно» (вердикт к отчёту 1.9, вопрос 9).
    'rules_full_render_parameters': (False, 'bool'),
    # В причинах провала показывать исходный шаблон параметра, а не подставленное значение: значение глобальной
    # переменной (секрет) не утекает в причину и дальше в лог (вердикт к отчёту 1.9, вопрос 13).
    'rules_reasons_show_templates': (True, 'bool'),
}
#: Язык системы и менеджер тулов (заход 1.10; приложение к ТЗ 1.10 §7, §8).
#: Настройки менеджера активностей (арх 040 §3; ТЗ 1.15ж, пакет 6.14).
ACTIVITIES_SETTING_SPECS = {
    # Срок операций масштаба мира (снос мира, поиск сообщения и чанка во всех лентах): обход всех лент под замком
    # ядра не укладывается в микросекунды. 19,92 с — с запасом на мир в сотни тысяч сообщений; вложенная в
    # долгую операцию (загрузка снимка) живёт по меньшему из сроков.
    'activities_world_scan_deadline': (19.92, 'positive_seconds'),
    # Политика завершения процесса (концепт 030): Run кончается с главной комнатой, обрубая остальные корневые
    # (`main_room`, по умолчанию: первая корневая делает основную работу), или когда не останется ни одной комнаты без
    # эмиттера (`all_root_rooms`). Удержания Run откладывают конец при любой политике.
    'run_end_policy': ('main_room', ('main_room', 'all_root_rooms')),
}

#: Грубые часы ядра (заход К-2 ТЗ 2.6; вердикт В1).
CLOCK_SETTING_SPECS = {
    # Период грубых часов, миллисекунды: раз в период ядро зовёт акты времени и подменяет снимок; это же — объявленная
    # точность снимка и секундомера (± период) и квант их ожиданий. 1000 мс — секунда: сроки мира (таймауты ожиданий,
    # прогресс) считаются в секундах, точнее им не нужно; тестам нужен короче.
    'kernel_clock_period_ms': (1000, 'positive_int'),
}

#: Наблюдатель файловой системы ядра (ТЗ `TZ_kernel_fs_watcher` §1.7; решения владельца 24.10).
FILE_WATCH_SETTING_SPECS = {
    # Такт разбора сигналов ОС и записок обёртки файловых актов, миллисекунды: задержка доставки изменения
    # подписчику — до такта; секунда — как у грубых часов: людям и агентам точнее не нужно, тестам — короче.
    'fs_watch_tick_ms': (1000, 'positive_int'),
    # Период обхода места в запасном режиме (нет нативного механизма, пути пока нет): 2 с — как у прежнего опроса
    # модуля файлов (`[events].poll_seconds`); обход дерева дороже сигнала ОС на порядки.
    'fs_watch_poll_ms': (2000, 'positive_int'),
    # Потолок запомненных отпечатков у нативного наблюдателя (только недавно тронутые пути, решение владельца 24.10):
    # 4096 путей — десятки килобайт; вытесненный путь разбирается по сырому событию ОС.
    'fs_watch_fingerprint_limit': (4096, 'positive_int'),
    # Потолок живых наблюдателей на модуль: 64 — с запасом выше любого честного сценария и заведомо ниже лимитов
    # подписок ОС; отдельно от `block_watch_limit` — модули не съедают наблюдения менеджера блоков.
    'fs_watch_limit': (64, 'positive_int'),
    # Потолок файла для защищённого чтения `fs.binary.read_protected` (решение владельца 04.11): акт читает файл
    # целиком в память одним дескриптором — 16 МиБ хватает файлам, ради которых он есть (шрифты, включая крупные
    # коллекции, справочники); больше —
    # отказ `EFBIG`, вызывающий не поднимет потолок аргументом.
    'fs_deny_multilink_write': (True, 'bool'),
    'fs_read_protected_max_bytes': (16 * 1024 * 1024, 'positive_int'),
}

TOOL_SETTING_SPECS = {
    # Язык системы: `ru` / `en` / `auto` (язык ОС актом `sys.locale`, нет среди поддерживаемых — английский).
    # Фактический язык — в глобальной переменной `kernel_language`; умолчание всех функций с параметром языка.
    'kernel_language': (AUTO, LANGUAGE_SETTINGS),
    # Период тикера таймаутов инструментальных активностей: 1 Гц (арх 044 §7б); тестам нужен короче.
    'tools_timeout_tick': (1.0, 'positive_seconds'),
    # Квант ожиданий менеджера тулов (асинхронное удаление тула, ждун комнаты, ожидание завершения обвязки);
    # `None` — квант слоя примитивов.
    'tools_wait_quantum': (None, 'optional_positive_seconds'),
}
#: Структурный слой сериализации (заход 1.11а; `design_structural_serialization.md` §3.1).
STRUCTURAL_SETTING_SPECS = {
    # Порог размера тела чанка, с которого тело в файле (собственном или чужом) едет ссылкой на файл, а не
    # байтами, когда режим укладки ссылку разрешает; меньше порога — байтами всегда. Умолчание — 4 МиБ.
    'structural_file_ref_threshold': (4 * MIB, 'positive_int'),
}
#: Настройки транспорта между процессами (ТЗ 1.11б §2.9).
TRANSPORT_SETTING_SPECS = {
    # Квант ожиданий приёмопередатчика и каналов: 50 мс — межпоточный коридор слоя 006, не греет процессор.
    'transport_wait_quantum': (0.05, 'positive_seconds'),
    # Потолок входящей единицы нативного протокола — потолок блока 078: выше блок не собрать, значит заголовок врёт.
    'transport_max_unit_bytes': (4 * GIB, 'positive_int'),
    # Предел очередей принятых единиц приёмопередатчика (сообщений и объектов, каждой): 65 536 — секунды потока
    # мелких единиц при отставшем читателе; сверх него — закрытие с причиной `overflow` и WARNING, а не память без
    # края (ТЗ 1.15ж, пакет 6.23: TRN-10).
    'transport_receive_queue_units': (65536, 'positive_int'),
    # Порция чтения канала: 1 МиБ — как окно потокового чтения файлов.
    'transport_read_chunk_bytes': (MIB, 'positive_int'),
    # Хвост stderr дочернего процесса кольцевым буфером: 64 КиБ хватает на трассу падения.
    'transport_stderr_tail_bytes': (64 * KIB, 'positive_int'),
    # Ожидание штатного завершения ребёнка при закрытии перед принудительным: 5 с.
    'transport_kill_timeout': (5.0, 'positive_seconds'),
    # Срок тишины после смерти собеседника (ТЗ 1.15и §2.2): читатель стоит в ожидании байтов и не получает ни одного
    # дольше этого — «собеседник мёртв». Нужен только, когда трубу держит кто-то ещё (внук) и конца потока не будет:
    # у мёртвого писателя байты в трубе читаются сразу, конец потока приходит сразу. Срок покрывает задержку задачи
    # чтения на нагруженной машине с запасом и меньше `transport_kill_timeout`: ~2 с.
    'transport_peer_dead_grace': (1.992, 'positive_seconds'),
}
#: Реакции пула воркеров на объекты, оставшиеся в воркере после аренды (ТЗ 1.11г §1 п.16).
LEFTOVER_DISCARD = 'discard'
LEFTOVER_WARN = 'warn'
LEFTOVER_POLICIES = (LEFTOVER_DISCARD, LEFTOVER_WARN)
#: Умолчания экземпляров пула воркеров (ТЗ 1.11г §1 п.16–17); экземпляр вправе задать своё в конструкторе.
WORKERS_SETTING_SPECS = {
    # Остались объекты, которые владелец аренды не освободил: `discard` — воркер списывается (падение воркера —
    # штатный исход), `warn` — только предупреждение, объекты удаляются, воркер возвращается в пул.
    'workers_leftover_objects': (LEFTOVER_DISCARD, LEFTOVER_POLICIES),
    # Аренда без вызовов дольше этого — принудительный выход (воркер убит и списан); `None` — без предела.
    'workers_lease_idle_timeout': (None, 'optional_positive_seconds'),
    # Потолок аренд на один воркер, после него воркер пересоздаётся (против медленных утечек); 0 — без потолка.
    'workers_max_leases_per_worker': (0, 'non_negative_int'),
    # Писать оповещения ядра о событиях пулов воркеров (запуск, смерть, задачи, выдача и возврат).
    'workers_trace_notifications': (False, 'bool'),
}
#: Менеджер мультимодального контента (ТЗ 1.11г §2.5; арх 043 §8а — настройки `[pool].*`).
MULTIMODAL_SETTING_SPECS = {
    # Потолок всех воркеров пула менеджера; `None` — умолчание пула воркеров (max(2, число ядер)).
    'multimodal_pool_max_workers': (None, 'optional_positive_int'),
    # Потолок свободных воркеров; `None` — умолчание пула воркеров (min(3, число ядер)).
    'multimodal_pool_max_free': (None, 'optional_non_negative_int'),
    # Таймаут задачи эффектора в пуле: 120 с — кодирование крупного контента легитимно дольше типовых операций.
    'multimodal_pool_task_timeout': (120.0, 'positive_seconds'),
    # Сколько задач одного эффектора исполняются одновременно; 0 — без лимита (лимит по ключу пула).
    'multimodal_pool_max_per_effector': (0, 'non_negative_int'),
    # Режим воркеров пула: `process` — отдельные процессы; `in_process` — для отладки (копии, таймаут лишь сообщает).
    'multimodal_pool_mode': ('process', ('process', 'in_process')),
    # Потолки структуры анализатора и генератора: байты строк и байтовых значений, глубина вложенности.
    'multimodal_structure_max_bytes': (MIB, 'positive_int'),
    'multimodal_structure_max_depth': (32, 'positive_int'),
    # Маршрутизатор: максимум звеньев маршрута по умолчанию (1–256), закреплённые маршруты (строки
    # `тип_из|тип_в|эффектор,эффектор` — используются без поиска, невозможное — ошибка) и исключённые из автомаршрутов.
    'multimodal_route_max_steps': (3, 'positive_int'),
    'multimodal_route_pins': ((), 'str_tuple'),
    'multimodal_route_excluded': ((), 'str_tuple'),
    # Дедлайн цепочки (арх 043 «Предел времени»; ТЗ 1.15ж, пакет 6.4) = Σ пределов звеньев × множитель + запас:
    # множитель 1.2 — пределы паспортов честные, но машина под нагрузкой медленнее эталонной на десятки процентов;
    # запас 10 с — постоянная цена цепочки (подъём воркера, укладка тел, передача), не зависящая от звеньев.
    'multimodal_chain_deadline_factor': (1.2, 'positive_number'),
    'multimodal_chain_deadline_extra': (10.0, 'non_negative_seconds'),
}
#: Менеджер модулей (ТЗ 1.13 §2.4).
MODULES_SETTING_SPECS = {
    # Небезопасные модули (папка `unsafe_*` / `*_unsafe`): выключено — не грузятся; включено — грузятся как есть,
    # линтер правила внешней среды на них не проверяет (ТЗ 1.13 §1 п.10 — для тех, кому безопасность актов не нужна).
    'modules_allow_unsafe': (False, 'bool'),
    # Общий дедлайн ожидания живых исполнений тулов и эффекторов модуля при выгрузке: 30 с, дальше — предупреждение и
    # принудительное снятие остатков (ТЗ 1.13 §1 п.9).
    'modules_unload_timeout': (30.0, 'positive_seconds'),
    # Диагностика «тяжёлое в init»: init дольше порога → WARNING `modules.slow_init`; 0 — выключено.
    'modules_init_warning': (0.0, 'non_negative_seconds'),
    # Ждать ли при выгрузке завершения живых вызовов публичных функций модуля (в пределах того же
    # `modules_unload_timeout`); выключено — только WARNING `modules.unload_busy` при живых вызовах.
    'modules_unload_wait_public_calls': (True, 'bool'),
}
#: Каналы миров, рассылка и процессные комнаты (ТЗ 1.14 §2.6; записка `design_process_rooms.md`).
CHANNELS_SETTING_SPECS = {
    # Окно дедупа волн по числу: 4096 номеров — на порядки больше волн, одновременно гуляющих по дереву (волна
    # проходит его за миллисекунды), и 64 КиБ памяти номеров.
    'broadcast_dedup_window_size': (4096, 'positive_int'),
    # Окно по возрасту: 60 с — волна, не дошедшая за минуту, уже не дойдёт (каналы — пайпы одной машины).
    'broadcast_dedup_window_age': (60.0, 'positive_seconds'),
    # Потолок уложенной волны: 64 КиБ — волна идёт в каждый процесс дерева и кодируется под замком ядра; жирное
    # возят адресно (040 §5а).
    'broadcast_max_bytes': (64 * KIB, 'positive_int'),
    # Буфер входящих сообщений потребителя канала: 4096 — живая переписка комнаты за минуты; выше — потребитель не
    # читает, копить дальше — утечка памяти (переполнение — сброс новых с оповещением, чтение не встаёт).
    'channel_owner_buffer_messages': (4096, 'positive_int'),
    # Очередь записи сообщений канала: 4096 — то же число по другую сторону трубы; полна — ошибка отправителю.
    'channel_write_queue_messages': (4096, 'positive_int'),
    # Потолок очереди вниз процессной комнаты у родителя (сообщения, ждущие места в очереди записи канала): в четыре
    # очереди записи — отправитель ждёт с обратным давлением, по ½ и ¾ — предупреждения о замедлении, сверх —
    # комната умирает с причиной (вердикт 6.3 ТЗ 1.15ж): копить дальше — утечка памяти при читателе, который встал.
    'room_outbox_messages': (4 * 4096, 'positive_int'),
    # Контейнерная изоляция комнат (030 §4.3): для пользователей выключена до решения докер-обвязки (ТЗ 1.14 §1 п.15);
    # стенд включает её у себя для пробной ветки.
    'container_enabled': (False, 'bool'),
    # Исполнитель контейнеров и стоковый образ без поставки своего: Python той же ветки, что у системы.
    'container_runtime': ('docker', 'str'),
    'container_image': ('python:3.13-slim', 'str'),
    # Лимиты контейнера: процессоры — 0 (без ограничения, как у самого докера); память — 4 ГиБ (агентная система с
    # контентом в ОЗУ, но не вся машина); процессов — 1024 (страховка от форк-бомбы недоверенного кода); разделяемая
    # память контейнера — 256 МиБ (свой сегмент глобальных: докер по умолчанию даёт 64 МиБ /dev/shm).
    'container_cpus': (0.0, 'non_negative_number'),
    'container_memory': ('4g', 'str'),
    'container_pids_limit': (1024, 'positive_int'),
    'container_shm_size': ('256m', 'str'),
    # Каталог тел хоста для контейнерных детей (ТЗ 1.15 §1 п.36, режим `mount` настройки `snapshot_container_bodies`):
    # примонтирован в контейнер только на чтение при его старте; пусто — режим `mount` отказывает с текстом.
    'container_bodies_dir': (None, 'optional_str'),
}
WORLD_LOCK_SETTING_SPECS = {
    # Реестр таймаутов мирового лока — в одном месте (навык `kernel-lock` §9; ТЗ 1.15 §2.2). Длительности, не
    # абсолюты: монотонные часы разных миров несравнимы.
    # Дедлайн операции под локом по умолчанию: 5 с — порядок «дело в замершем мире» (снимок матрёшки, перекличка);
    # дольше мир стоять не должен, кому надо дольше — задаёт явно при захвате.
    'world_lock_grant_deadline': (5.0, 'positive_seconds'),
    # Запас арбитра сверх дедлайна до протухания гранта: 1 с — доставка «освободи» по дереву с запасом на
    # загруженную машину; меньше — протухание ловило бы честные освобождения в пути.
    'world_lock_expiry_margin': (1.0, 'positive_seconds'),
    # Ожидание подтверждений «залочился»/«разлочился»: 2 с — волна проходит дерево за миллисекунды, запас —
    # на процесс, которому только что дали замок, и на контейнер.
    'world_lock_ack_deadline': (2.0, 'positive_seconds'),
    # Самоотпуск мира без «отомри»: обязан пережить дедлайн операции и оба ожидания, иначе дети отмирают посреди
    # дела (инвариант проверяется ниже): 9 с > 5 + 2 + 1.
    'world_lock_self_release': (9.0, 'positive_seconds'),
}
#: Снимки и целостность ядра (ТЗ 1.15 §1 п.31, §2.9; записка `design_snapshots_and_world_lock.md` §4–§5).
SNAPSHOT_SETTING_SPECS = {
    # Сверять код ядра (`kernel/`, `sync/`) с таблицей `kernel_table.toml` при сборке: расхождение — отказ сборки.
    # Выключена — таблица не сверяется, хеш ядра считается всё равно (он идёт в заголовок кадра снимка).
    'kernel_integrity_check': (True, 'bool'),
    # Порог замера функций состояния модулей под замком (`get_i_state`/`get_p_state`, пер-туловая пара): 20 мс —
    # на два порядка больше честной функции (ссылки и лёгкие структуры) и меньше заметной глазу остановки мира;
    # 0 — замер без предупреждений.
    'snapshot_module_state_warning': (0.02, 'non_negative_seconds'),
    # Потолок журнала изменений (оценка в байтах): 64 МиБ — часы истории лент при обычной болтовне агентов;
    # переполнение — обрезка с головы, отстающий контекст теряет базу и отдаёт I.
    'snapshot_journal_max_bytes': (64 * MIB, 'positive_int'),
    # Период сбора внешних фактов (память, процессы) по умолчанию: 5 с — медленнее кадров, быстрее человека.
    'snapshot_facts_period': (5.0, 'positive_seconds'),
    # Пропуск мира в перечне процессов сети (не ответил к дедлайну такта): одиночный — INFO (перегруз, сбор мусора),
    # три подряд одного мира — WARNING `snapshots.facts_partial`: полтора десятка секунд молчания при периоде 5 с —
    # уже не дрожание (ТЗ 1.15ж, пакет 6.25; арх 090).
    'snapshot_facts_partial_streak': (3, 'positive_int'),
    # Ожидание кадров детей при строгом снимке (решение архитектора к отчёту 1.15ж, вопрос 1): каждый мир, пересылая
    # «сними I» вниз, даёт детям `max(W − floor, 0) × factor + floor` от своего срока W — без знания глубины.
    # Доля 0,75 оставляет миру четверть срока сверх минимума на свой кадр и ответ; минимум 0,905 с — кадр зеркала
    # снимается под замком за миллисекунды, остальное — доставка по каналу; на глубине срок к нему и сходится.
    'snapshot_child_wait_factor': (0.75, 'open_fraction'),
    'snapshot_child_wait_floor': (0.905, 'positive_seconds'),
    # Тела нет ни в кадре, ни в коллекции тел при загрузке (ТЗ 1.15 §1 п.3): `refuse` — отказ фазы 1 с перечнем
    # знаков, мир не тронут; `corrupted` — блок не больше шапки с текстом о проблеме, помеченный ошибочным.
    'snapshot_missing_body': ('refuse', ('refuse', 'corrupted')),
    # Потолок очереди записи канала вверх, при котором кадр ребёнка роняется (ТЗ 1.15 §2.7): при живом родителе
    # очередь пуста; 16 единиц в полёте — родитель замер (мировой лок, стоп-мир), не буфер.
    'snapshot_child_frame_queue': (16, 'positive_int'),
    # Тела контейнерному ребёнку (ТЗ 1.15 §1 п.36; записка §9.4) — у контейнера своя файловая система, пути хоста
    # недоступны: `refuse` — операция не начинается; `inline` — байты по каналу в пределах ниже; `mount` — каталог
    # `container_bodies_dir` примонтирован в контейнер, пути переписываются; `stub` — контейнерные комнаты не
    # поднимаются (оболочка с телом-обрывом). Умолчание `mount`: bind mount — штатный путь докера, без копий.
    'snapshot_container_bodies': ('mount', ('refuse', 'inline', 'mount', 'stub')),
    # Переполнение пределов `inline` или путь вне общего каталога `mount`: отказ операции / тело выброшено с
    # предупреждением, у ребёнка чанк ошибочный, остальное едет.
    'snapshot_container_bodies_overflow': ('refuse', ('refuse', 'corrupt')),
    # Пределы `inline`: одно тело — 16 МиБ (порядок единицы транспорта по трубе: больше — минуты под замком записи у
    # собеседника), всего — 192 МиБ (память заказа целиком в ОЗУ обеих сторон; тела крупнее — только `mount`).
    'snapshot_container_inline_chunk_bytes': (16 * MIB, 'positive_int'),
    'snapshot_container_inline_total_bytes': (192 * MIB, 'positive_int'),
    # Воскрешение тел при загрузке (арх 060): с этого индекса тела стартуют с задержкой — сто тел разом ещё не шторм.
    'snapshot_restore_jitter_threshold': (100, 'non_negative_int'),
    # Секунд разброса на единицу индекса сверх порога: тысяча тел разъезжается не более чем на девять секунд,
    # сотня — на секунду; случайная доля множителя — против ступенек-волн.
    'snapshot_restore_jitter_factor': (0.00905, 'non_negative_seconds'),
    # Горячая загрузка ждёт ответа ребёнка (вердикт 1(в) разбора bootstrap): дедлайн вливания из параметров загрузки
    # плюс этот запас на то, что вне вливания, — доставку снимка и материализацию у ребёнка (тела с диска). Полторы
    # минуты — порядок гигабайт тел с обычного диска; дольше — исход неизвестен, вызывающему ошибка по дедлайну.
    'snapshot_apply_delivery_allowance': (90.5, 'positive_seconds'),
}

#: Слой запросов (ТЗ 1.15е §2.12).
REQUEST_SETTING_SPECS = {
    # Умолчание ожидания ответов: замерший мир отвечает на чужие запросы только после «отомри», а стоит он до
    # самоотпуска (`world_lock_self_release`) — умолчание обязано пережить самоотпуск с запасом на доставку
    # (инвариант ниже).
    'request_deadline': (19.92, 'positive_seconds'),
    # Потолок живых ящиков у одного мира: тысячи одновременных чтений окон при материализации большого снимка
    # легальны; десятки тысяч — утечка клиента (отказ — у инициатора, не у дерева).
    'request_box_limit': (1992, 'positive_int'),
    # Потолок окна чтения тела чанка у другого мира: тот же предел, что у вложенного тела контейнеру — одна единица
    # транспорта разумного размера.
    'request_body_window_bytes': (16 * MIB, 'positive_int'),
    # С какого размера тело между процессами одной машины едет ссылкой на файл под удержанием: два чтения канала —
    # меньше дешевле скопировать через пайп, чем держать своп-файл до подтверждения.
    'channel_body_file_ref_threshold': (2 * MIB, 'positive_int'),
    # Сколько отправитель держит свой файл до подтверждения «усыновил»: отдельная от ожидания ответа настройка —
    # это удержание своп-файла.
    'channel_body_hold_deadline': (19.92, 'positive_seconds'),
}

#: Защищённые настройки модулей (ТЗ `TZ_kernel_protected_settings` §2.7; черновик архитектуры §5).
PROTECTED_SETTING_SPECS = {
    # Размер словаря модуля до шифрования: каскад на чистом Python — около 0,58 МиБ/с (замер этапа 1), и каждая запись
    # перешифровывает файл целиком: 9 МиБ — около 30 с на запись; больше — уже не настройки, а данные.
    'protected_settings_max_file_bytes': (9 * MIB, 'positive_int'),
    # Глубина вложенности словаря, считая путь: настройки модуля — дерево в несколько уровней, не база данных.
    'protected_settings_max_depth': (9, 'positive_int'),
    # Узлов во всём словаре модуля: токены сотен сервисов с запасом; больше — опять данные, а не настройки.
    'protected_settings_max_keys': (1992, 'positive_int'),
    # Длина одного имени в пути (символы): имена — идентификаторы сервисов и полей, не тексты.
    'protected_settings_max_name_chars': (205, 'positive_int'),
    # Синхронные двери — для мелочи (решение архитектора 24.10): строка до 256 символов или байты до 1024.
    'protected_settings_sync_value_chars': (256, 'positive_int'),
    'protected_settings_sync_value_bytes': (1024, 'positive_int'),
    # Синхронные двери — пока файл не больше 4 КиБ: чтение и запись такого файла — 16 мс на машине стенда (замер
    # этапа 1), в пределе 20 мс; цена вызова — размер файла (шифруется целиком), а не значения.
    'protected_settings_sync_file_bytes': (4 * KIB, 'positive_int'),
    # Прошлых версий про запас: порча одной версии и обрыв записи не стоят пользователю токенов.
    'protected_settings_generations': (5, 'positive_int'),
    # Срок ожидания замка записи: другой процесс пишет файл до предела — около 30 с (см. размер файла).
    'protected_settings_lock_deadline_sec': (30.0, 'positive_seconds'),
    # Файл главного ключа; `None` — `local.bin` рядом с `kernel_table.toml`.
    'protected_settings_key_path': (None, 'optional_str'),
    # Отвечать ли миру-ребёнку в контейнере (решение архитектора 24.10: запись из контейнера вверх — да): ложь —
    # обработчик родителя отказывает, у контейнера защищённых настроек нет.
    'protected_settings_containers': (True, 'bool'),
}

#: Обработка ошибок (арх 080 §2 «Общее правило перехвата и строгий режим»; заход 1.16): строгий режим — после доклада
#: воронкой исключение модульного кода перебрасывается вызвавшей операции ядра; по умолчанию выключен (операция
#: продолжается, вызов «не ответил»); тесты собирают ядро со строгим режимом. Отдельно от `debug` слоя примитивов.
ERRORS_SETTING_SPECS = {
    'strict_errors': (False, 'bool'),
}

#: Что хранит текущий файл настроек в папке пользователя (ТЗ `TZ_kernel_settings_storage_and_timers` §3.1; решение
#: архитектора 28.10, вопрос В1): только изменённые ключи — новые ключи и подписи приходят с `git pull` сами, сброс к
#: умолчанию — ключ убирается; либо полная копия файла умолчаний при первой записи.
#: Файл умолчаний настроек ядра в поставке — значения и разметка `#@` для окна настроек (решение архитектора 28.10,
#: вопрос В4); значения сверяет с умолчаниями этого класса contract-тест. Строковая функция путей, не обращение к диску.
KERNEL_DEFAULTS_PATH = os.path.join(os.path.dirname(__file__), 'settings.toml')
SETTINGS_STORAGE_CHANGES = 'changes'
SETTINGS_STORAGE_FULL_COPY = 'full_copy'
SETTINGS_STORAGE_SPECS = {
    'settings_storage': (SETTINGS_STORAGE_CHANGES, (SETTINGS_STORAGE_CHANGES, SETTINGS_STORAGE_FULL_COPY)),
}

EXTRA_SETTING_SPECS = {**BLOCK_SETTING_SPECS, **GLOBALS_SETTING_SPECS, **ACTIVITIES_SETTING_SPECS, **RULES_SETTING_SPECS,
                       **CLOCK_SETTING_SPECS, **FILE_WATCH_SETTING_SPECS, **TOOL_SETTING_SPECS,
                       **STRUCTURAL_SETTING_SPECS, **TRANSPORT_SETTING_SPECS, **WORKERS_SETTING_SPECS,
                       **MULTIMODAL_SETTING_SPECS, **MODULES_SETTING_SPECS, **CHANNELS_SETTING_SPECS,
                       **WORLD_LOCK_SETTING_SPECS, **SNAPSHOT_SETTING_SPECS, **REQUEST_SETTING_SPECS,
                       **ERRORS_SETTING_SPECS, **PROTECTED_SETTING_SPECS, **SETTINGS_STORAGE_SPECS}
EXTRA_SETTINGS = tuple(EXTRA_SETTING_SPECS)

#: Класс изменяемости настройки, если он не `restart` (умолчание: чтение один раз при старте — норма всех настроек).
#: `fixed` — то, что держит структуры процесса с момента сборки: квант замка, кольцо оповещений, пределы границы
#: актов, сверка целостности ядра, пути и имена сегментов (своп, сегмент глобальных, каталог тел контейнера);
#: `live` — только там, где у подсистемы-владельца есть крючок применения `_apply_config` (сторожа замка и актов
#: перечитывают `guards_measure`).
CONFIG_CLASS_EXCEPTIONS = {
    'debug': CONFIG_LIVE,
    'lock_quantum': CONFIG_FIXED,
    'notification_ring': CONFIG_FIXED,
    'act_max_objects': CONFIG_FIXED,
    'act_max_bytes': CONFIG_FIXED,
    'kernel_integrity_check': CONFIG_FIXED,
    'globals_segment': CONFIG_FIXED,
    'block_swap_dir': CONFIG_FIXED,
    'container_bodies_dir': CONFIG_FIXED,
}


def _check_block_value(name, value, rule):
    if isinstance(rule, tuple):
        if value not in rule:
            raise ValueError(f'{name} — одно из {rule}, получено {value!r}')
        return value
    if rule == 'bool':
        if not isinstance(value, bool):
            raise ValueError(f'{name} — булево, получено {value!r}')
        return value
    if rule == 'str':
        if not isinstance(value, str) or not value:
            raise ValueError(f'{name} — непустая строка, получено {value!r}')
        return value
    if rule == 'positive_number':
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not 0 < value < float('inf'):
            raise ValueError(f'{name} — конечное число > 0, получено {value!r}')
        return float(value)
    if rule == 'open_fraction':
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not 0 < value < 1:
            raise ValueError(f'{name} — доля строго между 0 и 1, получено {value!r}')
        return float(value)
    if rule == 'non_negative_number':
        if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
            raise ValueError(f'{name} — число ≥ 0, получено {value!r}')
        return float(value)
    if rule == 'optional_str':
        if value is not None and (not isinstance(value, str) or not value):
            raise ValueError(f'{name} — непустая строка или None, получено {value!r}')
        return value
    if rule == 'str_tuple':
        # Из файла настроек массив TOML приходит списком — он и есть кортеж по смыслу.
        if (not isinstance(value, (tuple, list)) or
                not all(isinstance(item, str) and item for item in value)):
            raise ValueError(f'{name} — кортеж непустых строк, получено {value!r}')
        return tuple(value)
    if rule == 'non_negative_seconds':
        if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
            raise ValueError(f'{name} — секунды ≥ 0, получено {value!r}')
        return float(value)
    if rule == 'positive_seconds':
        if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
            raise ValueError(f'{name} — положительные секунды, получено {value!r}')
        return float(value)
    if rule == 'optional_positive_seconds':
        if value is None:
            return None
        if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
            raise ValueError(f'{name} — положительные секунды или None, получено {value!r}')
        return float(value)
    if rule in ('optional_positive_int', 'optional_non_negative_int'):
        if value is None:
            return None
        rule = rule.removeprefix('optional_')
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f'{name} — целое, получено {value!r}')
    if rule == 'percent' and not 0 <= value <= 100:
        raise ValueError(f'{name} — проценты 0..100, получено {value!r}')
    if rule == 'positive_int' and value < 1:
        raise ValueError(f'{name} — целое ≥ 1, получено {value!r}')
    if rule == 'non_negative_int' and value < 0:
        raise ValueError(f'{name} — целое ≥ 0, получено {value!r}')
    return value


def validate_block_settings(given):
    """Проверить настройки менеджеров блоков, глобальных и движка правил, подставить умолчания; лишнее имя — ошибка."""
    unknown = set(given) - set(EXTRA_SETTING_SPECS)
    if unknown:
        raise TypeError(f'неизвестные настройки ядра: {sorted(unknown)}')
    out = {}
    for name, (default, rule) in EXTRA_SETTING_SPECS.items():
        out[name] = _check_block_value(name, given.get(name, default), rule)
    if out['globals_min_free_clusters'] > out['globals_max_free_clusters']:
        raise ValueError('globals_min_free_clusters больше globals_max_free_clusters: пул будет дёргаться')
    for prefix in ('globals_', 'globals_kernel_'):
        if out[prefix + 'cluster_bytes'] < 16 * KIB:
            raise ValueError(f'{prefix}cluster_bytes меньше 16 КиБ: разметка кластера съест его целиком')
    if out['block_header_size'] > out['block_always_cold_threshold']:
        raise ValueError('block_header_size больше block_always_cold_threshold: меняющих температуру блоков не будет')
    floor = out['world_lock_grant_deadline'] + out['world_lock_ack_deadline'] + out['world_lock_expiry_margin']
    if out['world_lock_self_release'] <= floor:
        raise ValueError(
            f'world_lock_self_release ({out["world_lock_self_release"]}) обязан быть больше суммы '
            f'world_lock_grant_deadline + world_lock_ack_deadline + world_lock_expiry_margin '
            f'({out["world_lock_grant_deadline"]} + {out["world_lock_ack_deadline"]} + '
            f'{out["world_lock_expiry_margin"]} = {floor}): иначе миры отпускают замок раньше, чем инициатор поймёт, '
            f'что подтверждений не будет (навык kernel-lock §9)')
    request_floor = out['world_lock_self_release'] + out['world_lock_ack_deadline']
    if out['request_deadline'] <= request_floor:
        raise ValueError(
            f'request_deadline ({out["request_deadline"]}) обязан быть больше суммы world_lock_self_release + '
            f'world_lock_ack_deadline ({out["world_lock_self_release"]} + {out["world_lock_ack_deadline"]} = '
            f'{request_floor}): замерший мир отвечает на чужие запросы только после «отомри», а стоит он до '
            f'самоотпуска (ТЗ 1.15е §2.12)')
    if out['block_swap_hysteresis_bytes'] >= out['block_swap_target_bytes']:
        raise ValueError('block_swap_hysteresis_bytes не меньше block_swap_target_bytes: мёртвая зона шире цели')
    if out['block_max_read_bytes'] < out['block_always_cold_threshold']:
        raise ValueError('block_max_read_bytes меньше block_always_cold_threshold: тело блока ниже порога вечной '
                         'холодности читается одним вызовом и должно помещаться в предел разового чтения')
    return out


class KernelSettings:
    """Настройки процесса ядра. Ядро файлов не читает: объект собирает `main` из `global_settings.toml`."""

    __slots__ = ('lock_quantum', 'long_hold_threshold', 'notification_ring', 'bootlog_whole_run', 'event_cascade_limit',
                 'atomic_act_threshold', 'atomic_act_lies_count', 'atomic_act_lies_window', 'act_max_objects',
                 'act_max_bytes', 'debug') + EXTRA_SETTINGS

    def __init__(self, *, lock_quantum=0.1, long_hold_threshold=0.15, notification_ring=256,
                 bootlog_whole_run=False, event_cascade_limit=16, atomic_act_threshold=0.3, atomic_act_lies_count=3,
                 atomic_act_lies_window=60.0, act_max_objects=10**6, act_max_bytes=10**12, debug=DEBUG_MINIMAL,
                 **block_settings):
        #: Режим отладки ядра (арх 040 §2): те же три режима, что у слоя примитивов; `off` — рабочий. От режима
        #: зависят сторожа, которые измеряют время актами: удержание замка и честность атомарных актов.
        if debug not in DEBUG_MODES:
            raise ValueError(f'debug — одно из {DEBUG_MODES}, получено {debug!r}')
        object.__setattr__(self, 'debug', debug)
        #: Квант ожидания `KernelLock` (навык `kernel-lock` §2: по умолчанию 100 мс — межпоточный коридор 006).
        if not isinstance(lock_quantum, (int, float)) or lock_quantum <= 0:
            raise ValueError(f'lock_quantum — положительные секунды, получено {lock_quantum!r}')
        #: Порог сторожа долгого удержания замка (навык `kernel-lock` §6: 50 мс — на два порядка больше
        #: микросекундной атомарной операции, но меньше заметной глазу задержки).
        if not isinstance(long_hold_threshold, (int, float)) or long_hold_threshold <= 0:
            raise ValueError(f'long_hold_threshold — положительные секунды, получено {long_hold_threshold!r}')
        #: Кольцо оповещений: 256 последних — хватает на дамп агонии и на кадр снимка между тактами.
        if not isinstance(notification_ring, int) or notification_ring < 1:
            raise ValueError(f'notification_ring — целое ≥ 1, получено {notification_ring!r}')
        #: Порог каскада «атомарная операция → синхронные обработчики → атомарная…» (концепт 050: 16 —
        #: глубже честная реакция не уходит, а кольцо через 16 разных модулей уже не случайность).
        if not isinstance(event_cascade_limit, int) or isinstance(event_cascade_limit, bool) or event_cascade_limit < 1:
            raise ValueError(f'event_cascade_limit — целое ≥ 1, получено {event_cascade_limit!r}')
        #: Сторож честности атомарных актов (арх 041 §2): порог 300 мс с запасом на лаги машины, N превышений
        #: за окно → WARNING `acts.atomic_lies`; единичное превышение — не событие.
        if not isinstance(atomic_act_threshold, (int, float)) or atomic_act_threshold <= 0:
            raise ValueError(f'atomic_act_threshold — положительные секунды, получено {atomic_act_threshold!r}')
        if (not isinstance(atomic_act_lies_count, int) or isinstance(atomic_act_lies_count, bool)
                or atomic_act_lies_count < 1):
            raise ValueError(f'atomic_act_lies_count — целое ≥ 1, получено {atomic_act_lies_count!r}')
        if not isinstance(atomic_act_lies_window, (int, float)) or atomic_act_lies_window <= 0:
            raise ValueError(f'atomic_act_lies_window — положительные секунды, получено {atomic_act_lies_window!r}')
        #: Лимиты границы актов (арх 041 §4): ≤ 10⁶ объектов и ≤ 10¹² байт на вызов, проверяются ДО клона.
        for label, value in (('act_max_objects', act_max_objects), ('act_max_bytes', act_max_bytes)):
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise ValueError(f'{label} — целое ≥ 1, получено {value!r}')
        object.__setattr__(self, 'atomic_act_threshold', float(atomic_act_threshold))
        object.__setattr__(self, 'atomic_act_lies_count', atomic_act_lies_count)
        object.__setattr__(self, 'atomic_act_lies_window', float(atomic_act_lies_window))
        object.__setattr__(self, 'act_max_objects', act_max_objects)
        object.__setattr__(self, 'act_max_bytes', act_max_bytes)
        object.__setattr__(self, 'lock_quantum', float(lock_quantum))
        object.__setattr__(self, 'long_hold_threshold', float(long_hold_threshold))
        object.__setattr__(self, 'notification_ring', notification_ring)
        object.__setattr__(self, 'bootlog_whole_run', bool(bootlog_whole_run))
        object.__setattr__(self, 'event_cascade_limit', event_cascade_limit)
        for name, value in validate_block_settings(block_settings).items():
            object.__setattr__(self, name, value)

    def __setattr__(self, name, value):
        raise AttributeError('KernelSettings неизменяем')

    def values(self):
        """Все настройки по именам `__slots__` — словарь, из которого собирается такой же объект."""
        return {name: getattr(self, name) for name in self.__slots__}

    def with_changes(self, **changes):
        """Новый объект «текущие значения + изменения» через тот же конструктор: валидаторы и инварианты — те же, что
        при старте; неизвестное имя — `TypeError`, невалидное значение — `ValueError` (объект не создаётся)."""
        unknown = set(changes) - set(self.__slots__)
        if unknown:
            raise TypeError(f'неизвестные настройки ядра: {sorted(unknown)}')
        return type(self)(**{**self.values(), **changes})

    def __repr__(self):
        return (f'KernelSettings(lock_quantum={self.lock_quantum}, long_hold_threshold={self.long_hold_threshold}, '
                f'notification_ring={self.notification_ring}, bootlog_whole_run={self.bootlog_whole_run}, '
                f'event_cascade_limit={self.event_cascade_limit}, atomic_act_threshold={self.atomic_act_threshold}, '
                f'atomic_act_lies_count={self.atomic_act_lies_count}, atomic_act_lies_window={self.atomic_act_lies_window}, '
                f'act_max_objects={self.act_max_objects}, act_max_bytes={self.act_max_bytes}, debug={self.debug!r})')

    @property
    def guards_measure(self):
        """Меряют ли сторожа время (удержание замка, честность атомарных актов): в `off` — нет."""
        return self.debug != DEBUG_OFF
