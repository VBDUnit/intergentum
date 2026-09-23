<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Отчёт захода: фаза 1, заход 03 — `Kernel`, `KernelLock`, декораторы, гейты З-10, `ActionContext`, `KernelNotifications`

Исполнитель: Claude (Claude Code). Основание: `docs_ru/dev/TZ/TZ_phase1/TZ_phase1_03_kernel_lock_and_context.md`.
Формат — `general-coding` §11. Область — `kernel`. Порядок: маркер → канон (концепт 040 «Атомарность»,
«Виды функций», «Оповещения»; арх 040 §1, §1.1, §2, §2.1; арх 070 §2, §6, §8; арх 080 §2–§3; навык
`kernel` §3–§5, §11–§13; навык `kernel-lock` целиком) → contract-тесты §3 отдельным коммитом ДО кода →
код → unit → прогоны.

## Сделано
- `kernel/settings.py` — `KernelSettings` (неизменяемый): `lock_quantum` 100 мс, `long_hold_threshold` 150 мс,
  `notification_ring` 256, `bootlog_whole_run`; значения даёт `main`, файлов ядро не читает.
- `kernel/action_context.py` — `ActionFrame` (frozen, семь видов кадров), стек кортежем в `contextvars`,
  `frame_scope(frame)` — пуш/поп с `try/finally`, `action_context_snapshot()`, `current_frame()`,
  `current_module()`. В задачи копируется штатно, в потоки — обёртками `sync/`.
- `kernel/atomic.py` — `@atomic_operation(имя)` / `@long_atomic_operation(имя, deadline)`: проверка постфикса
  при декорировании (`AtomicPostfixError`), захват `KernelLock` по Правилу 3 со стандартным `sanity`
  «ядро живо», флаг `in_atomic_operation`, имя операции (стек через `contextvars` — восстанавливается при
  вложении), кадр `atomic_operation` в `ActionContext`, имя в `sync.context.current_operation` (держатель
  замка в диагностике слоя), дедлайн и `check_deadline()` (`OperationDeadlineError` + WARNING
  `kernel.lock.deadline_exceeded`); `_long_atomic` из-под замка/обработчика — гейт на входе. Гейт
  `assert_allowed_here(kind)` для восьми категорий (`GATED_KINDS`; `atomic_act` — единственная разрешённая):
  `KernelGateError` с именами операции и обработчика. `sync_handler_scope(имя)` — флаг `in_sync_handler`
  (для менеджера событий, заход 1.4).
- `kernel/subsystem.py` — `KernelSubsystem`: `_kernel`, `name`, `_notify`, `debug_snapshot`, `_start`,
  `_shutdown`; гейт при создании класса: метод `*_atomic`/`*_long_atomic` без своего декоратора — класс не
  создаётся (импорт падает) — второй рубеж после линтера, распространённый на методы (линтер постфиксов
  проверяет только функции уровня модуля).
- `kernel/lock.py` — `KernelLock(KernelSubsystem)` над `sync.Monitor` уровня 0: `held(имя, sanity, quantum)`,
  `is_held_by_current_context()`, `current_operation()` (кортеж «внутреннее имя при вложении, время удержания»),
  `default_sanity`; ошибка ожидания дополнена операцией-держателя; сторож долгого удержания (внешний захват
  дольше порога → WARNING `kernel.lock.long_hold` с именем и временем; оповещение, не ошибка). Реэкспорт
  декораторов и гейта — одна точка импорта.
- `kernel/notifications.py` — `KernelNotifications`: `kernel_notify_atomic(severity, code, payload, *,
  source=None)` (уровни TRACE..CRITICAL, код `модуль.событие`, источник из `ActionContext` или явный),
  кольцо N (`ring_snapshot()`), `Notification` (время, уровень, код, нагрузка, источник, снимок контекста),
  boot-лог `BootLog` — строка + `flush`, закрытый поток — тихо; ERROR/CRITICAL — дубль в `sys.stderr`
  (концепт 040, защита агонии); `redact()` — заглушка-интерфейс.
- `kernel/kernel.py` — `Kernel(settings, bootlog, subsystems)`: один живой на процесс (`KernelAlreadyAliveError`;
  реестр под `sync.Lock`, запись — сам факт сборки), фаза конструкторов (обращение к другой подсистеме →
  `KernelBuildPhaseError` с именами обеих), фаза `_start` по списку `SUBSYSTEMS` (пока `lock`,
  `notifications`; заглушек нет), `shutdown()` — обратный порядок, при провале сборки — откат стартовавших;
  вехи «создан X», «_start X», «boot complete», «shutdown» в boot-лог; поток закрывается после «boot
  complete», флаг `bootlog_whole_run` держит открытым; `is_alive`, `start_order`, `shutdown_order`,
  `subsystem(name)`, `kernel_get_action_context_atomic()` (снимок без собственного кадра чтения),
  `debug_snapshot`.
- `kernel/acts/builtin/sys_time.py` — добавлены временные поставщики `monotonic()` и `wall_clock_text()`
  (сторож, дедлайны, строки boot-лога); затеняются актами в заходе 1.5.
- Слой 1.1: у `RLock`/`Monitor` появился параметр `floor_check` (как у `Lock`/`ReadWriteLock`) — нужен
  замку ядра (вопрос 1).
- `docs_ru/dev/TZ/CURRENT.toml` — `tz = "TZ_phase1_03_kernel_lock_and_context"`.

## Не сделано
- Мировой лок (навык `kernel-lock` §7–§9) — заход 1.15.
- `ModuleContext` — заход 1.13; протокол-интерфейс здесь не заводился: без потребителей он был бы догадкой.
- Глобальное событие оповещения и попадание оповещений в кадры снимков — заходы 1.4 и 1.15.
- Каскадный счётчик 16 — менеджер событий (1.4); флаг `in_sync_handler` выставляет он же через
  `sync_handler_scope`.
- Redaction — заглушка (модуль безопасности, фаза 3).

## Вопросы архитектору
1. (а) Замок ядра берут все атомарные операции, в том числе из корутин; правило этажей слоя `sync/`
   говорит: блокирующее ожидание поточного примитива в потоке лупа — ошибка. (б) Атомарная операция из
   корутины при занятом замке (его держит поток акта) должна ждать микросекунды по Правилу 3; с проверкой
   этажей она вместо этого падала бы с `FloorViolationError`. (в) Либо выключить проверку этажей у замка
   ядра (как у замков коллекций по вердикту ревизии 1.1), либо запретить атомарные операции из корутин
   (невозможно: весь async-код ядра и модулей их зовёт). (г) Выключил (`floor_check=False` у `Monitor`
   замка ядра). Вердикт архитектора: сценарий легитимный, узаконить в каноне; навыки `kernel-lock` §2 и
   `sync-primitives` §2 дополнены.
2. (а) Снимок контекста действия, который читает модуль. (б) Сама функция чтения — атомарная операция и
   кладёт свой кадр на стек; включать ли его в снимок. (в) Включать — модуль всегда видит на вершине
   «kernel.get_action_context», бесполезный кадр; не включать — снимок про того, кто действует. (г) Вердикт:
   параметр `include_self`, по умолчанию выключен. Сделано.
3. (а) Правило «один `Kernel` на процесс». (б)/(в) По вердикту архитектора — статическое поле класса
   `Kernel._alive_kernel` под Interlocked-сторожем `Kernel._alive_flag` (CompareExchange 0→1; аналог `static
   readonly` в C#), не объект уровня модуля; снаружи не видно.
   (г) Сделано; исключение в каноне не требуется.
4. (а) Сторож долгого удержания замка измеряет время под замком на каждом внешнем захвате. (б) Навык
   `kernel` §13 требует «дёшев на горячем пути: проверка флага, не замер времени; замер — только у
   атомарных актов и только в отладочном режиме», а навык `kernel-lock` §6 требует этот сторож «для прода,
   где verbose выключен». (в) Замерять всегда (два чтения монотонных часов на операцию, ~100 нс) или
   только в отладочном режиме (тогда в проде сторожа нет — против §6). (г) Замеряю всегда: цена — шум
   на фоне операции (измерено: 133 нс на пару чтений). Вердикт: замерять всегда; навык `kernel` §13 поправлен.

## Что нашёл в канонах
- Навык `kernel` §13 и навык `kernel-lock` §6 расходятся по сторожу долгого удержания (вопрос 4).
- Правило этажей 006 §3 против «атомарные операции зовутся из корутин» — вопрос 1; та же тема, что вердикт
  ревизии 1.1 по коллекциям.
- ТЗ §2 просит «проверку постфикса при импорте» — для функций уровня модуля её делает линтер; для методов
  подсистем сделан гейт в `KernelSubsystem.__init_subclass__`; линтер постфиксов методы не проверяет
  (`tools/lint/rules_postfix.py`: только `module_functions`) — стоит расширить правило на методы классов
  `Kernel*` отдельным заходом линтера.
- Арх 040 §1.1: «после `_start` `KernelSnapshotManager` пишет boot complete» — менеджера снимков нет до
  1.15; «boot complete» пишет `Kernel` после последнего `_start` списка. При появлении менеджера снимков
  формулировка сойдётся сама.

## Новые имена
`KernelSettings` (`lock_quantum`, `long_hold_threshold`, `notification_ring`, `bootlog_whole_run`);
`ActionFrame`, `FRAME_KINDS`, `frame_scope`, `action_context_snapshot`, `current_frame`, `current_module`;
`atomic_operation`, `long_atomic_operation`, `check_deadline`, `assert_allowed_here`, `GATED_KINDS`,
`sync_handler_scope`, `in_atomic_operation`, `in_sync_handler`, `current_operation_name`,
`current_handler_name`, `AtomicPostfixError`, `KernelGateError`, `OperationDeadlineError`, `ATOMIC_MARKER`,
`LONG_ATOMIC_MARKER`; `KernelSubsystem`; `KernelLock` (`held`, `default_sanity`,
`is_held_by_current_context`, `current_operation`, `report_deadline_exceeded`); `KernelNotifications`
(`kernel_notify_atomic`, `ring_snapshot`), `Notification`, `BootLog`, `SEVERITIES`, `redact`; `Kernel`
(`SUBSYSTEMS`, `lock`, `notifications`, `subsystem`, `subsystem_names`, `bootlog`, `bootlog_writer`,
`is_alive`, `start_order`, `shutdown_order`, `shutdown`, `kernel_get_action_context_atomic`),
`KernelAlreadyAliveError`, `KernelBuildPhaseError`, `KernelNotAliveError`; коды оповещений
`kernel.boot`, `kernel.lock.long_hold`, `kernel.lock.deadline_exceeded`; `sys_time.monotonic`,
`sys_time.wall_clock_text`; параметр `floor_check` у `RLock`/`Monitor`.

## Тесты
- Contract (`tests/contract/kernel/kernel_lock_and_context/`, 30): второе ядро → ошибка, после `shutdown` —
  можно; обращение к подсистеме из `__init__` → ошибка фазы с именами, из `_start` — можно; порядок
  `_start` = список, `_shutdown` — обратный; база подсистем; инварианты встраивания (AST по `kernel/`);
  постфиксы (декоратор без `_atomic`, `long` без `_long_atomic` и наоборот, метод без декоратора → класс не
  создаётся); повторный вход без ожидания с восстановлением имени; чужой поток — Правило 3 с именем
  операции-держателя; исключение в теле → флаг/имя/замок обратно; дедлайн `_long_atomic`;
  `check_deadline` вне операции; сторож долгого удержания (WARNING с именем; короткое — тишина); гейт —
  семь категорий под атомарной и под обработчиком (текст с операцией и обработчиком), `atomic_act` и вне
  флагов проходят, неизвестная категория — ошибка; контекст: парность при исключении, вложение, кадр
  атомарной операции и снимок, поток слоя видит стек, голый — нет, задача видит копию; оповещения: кольцо
  и boot-лог построчно с `flush`, вехи и закрытие после «boot complete», флаг «весь запуск», кольцо
  ограничено, уровень и код проверяются, источник из контекста.
- Unit (`tests/unit/kernel/test_kernel_units.py`, 5): настройки, кадры, `BootLog` без потока, снимок ядра,
  атомарная операция из корутины.
- Падало до правки (диагноз → правка в коде): (1) `current_operation()` при вложении отдавал внешнее имя —
  теперь внутреннее с восстановлением; (2) ошибка ожидания замка не называла операцию-держателя —
  дополняется в `KernelLock.held`; (3) гейт под обработчиком не называл операцию из `held()` — имя берётся
  из `contextvars` независимо от флага; (4) `kernel_get_action_context_atomic` возвращал свой кадр — исключён;
  (5) `Monitor` не принимал `floor_check` — добавлен у `RLock`/`Monitor`. Перечитка: окно гонки «два ядра»
  между регистрацией и стартом — проверка по факту записи; провал `_start` не гасил стартовавшие — гасит.
  В тестах правилась только опора (`FlushCountingLog` отдаёт текст после закрытия).
- Прогоны: `python -m tests` — 209, OK (3.11); contract ядра на 3.13 — OK; стресс слоя — OK; линтеры — 105
  файлов, 0 нарушений; заголовки — чисто.

## Чеклист
`general-coding` §10: 1 ✓; 2 ✓; 3 ✓; 4 ✓ (`time`/`sys.stderr` — поставщики `kernel/acts/builtin/` и защита
агонии по концепту 040); 5 ✓; 6 ✓ (кольцо оповещений — `deque` под замком ядра: пишется только атомарной
операцией); 7 ✓ (callable в `*_atomic` не исполняются); 8 ✓; 9 ✓; 10 ✓; 11 ✓.
`kernel` §16: 1 ✓; 2 ✓; 3 ✓; 4 ✓; 5 — сущностей нет; 6 — перехват — 1.16; 7 ✓; 8 ✓ (каждый гейт — с
contract-тестом); 9 ✓; 10 ✓.
`kernel-lock` §13: 1 ✓; 2 ✓; 3 ✓; 4 ✓ (гейт — функция; на входы конкретных функций встанет по мере их
появления); 5 ✓; 6 ✓; 7 — 1.15; 8 ✓; 9 — стенд из процессов — 1.15.
ТЗ §5: маркер ✓; тесты до кода ✓; отчёт ✓.

## Что изменено в каноне по итогу
Правки внёс и запечатал архитектор (коммит «Коррекция канона», печать проверена: 149 файлов совпадают).
- Арх 006 §3 «Железное правило этажей»: из корутин допускаются короткие потокобезопасные операции —
  атомарные функции ядра, операции над ReadWrite- и Concurrent-структурами, Interlocked-операции, поточная
  тропа подтверждений мирового лока; условие — операция не принимает произвольных callable-аргументов
  (иначе из корутины не зовётся, спорное — к архитектору). Раздел «Единственное узаконенное исключение»
  заменён подразделом «Про поточный мировой лок».
- Арх 040 §1.1: единственный экземпляр `Kernel` скрыт в статическом поле своего класса, класс защищён
  Interlocked-сторожем от второго экземпляра; снаружи экземпляр не виден, модули — только через контекст.
- Арх 040 §2: `current_operation()` → имя + время удержания; время каждого удержания измеряется всегда,
  порог `long_hold_threshold` по умолчанию 150 мс, превышение → WARNING; единичные превышения — возможные
  лаги машины.
- Арх 040 §2.1: `kernel_get_action_context_atomic(include_self=False)` — собственный кадр читателя по
  умолчанию исключён.

Код приведён к формулировкам канона после печати: сторож «второго ядра» — `Atomic.compare_exchange`
вместо замка (`kernel/kernel.py`); `current_operation()` отдаёт кортеж `(имя, секунды)` (`kernel/lock.py`);
порог по умолчанию 150 мс (`kernel/settings.py`); contract-тесты обновлены под кортеж. Прогон:
`python -m tests` — 209, OK; линтеры — 0 нарушений; заголовки — чисто.
