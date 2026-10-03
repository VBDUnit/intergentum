# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Задачи воркера и ответы (ТЗ 1.11в §2.3) — то, что едет между родителем и воркером.

Задача вызова несёт путь к функции (имя модуля и полное имя внутри модуля) и аргументы; функция в процесс воркера
не передаётся никогда: воркер импортирует модуль по имени. Поэтому функция, путь которой не ведёт к ней же, задачей
быть не может: лямбда, вложенная функция, функция из `__main__`, обёртка без сохранения имени, метод экземпляра —
отказ при создании задачи; путь проверяется в текущем процессе и обязан дать ту же самую функцию.

Каждый класс — вид структурного слоя (`kernel_register_structure_kind_non_atomic`): вид сам перечисляет, что едет;
аргументы укладываются тем же обходом значений, что и всё остальное (обход вложим), поэтому чанки, повторы и кольца
в аргументах работают без новой механики. Хост-постметод и ожидающий вызывающий в задачу не кладутся — они живут у
воркера родителя. Модуль ядра не импортирует: им пользуется сторона воркера без ядра.
"""
import sys
import types

from kernel.lib.callables import free_variables, is_lambda, is_nested
from kernel.serialization.record import Record
from kernel.serialization.structural import (StructureError, StructureKind,
                                             kernel_register_structure_kind_non_atomic)
from kernel.workers.errors import RemoteCallableError

#: Метки видов пула воркеров — зона `0x0300` (предложение для канона, ТЗ 1.11в §6 п.5).
LABEL_CALL_TASK = 0x0300
LABEL_EXIT_TASK = 0x0301
LABEL_TASK_RESULT = 0x0302
LABEL_TASK_FAILURE = 0x0303
VERSION = 1


# --- проверка функции ---------------------------------------------------------------------------------------------

def _resolve_here(module_name, qualname):
    """Разрешить путь в текущем процессе без импорта по строке: модуль уже загружен, раз функция существует."""
    module = sys.modules.get(module_name)
    if module is None:
        return None
    target = module
    for part in qualname.split('.'):
        target = getattr(target, part, None)
        if target is None:
            return None
    return target


def _same_callable(resolved, fn):
    if isinstance(fn, types.MethodType):
        return (isinstance(resolved, types.MethodType) and resolved.__func__ is fn.__func__
                and resolved.__self__ is fn.__self__)
    return resolved is fn


def callable_path(fn):
    """Путь `(модуль, полное имя)` функции, пригодной быть задачей; иначе `RemoteCallableError` с причиной."""
    if isinstance(fn, types.MethodType):
        if not isinstance(fn.__self__, type):
            raise RemoteCallableError(f'метод экземпляра {fn.__qualname__!r} задачей быть не может: экземпляр в процесс '
                                      f'воркера не едет — передай функцию, а объект аргументом')
        function = fn.__func__
    elif isinstance(fn, types.FunctionType):
        function = fn
    else:
        raise RemoteCallableError(f'задача — функция уровня модуля, статический метод или метод класса, получено '
                                  f'{type(fn).__name__}')
    module, qualname = function.__module__, function.__qualname__
    captured = free_variables(function)
    if captured:
        raise RemoteCallableError(f'функция {qualname!r} с замыканием ({", ".join(captured)}): '
                                  f'замыкание в процесс воркера не едет')
    if is_lambda(function) or is_nested(function):
        raise RemoteCallableError(f'функция {qualname!r} — лямбда или вложенная: путь к ней не ведёт, в процессе '
                                  f'воркера её не найти')
    if not module or module == '__main__':
        raise RemoteCallableError(f'функция {qualname!r} из модуля {module!r}: у воркера свой главный модуль, '
                                  f'функции там нет')
    if not _same_callable(_resolve_here(module, qualname), fn):
        raise RemoteCallableError(f'путь {module}.{qualname} ведёт не к этой функции (обёртка без сохранения имени '
                                  f'или подмена): воркер исполнил бы другую')
    return module, qualname


# --- задачи и ответы ----------------------------------------------------------------------------------------------

class WorkerTask:
    """Абстрактная задача воркера: `await do_work(invoke) → результат` на стороне исполнения."""

    #: Задача завершения: после ответа на неё исполнитель выходит.
    ends_executor = False

    async def do_work(self, invoke):
        raise NotImplementedError


class CallTask(WorkerTask):
    """Вызов функции по пути с аргументами (`args` — кортеж, `kwargs` — словарь)."""

    __slots__ = ('module', 'qualname', 'args', 'kwargs')

    def __init__(self, module, qualname, args=(), kwargs=None):
        if not isinstance(module, str) or not module or not isinstance(qualname, str) or not qualname:
            raise TypeError('путь задачи — непустые строки модуля и полного имени')
        if type(args) is not tuple:
            raise TypeError(f'аргументы задачи — кортеж, получено {type(args).__name__}')
        kwargs = {} if kwargs is None else kwargs
        if type(kwargs) is not dict or not all(isinstance(key, str) for key in kwargs):
            raise TypeError('именованные аргументы задачи — словарь со строковыми ключами')
        self.module = module
        self.qualname = qualname
        self.args = args
        self.kwargs = kwargs

    @classmethod
    def from_callable(cls, fn, args=(), kwargs=None):
        module, qualname = callable_path(fn)
        return cls(module, qualname, args, kwargs)

    async def do_work(self, invoke):
        """`invoke(модуль, полное имя, args, kwargs)` даёт сторона исполнения: она знает, как разрешить путь и как
        звать тело (прямо, `await` или в пуле потоков)."""
        return await invoke(self.module, self.qualname, self.args, self.kwargs)

    def __repr__(self):
        return f'CallTask({self.module}.{self.qualname})'


class ExitTask(WorkerTask):
    """Задача штатного завершения: исполнитель отвечает `0` и выходит."""

    ends_executor = True

    async def do_work(self, invoke):
        return 0

    def __repr__(self):
        return 'ExitTask()'


class TaskResult:
    __slots__ = ('value',)

    def __init__(self, value):
        self.value = value

    def __repr__(self):
        return f'TaskResult({self.value!r:.80})'


class TaskFailure:
    """Исключение задачи на стороне воркера: имя типа, текст, трасса текстом."""

    __slots__ = ('type_name', 'text', 'traceback_text')

    def __init__(self, type_name, text, traceback_text):
        for label, value in (('тип', type_name), ('текст', text), ('трасса', traceback_text)):
            if not isinstance(value, str):
                raise TypeError(f'{label} ошибки задачи — строка, получено {type(value).__name__}')
        self.type_name = type_name
        self.text = text
        self.traceback_text = traceback_text

    def __repr__(self):
        return f'TaskFailure({self.type_name}: {self.text:.80})'


# --- виды структурного слоя ---------------------------------------------------------------------------------------

def _fields(record, count, what):
    if not isinstance(record, Record) or len(record.fields) != count:
        raise StructureError(f'запись {what}: ожидается {count} полей, получено {getattr(record, "fields", record)!r:.80}')
    if record.fields[0] != VERSION:
        raise StructureError(f'запись {what}: версия раскладки {record.fields[0]!r}, ожидается {VERSION}')
    return record.fields


def _call_record(task, args, kwargs):
    return Record(LABEL_CALL_TASK, (VERSION, task.module, task.qualname, args, kwargs))


def _pack_call(task, context):
    return _call_record(task, context.pack_value_non_atomic(task.args), context.pack_value_non_atomic(task.kwargs))


async def _pack_call_async(task, context):
    return _call_record(task, await context.pack_value_async(task.args), await context.pack_value_async(task.kwargs))


def _unpack_call(record, context):
    _version, module, qualname, args, kwargs = _fields(record, 5, 'задачи вызова')
    return CallTask(module, qualname, context.unpack_value_non_atomic(args), context.unpack_value_non_atomic(kwargs))


async def _unpack_call_async(record, context):
    _version, module, qualname, args, kwargs = _fields(record, 5, 'задачи вызова')
    return CallTask(module, qualname, await context.unpack_value_async(args), await context.unpack_value_async(kwargs))


def _pack_exit(task, context):
    return Record(LABEL_EXIT_TASK, (VERSION,))


def _unpack_exit(record, context):
    _fields(record, 1, 'задачи завершения')
    return ExitTask()


def _pack_result(result, context):
    return Record(LABEL_TASK_RESULT, (VERSION, context.pack_value_non_atomic(result.value)))


async def _pack_result_async(result, context):
    return Record(LABEL_TASK_RESULT, (VERSION, await context.pack_value_async(result.value)))


def _unpack_result(record, context):
    _version, value = _fields(record, 2, 'результата задачи')
    return TaskResult(context.unpack_value_non_atomic(value))


async def _unpack_result_async(record, context):
    _version, value = _fields(record, 2, 'результата задачи')
    return TaskResult(await context.unpack_value_async(value))


def _pack_failure(failure, context):
    return Record(LABEL_TASK_FAILURE, (VERSION, failure.type_name, failure.text, failure.traceback_text))


def _unpack_failure(record, context):
    _version, type_name, text, traceback_text = _fields(record, 4, 'ошибки задачи')
    return TaskFailure(type_name, text, traceback_text)


KINDS = (
    StructureKind(LABEL_CALL_TASK, VERSION, _pack_call, _unpack_call, _pack_call_async, _unpack_call_async,
                  entity_types=(CallTask,), children=lambda task: (task.args, task.kwargs)),
    StructureKind(LABEL_EXIT_TASK, VERSION, _pack_exit, _unpack_exit, entity_types=(ExitTask,)),
    StructureKind(LABEL_TASK_RESULT, VERSION, _pack_result, _unpack_result, _pack_result_async, _unpack_result_async,
                  entity_types=(TaskResult,), children=lambda result: (result.value,)),
    StructureKind(LABEL_TASK_FAILURE, VERSION, _pack_failure, _unpack_failure, entity_types=(TaskFailure,)),
)

for _kind in KINDS:
    kernel_register_structure_kind_non_atomic(_kind)
del _kind
