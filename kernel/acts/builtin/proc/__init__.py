# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Домен `proc.*` — дочерние процессы (041_builtin «proc»; ТЗ 1.11б §2.6).

Запуск одиночным актом: три потока ребёнка — пайпы, бинарные, без буферизации Python; наружу — четыре талона
(`ProcessHandles`); вывод читается только актами `stdio.*` по талонам потоков. `proc.spawn` — обёрнутый акт:
обёртка с ядром первым шагом проверяет набор блокировок запуска (`Kernel.process_spawn_block_count()`, арх 040
§3.1) и при непустом наборе отказывает без побочных эффектов. `proc.wait` с полученным кодом гасит талон
процесса (зомби убран, ручка больше не нужна; владелец помнит код сам). Тела — функции без замыканий;
единственное место ядра, где `subprocess` легален. Категории: `process`, `local`, у `spawn`/`kill` — `irreversible`.
"""
from kernel.acts.errors import ActRefusedValueError
import functools
import os
import subprocess

from kernel.acts import names as act_names
from kernel.acts.builtin._shared import step_sanity
from kernel.acts.errors import ProcessSpawnBlockedError
from kernel.acts.model import ASYNC, KIND_BARE, KIND_WRAPPED, PUBLIC, SYNC, ActArgument
from kernel.acts.results import ProcessHandles
from sync.threads import run_blocking

CATEGORIES = ('process', 'local')
IRREVERSIBLE = ('process', 'local', 'irreversible')
#: Запас дедлайна блокирующего шага ожидания сверх таймаута вызывающего (вечного ожидания не существует).
STEP_DEADLINE = 60.0
#: Номер сигнала «убить» POSIX (стандарт фиксирует 9). Модуль `signal` в ядре не импортируется — инвариант встраивания
#: (070 §8): ядро сигналами не владеет; послать ребёнку «убить» — то же, что `Popen.kill()`, только группе.
SIGKILL = 9


def _check_argv(argv):
    if isinstance(argv, str) or not isinstance(argv, (list, tuple)) or not argv:
        raise ActRefusedValueError('proc.spawn: argv — непустой список строк')
    for item in argv:
        if not isinstance(item, str) or not item:
            raise ActRefusedValueError(f'proc.spawn: элемент argv — непустая строка, получено {item!r}')
    return list(argv)


def _check_env(env):
    if env is None:
        return None
    if not isinstance(env, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in env.items()):
        raise ActRefusedValueError('proc.spawn: env — словарь строк или None')
    return dict(env)


def spawn(argv, cwd=None, env=None, new_group=False, *, quarantine):
    """Запустить процесс; потоки — пайпы без буферизации; четыре талона карантина. `new_group` — процесс в своей
    группе (сессии): тогда `proc.kill(tree=True)` убьёт его вместе с потомками. Дерево процессов ОС сама не убивает
    ни на одной платформе, а собрать потомков в момент убийства надёжно нельзя (сироты уходят к init, pid
    переиспользуются) — поэтому группа назначается при запуске."""
    argv = _check_argv(argv)
    if cwd is not None and (not isinstance(cwd, str) or not cwd):
        raise ActRefusedValueError('proc.spawn: cwd — непустая строка или None')
    env = _check_env(env)
    if not isinstance(new_group, bool):
        raise ActRefusedValueError(f'proc.spawn: new_group — булево, получено {new_group!r}')
    try:
        process = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   cwd=cwd, env=env, bufsize=0, start_new_session=new_group)
    except OSError as error:
        raise OSError(f'proc.spawn: не удалось запустить {argv[0]!r}: {error}') from None
    # Признак своей группы живёт на объекте процесса: по нему `proc.kill(tree=True)` знает, что убивать есть что.
    process.own_group = new_group and hasattr(os, 'killpg')
    return ProcessHandles(quarantine.issue_talon(process), quarantine.issue_talon(process.stdin),
                          quarantine.issue_talon(process.stdout), quarantine.issue_talon(process.stderr), process.pid)


def alive(talon, *, quarantine):
    """Жив ли процесс — мгновенный опрос ОС."""
    return quarantine.by_talon(talon).poll() is None


def _wait_step(process, timeout):
    try:
        return process.wait(timeout)
    except subprocess.TimeoutExpired:
        return None


async def wait(talon, timeout, *, quarantine):
    """Дождаться завершения не дольше `timeout` секунд: код выхода (талон погашен) или `None`."""
    if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or timeout < 0:
        raise ActRefusedValueError(f'proc.wait: timeout — секунды ≥ 0, получено {timeout!r}')
    process = quarantine.by_talon(talon)
    code = await run_blocking(_wait_step, process, float(timeout), sanity=step_sanity(timeout + STEP_DEADLINE))
    if code is not None:
        quarantine.revoke_talon(talon)
    return code


def kill(talon, tree=False, *, quarantine):
    """Принудительно завершить: `True` — сигнал послан самому процессу, `False` — он уже завершён. `tree=True` —
    вместе с потомками: убивается группа процесса целиком (и тогда, когда сам он уже вышел, а потомки живы); процесс,
    запущенный без своей группы (`proc.spawn(new_group=True)`), деревом не убивается — ошибка, не тихое убийство
    одного процесса."""
    if not isinstance(tree, bool):
        raise ActRefusedValueError(f'proc.kill: tree — булево, получено {tree!r}')
    process = quarantine.by_talon(talon)
    exited = process.poll() is not None
    if tree:
        if not getattr(process, 'own_group', False):
            raise ActRefusedValueError('proc.kill: tree=True — только для процесса, запущенного в своей группе '
                             '(proc.spawn с new_group=True): потомков без группы надёжно не найти')
        try:
            os.killpg(process.pid, SIGKILL)
        except ProcessLookupError:
            pass                               # группы уже нет: все вышли
        return not exited
    if exited:
        return False
    process.kill()
    return True


#: Потолок `<runtime> kill`: демон контейнеров отвечает за доли секунды; полминуты — страховка от зависшего демона.
CONTAINER_KILL_DEADLINE = 30.0


def _container_kill_step(runtime, name):
    completed = subprocess.run([runtime, 'kill', name], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=CONTAINER_KILL_DEADLINE, check=False)
    return completed.returncode


async def container_kill(runtime, name):
    """Остановить контейнер у демона по имени — `<runtime> kill <name>`; вернуть код выхода команды (не ноль —
    контейнера нет или он уже остановлен: решает вызывающий). Клиент `docker run` контейнер не держит: убийство
    клиента и его группы контейнер у демона не останавливает (арх 030 §4.3; ТЗ 1.15ж, пакет 6.12)."""
    for what, value in (('runtime', runtime), ('name', name)):
        if not isinstance(value, str) or not value:
            raise ActRefusedValueError(f'proc.container.kill: {what} — непустая строка, получено {value!r}')
    return await run_blocking(_container_kill_step, runtime, name, sanity=step_sanity(CONTAINER_KILL_DEADLINE))


# --- асинхронные двойники (как у `fs.*`): то же тело в пуле слоя 006 ---

async def spawn_async(argv, cwd=None, env=None, new_group=False, *, quarantine):
    return await run_blocking(functools.partial(spawn, argv, cwd, env, new_group, quarantine=quarantine),
                              sanity=step_sanity(STEP_DEADLINE))


async def alive_async(talon, *, quarantine):
    return await run_blocking(functools.partial(alive, talon, quarantine=quarantine), sanity=step_sanity(STEP_DEADLINE))


async def kill_async(talon, tree=False, *, quarantine):
    return await run_blocking(functools.partial(kill, talon, tree, quarantine=quarantine),
                              sanity=step_sanity(STEP_DEADLINE))


def _spawn_guard(kernel, *args, call_body, raise_external_touched):
    """Обёртка `proc.spawn` (внутренняя среда, замыкание над ядром легально): набор живых блокировок запуска
    непуст → штатный отказ без побочных эффектов; иначе тело с теми же аргументами (ровно один раз)."""
    count = kernel.process_spawn_block_count() if kernel is not None else 0
    if count:
        raise ProcessSpawnBlockedError(f'запуск процессов заблокирован ({count} блокировок) — '
                                       f'kernel_unblock_process_spawn_atomic снимает каждую её держателем')
    return call_body(*args)


def _acts(kernel=None):
    from kernel.acts.builtin.providers import ActSpec
    T = ActArgument('talon', kind='talon')
    guard = functools.partial(_spawn_guard, kernel)
    spawn_arguments = (ActArgument('argv', kind='list'), ActArgument('cwd', kind='path'), ActArgument('env', kind='dict'),
                       ActArgument('new_group', kind='bool'))
    specs = (
        ActSpec(act_names.PROC_SPAWN_ACT_NAME, spawn, IRREVERSIBLE, spawn_arguments, SYNC,
                'запустить процесс → талоны процесса и потоков', KIND_WRAPPED, PUBLIC, guard),
        ActSpec(act_names.PROC_ALIVE_ACT_NAME, alive, CATEGORIES, (T,), SYNC, 'жив ли процесс', KIND_BARE, PUBLIC),
        ActSpec(act_names.PROC_WAIT_ACT_NAME, wait, CATEGORIES, (T, ActArgument('timeout', kind='number')), ASYNC,
                'дождаться завершения: код выхода (талон погашен) или None', KIND_BARE, PUBLIC),
        ActSpec(act_names.PROC_KILL_ACT_NAME, kill, IRREVERSIBLE, (T, ActArgument('tree', kind='bool')), SYNC,
                'принудительно завершить (tree — вместе с потомками)', KIND_BARE, PUBLIC),
        ActSpec(act_names.PROC_CONTAINER_KILL_ACT_NAME, container_kill, IRREVERSIBLE,
                (ActArgument('runtime', kind='str'), ActArgument('name', kind='str')), ASYNC,
                'остановить контейнер у демона по имени → код выхода команды', KIND_BARE, PUBLIC),
    )
    twins = tuple(ActSpec(act_names.async_twin(s.name), globals()[f'{s.body.__name__}_async'], s.categories, s.arguments, ASYNC,
                          f'{s.description} (асинхронно)', s.kind, PUBLIC, s.wrapper)
                  for s in specs if s.sync == SYNC)
    return specs + twins


ACTS = _acts
