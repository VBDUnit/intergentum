# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Диагностика слоя: реестр потоков, сторож иерархии захвата, граф ожидания (арх 006 §6, §6а; навык §6–§7).

Всё здесь — диагностика, не логика: снимки отдаются неблокирующе и без гарантий согласованности.
Исключения — сторож иерархии и детектор циклов: они бросают диагностируемые ошибки и потому обязаны
быть точными в пределах того, что видят.

Многопоточность: реестр потоков и граф ожидания — под собственными `threading.Lock` (внутри слоя
голые примитивы stdlib легальны как реализация); стек удерживаемых замков — `threading.local`, у
каждого потока свой, замок ему не нужен. Порядок захвата внутренних замков: граф → ничего; реестр →
ничего; их не берут вложенно.
"""
import sys
import threading
import time

from sync import context, settings
from sync.errors import DeadlockCycleError, LockHierarchyError

_thread_registry_lock = threading.Lock()
#: ident потока → описание (имя, кто запустил, когда); заполняют обёртки потоков `sync.threads`.
_threads = {}

_hierarchy = threading.local()

_graph_lock = threading.Lock()
#: Ключ ожидающего → примитив, которого он ждёт (только `verbose`). Ключ — ident потока (поточный этаж)
#: или `('task', id(задачи))` (асинхронный этаж): граф один, рёбра обоих этажей в нём различимы.
_waiting = {}
#: Ключ → подпись ожидающего для распечатки цикла (задачи регистрируют её сами; потоки — по ident).
_labels = {}
#: ident потока → (примитив, ошибка цикла), которую он обязан бросить на ближайшем кванте (вторая
#: сторона дедлока). Примитив нужен, чтобы яд не достался ДРУГОМУ потоку с тем же ident (ОС ident'ы
#: переиспользует): яд действует только на ожидание того самого примитива.
_poisoned = {}


# --- подписи потоков ---------------------------------------------------------------------------

def thread_label(ident=None):
    """Подпись потока для ошибок и снимков: `имя#ident [операция ядра]`."""
    if ident is None or ident == threading.get_ident():
        name = threading.current_thread().name
        operation = context.current_operation.get()
        return f'{name}#{threading.get_ident()}' + (f' [{operation}]' if operation else '')
    with _thread_registry_lock:
        entry = _threads.get(ident)
    if entry is None:
        for thread in threading.enumerate():
            if thread.ident == ident:
                return f'{thread.name}#{ident}'
        return f'#{ident}'
    return f'{entry["name"]}#{ident}'


def caller_location(depth=2):
    """`файл:строка` вызывающего кода — для `verbose` («откуда захватили»)."""
    frame = sys._getframe(depth)
    return f'{frame.f_code.co_filename}:{frame.f_lineno}'


# --- реестр потоков ----------------------------------------------------------------------------

def register_thread(ident, name, spawned_by):
    with _thread_registry_lock:
        _threads[ident] = {'ident': ident, 'name': name, 'spawned_by': spawned_by,
                           'started': time.monotonic()}


def unregister_thread(ident):
    with _thread_registry_lock:
        _threads.pop(ident, None)


def threads_snapshot():
    """Кортеж описаний живых потоков, запущенных обёртками слоя."""
    with _thread_registry_lock:
        return tuple(dict(entry) for entry in _threads.values())


# --- сторож иерархии ---------------------------------------------------------------------------

def _held_stack():
    stack = getattr(_hierarchy, 'stack', None)
    if stack is None:
        stack = _hierarchy.stack = []
    return stack


def hierarchy_check(primitive):
    """Захват уровня НИЖЕ удерживаемого текущим потоком — ошибка; повторный вход в тот же объект — нет."""
    stack = _held_stack()
    if not stack:
        return
    top = stack[-1]
    if primitive.level < top.level and not any(held is primitive for held in stack):
        raise LockHierarchyError(
            f'нарушение иерархии захвата: поток {thread_label()} держит «{top.name}» (уровень {top.level}) '
            f'и берёт «{primitive.name}» (уровень {primitive.level}) — внутренний замок раньше внешнего; '
            f'порядок — внешний (меньший уровень) первым')


def hierarchy_push(primitive):
    _held_stack().append(primitive)


def hierarchy_pop(primitive):
    stack = _held_stack()
    for index in range(len(stack) - 1, -1, -1):
        if stack[index] is primitive:
            del stack[index]
            return


def held_by_current_thread_snapshot():
    """Имена замков, удерживаемых текущим потоком (в порядке захвата) — для отладочной панели."""
    return tuple(primitive.name for primitive in _held_stack())


# --- граф ожидания -----------------------------------------------------------------------------

def graph_register_wait(primitive, me=None, label=None):
    """Ребро «ожидающий → примитив»; при новом ребре — проверка цикла. Цикл — ошибка обеим сторонам.

    `me` — ключ ожидающего (по умолчанию ident текущего потока), `label` — его подпись (для задач).
    """
    if me is None:
        me = threading.get_ident()
    with _graph_lock:
        _waiting[me] = primitive
        if label is not None:
            _labels[me] = label
        found = _find_cycle(me, primitive)
        if found is None:
            return
        labels, raw = found
        del _waiting[me]
        _labels.pop(me, None)
        for key, waited in raw:
            if key != me:
                _poisoned[key] = (waited, DeadlockCycleError(_rotate(labels, raw, key)))
    raise DeadlockCycleError(labels)


def graph_unregister_wait(me=None):
    if me is None:
        me = threading.get_ident()
    with _graph_lock:
        _waiting.pop(me, None)
        _labels.pop(me, None)


def graph_take_poison(primitive, me=None):
    """Забрать ошибку цикла, адресованную ожидающему за ожидание ЭТОГО примитива (или `None`)."""
    if me is None:
        me = threading.get_ident()
    with _graph_lock:
        entry = _poisoned.pop(me, None)
        if entry is None:
            return None
        waited, error = entry
        if waited is not primitive:
            return None          # яд от прошлой жизни этого ключа — не наш
        _waiting.pop(me, None)
        _labels.pop(me, None)
    return error


def graph_poison_check(primitive, me=None):
    """Вторая сторона цикла узнаёт о нём на ближайшем кванте."""
    error = graph_take_poison(primitive, me)
    if error is not None:
        raise error


def _label_of_key(key):
    label = _labels.get(key)
    if label is not None:
        return label
    if isinstance(key, tuple):
        return f'task#{key[1]:x}'
    return thread_label(key)


def _find_cycle(start, primitive):
    """Обход «поток ждёт примитив → примитив держат потоки → они ждут…» до возврата в `start`."""
    # Обход в глубину своим стеком, без вложенной функции, рекурсивно зовущей саму себя: такая функция — цикл ссылок
    # (функция → ячейка замыкания → функция) вместе с путём и посещёнными, и каждое ожидание в режиме `verbose`
    # оставляло мусор на циклический сборщик (находка гейта 1.16 на 3.13t). Стек — итераторы держателей по уровням.
    path = [(start, primitive)]
    visited = {start}
    stack = [iter(primitive._holder_threads())]
    while stack:
        holder = next(stack[-1], None)
        if holder is None:
            stack.pop()
            if len(path) > 1:
                path.pop()
            continue
        if holder == start:
            return tuple((_label_of_key(key), prim.name) for key, prim in path), path
        if holder in visited:
            continue
        next_primitive = _waiting.get(holder)
        if next_primitive is None:
            continue
        visited.add(holder)
        path.append((holder, next_primitive))
        stack.append(iter(next_primitive._holder_threads()))
    return None


def _rotate(labels, raw, ident):
    """Тот же цикл, но начиная с данного потока — каждой стороне распечатка «от себя»."""
    for index, (raw_ident, _) in enumerate(raw):
        if raw_ident == ident:
            return labels[index:] + labels[:index]
    return labels


def wait_graph_snapshot():
    """Кортеж пар (поток, примитив) — кто кого ждёт сейчас (только `verbose`)."""
    with _graph_lock:
        return tuple((_label_of_key(key), primitive.name) for key, primitive in _waiting.items())
