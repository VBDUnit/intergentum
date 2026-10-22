# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дерево процессов ОС: свои (порождённые агентной системой и её потомками) и чужие (арх II.2).

Признак объективный — спрашивается у ОС в момент обращения; собственного учёта «кто чей» модуль не ведёт.

Два способа узнать «свой ли»:
- **подъём по родителям** (`belongs`) — от процесса вверх, атомарными актами `sys.process.parent` (акт модуля) и
  `sys.process.start_token` (акт ядра), до процесса системы или до корня; несколько системных вызовов на уровень, поэтому
  годится и для синхронного утверждения;
- **перечень машины** (`snapshot` → `descendants`) — один асинхронный обход всех процессов, из него — потомки корня;
  для перечня своих и для снятия веток.

Связь «родитель → ребёнок» верна, только если родитель стартовал не позже ребёнка: ОС может отдать номер умершего
родителя, который уже достался другому процессу (так бывает на Windows), и без проверки жетонов чужой процесс
оказался бы «нашим» предком."""
from kernel.acts import names as act_names
from modules.process_manager import state
from modules.process_manager.acts import process as acts
from sync.world import ProcessIdentity

#: Предел подъёма по родителям: глубже деревья процессов не бывают, а цикл в ответах ОС не должен стать вечным.
MAX_DEPTH = 4096
LIST_FIELDS = ('parent',)
COMMAND_LINE_FIELD = 'command_line'


def act(name):
    return state.CTX.kernel_get_act_atomic(name)


def own_pid():
    return act(act_names.PID_ACT_NAME).run().value


def start_token(pid):
    return act(act_names.PROCESS_START_TOKEN_ACT_NAME).run(pid).value


def is_current(identity):
    """Жив ли процесс с этой личностью: номер занят живым процессом (зомби — мёртв) и жетон тот же."""
    return (act(act_names.PROCESS_ALIVE_ACT_NAME).run(identity.pid).value
            and start_token(identity.pid) == identity.start_token)


def _linked(parent_start, child_start):
    return parent_start is not None and child_start is not None and parent_start <= child_start


def belongs(identity):
    """Процесс с этой личностью — потомок процесса агентной системы (сама система — нет). Только атомарные акты:
    вызывается и из синхронного утверждения."""
    root = own_pid()
    if identity.pid == root or start_token(identity.pid) != identity.start_token:
        return False
    root_start = start_token(root)
    child, child_start = identity.pid, identity.start_token
    for _ in range(MAX_DEPTH):
        parent = act(acts.PARENT_ACT).run(child).value
        if parent is None:
            return False
        if parent == root:
            return _linked(root_start, child_start)
        parent_start = start_token(parent)
        if not _linked(parent_start, child_start):
            return False
        child, child_start = parent, parent_start
    return False


async def snapshot(command_line=False):
    """Процессы машины словарём `pid → ProcessInfo(pid, name, start, parent, path, command_line)`; командные строки —
    только по просьбе (`command_line=True`)."""
    fields = LIST_FIELDS + (COMMAND_LINE_FIELD,) if command_line else LIST_FIELDS
    listing = await act(act_names.async_twin(act_names.PROCESS_LIST_ACT_NAME)).run_async(fields)
    return {info.pid: info for info in listing.value}


def children_of(infos):
    """`pid родителя → [pid детей]` по проверенным связям (родитель стартовал не позже ребёнка), дети по номеру."""
    children = {}
    for info in sorted(infos.values(), key=lambda item: item.pid):
        parent = infos.get(info.parent) if info.parent else None
        if parent is not None and parent.pid != info.pid and _linked(parent.start, info.start):
            children.setdefault(parent.pid, []).append(info.pid)
    return children


def descendants(infos, root):
    """Потомки `root` в прямом порядке обхода: кортеж `(pid, глубина от 1)`; сам `root` не входит."""
    children = children_of(infos)
    out = []
    seen = {root}
    stack = [(pid, 1) for pid in reversed(children.get(root, ()))]
    while stack:
        pid, depth = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        out.append((pid, depth))
        stack.extend((child, depth + 1) for child in reversed(children.get(pid, ())))
    return tuple(out)


def leaves_first(infos, root):
    """Поддерево `root` (с ним самим) в порядке снятия: от листьев к корню — потомки раньше родителей."""
    ordered = descendants(infos, root)
    return tuple(pid for pid, _depth in sorted(ordered, key=lambda item: -item[1])) + (root,)


def identity_of(info):
    """Личность процесса из записи перечня; без жетона старта — `None` (такой процесс надёжно не назвать)."""
    return ProcessIdentity(info.pid, info.start) if info.start is not None else None
