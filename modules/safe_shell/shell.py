# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Прогон строки: правила доступа к файлам, хост библиотеки, исход (арх §0.6, §7; решение архитектора 20.10 по
доступу к файлам).

**Правила доступа** — как у TyphonHeavy (одна механика вместо двух): лентовые точки ставит модуль сам — `/mnt/feed`
только чтение, `/mnt/temp` и `/mnt/results` чтение и запись; реальные пути агент объявляет аргументом `paths` строками
«путь режим» (`r` / `w` / `rw` → режимы библиотеки `ro` / `wo` / `rw`), роль ограничивает этот аргумент обычным
утверждением. Всё, о чём перечень молчит, для команд не существует. Относительный путь достраивается от рабочей папки
(глобальная `working_dir` модуля файлов). Стартовое место прогона — рабочая папка, если перечень её открывает, иначе
`/mnt/temp`.

**Хост — на вызов.** Библиотека принимает правила хосту при создании, а у каждого вызова они свои (аргумент `paths`):
поэтому на вызов поднимается свой хост с одним процессом и закрывается после (вопрос «правила на прогон» — в отчёте
захода). Сбои снятия и завершения, накопленные хостом, уходят оператору оповещениями."""
from kernel.notifications import SEVERITY_WARNING
from modules.safe_shell import catalog, state
from modules.safe_shell.lib.safeshell.guarded import GuardSetupError, build_rules, normalize
from modules.safe_shell.lib.safeshell.host import Host

FEED, TEMP, RESULTS = '/mnt/feed', '/mnt/temp', '/mnt/results'
VIRTUAL_RULES = ((FEED, 'ro'), (TEMP, 'rw'), (RESULTS, 'rw'))
#: Режимы аргумента `paths` (как у TyphonHeavy) → режимы библиотеки.
MODES = {'r': 'ro', 'w': 'wo', 'rw': 'rw'}
CLOSED = ('deny', 'hide_and_deny')
DOT_SEGMENTS = frozenset(('.', '..'))
WORKING_DIR_VARIABLE = 'working_dir'
#: Потолок ожидания снятия процесса, секунды: дверь хоста после сигнала ждёт конец двух насосов и уборку — до трёх
#: сроков `host.KILL_REAP_WAIT` по 5 с; меньший потолок оборвал бы уборку на середине и оставил талоны сиротами.
KILL_WAIT = 20.0


class PathsError(ValueError):
    """Аргумент `paths` не разобран или перечень не собрался; `line` — строка агента, `reason` — причина."""

    def __init__(self, line=None, reason=None):
        super().__init__(line or reason)
        self.line = line
        self.reason = reason


def working_dir():
    found, value = state.CTX.kernel_global_try_get_atomic(WORKING_DIR_VARIABLE)
    return value if found and isinstance(value, str) and value.startswith('/') else None


def rules_for(paths_text):
    """Перечень правил и стартовое место прогона по аргументу `paths` → `(правила, место)`; иначе `PathsError`."""
    base_dir = working_dir()
    declared = []
    for raw in (paths_text or '').splitlines():
        line = raw.strip()
        if not line:
            continue
        path, _, mode = line.rpartition(' ')
        path = path.strip()
        if not path or mode not in MODES or DOT_SEGMENTS & set(path.split('/')):
            # `.` и `..` — отказ, а не нормализация: роль проверяет строку как написана, и `/tmp/.. rw`, прошедший
            # ограничение «начинается с /tmp», после нормализации открыл бы всю файловую систему (правила TyphonHeavy).
            raise PathsError(line=line)
        if not path.startswith('/'):
            if base_dir is None:
                raise PathsError(line=line)
            path = base_dir.rstrip('/') + '/' + path
        normalized = normalize(path, '/')
        if normalized is None:
            raise PathsError(line=line)     # не сводится к пути: «/» на его месте открыл бы всю файловую систему
        declared.append((normalized, MODES[mode]))
    rules = list(VIRTUAL_RULES) + declared
    try:
        built = build_rules(rules)
    except GuardSetupError as error:
        raise PathsError(reason=str(error)) from None
    place = normalize(base_dir, '/') if base_dir else None
    if place is None or built.набор.resolve(place) in CLOSED:
        place = TEMP
    return rules, place


def _report_faults(host):
    for fault in host.drain_teardown_faults():
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'safe_shell.teardown_failed',
                                       {'command': fault.get('command'), 'error': fault.get('error')})
    for fault in host.drain_faults():
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'safe_shell.teardown_failed',
                                       {'kind': fault.get('kind'), 'error': fault.get('error')})


async def run_line(line, allowed, rules, place):
    """Исполнить строку на своём хосте → `RunOutcome` библиотеки; смерть процесса — `WorkerDied` вызывающему."""
    host = Host(list(state.COMMAND_PATHS), access=state.ACCESS, door=state.DOOR, pool_size=1,
                services=catalog.SERVICES, rules=rules, base=place)
    host.kill_wait = KILL_WAIT
    try:
        return await host.run(line, allowed, location=place)
    finally:
        await host.close()
        _report_faults(host)
