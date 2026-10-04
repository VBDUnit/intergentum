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

Задачи объектов (ТЗ 1.11г §2.2): создать объект (вызвать вызываемое по пути — класс или функцию — и положить результат
в таблицу воркера), вызвать метод, прочитать и записать свойство, освободить, сделать шаг итерации, очистить таблицу.
Ссылка `RemoteObjectRef` — вид структурного слоя; на стороне воркера превращается в живой объект, только если стоит
на верхнем уровне аргументов (вложенная — отказ у хоста: разрешить её молча нечем).
"""
import collections
import sys
import types

from kernel.lib.callables import free_variables, is_lambda, is_nested
from kernel.serialization.record import Record
from kernel.serialization.structural import (StructureError, StructureKind,
                                             kernel_register_structure_kind_non_atomic)
from kernel.workers.errors import RemoteCallableError, RemoteObjectError

#: Метки видов пула воркеров — зона `0x0300` (предложение для канона, ТЗ 1.11в §6 п.5).
LABEL_CALL_TASK = 0x0300
LABEL_EXIT_TASK = 0x0301
LABEL_TASK_RESULT = 0x0302
LABEL_TASK_FAILURE = 0x0303
LABEL_CREATE_OBJECT_TASK = 0x0304
LABEL_CALL_METHOD_TASK = 0x0305
LABEL_GET_ATTRIBUTE_TASK = 0x0306
LABEL_SET_ATTRIBUTE_TASK = 0x0307
LABEL_RELEASE_OBJECT_TASK = 0x0308
LABEL_NEXT_TASK = 0x0309
LABEL_CLEAR_OBJECTS_TASK = 0x030A
LABEL_OBJECT_REF = 0x030B
LABEL_CALLABLE_PATH = 0x030C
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
    elif isinstance(fn, type):
        return _class_path(fn)
    else:
        raise RemoteCallableError(f'задача — функция уровня модуля, статический метод, метод класса или класс уровня '
                                  f'модуля, получено {type(fn).__name__}')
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


def _class_path(cls):
    module, qualname = cls.__module__, cls.__qualname__
    if '<locals>' in qualname:
        raise RemoteCallableError(f'класс {qualname!r} объявлен внутри функции: путь к нему не ведёт')
    if not module or module == '__main__':
        raise RemoteCallableError(f'класс {qualname!r} из модуля {module!r}: у воркера свой главный модуль, '
                                  f'класса там нет')
    if _resolve_here(module, qualname) is not cls:
        raise RemoteCallableError(f'путь {module}.{qualname} ведёт не к этому классу (подмена): воркер создал бы другой')
    return module, qualname


class CallablePath:
    """Путь к вызываемому (модуль и полное имя) без импорта у хоста: для кода, который процесс родителя не
    импортирует (код внешней среды). Годится вместо функции в задаче и создании объекта; аргументом верхнего уровня
    превращается в воркере в сам вызываемый объект. Проверить путь у хоста нечем — его проверяет воркер."""

    __slots__ = ('module', 'qualname')

    def __init__(self, module, qualname):
        _check_path(module, qualname)
        self.module = module
        self.qualname = qualname

    @classmethod
    def of(cls, fn):
        """Путь к функции или классу текущего процесса — с проверками задачи (`callable_path`)."""
        return cls(*callable_path(fn))

    def __eq__(self, other):
        return isinstance(other, CallablePath) and (other.module, other.qualname) == (self.module, self.qualname)

    def __hash__(self):
        return hash((self.module, self.qualname))

    def __repr__(self):
        return f'CallablePath({self.module}.{self.qualname})'


def path_of(fn):
    """Путь задачи: `CallablePath` — как есть (без импорта у хоста), иначе — проверенный путь функции или класса."""
    if isinstance(fn, CallablePath):
        return fn.module, fn.qualname
    return callable_path(fn)


# --- ссылки на удалённые объекты ---------------------------------------------------------------------------------

class RemoteObjectRef:
    """Ссылка на объект в таблице воркера: номер, отпечаток воркера (номер `RemoteWorker` в процессе родителя) и
    имя воркера для текста ошибок. Сравнивается по номеру и отпечатку."""

    __slots__ = ('object_id', 'worker_token', 'worker_name')

    def __init__(self, object_id, worker_token, worker_name):
        if isinstance(object_id, bool) or not isinstance(object_id, int) or object_id < 0:
            raise TypeError(f'номер удалённого объекта — целое ≥ 0, получено {object_id!r}')
        if isinstance(worker_token, bool) or not isinstance(worker_token, int):
            raise TypeError(f'отпечаток воркера — целое, получено {worker_token!r}')
        if not isinstance(worker_name, str):
            raise TypeError(f'имя воркера — строка, получено {worker_name!r}')
        self.object_id = object_id
        self.worker_token = worker_token
        self.worker_name = worker_name

    def __eq__(self, other):
        return (isinstance(other, RemoteObjectRef) and other.object_id == self.object_id
                and other.worker_token == self.worker_token)

    def __hash__(self):
        return hash((self.object_id, self.worker_token))

    def __repr__(self):
        return f'RemoteObjectRef(#{self.object_id} @ {self.worker_name})'


#: Итог очистки таблицы объектов воркера: сколько удалено и сколько пережило удаление (на них держатся ссылки).
ObjectsCleared = collections.namedtuple('ObjectsCleared', ('deleted', 'failed'))


def check_references(args, kwargs, worker_token):
    """Проверить ссылки в аргументах задачи у хоста: на верхнем уровне — только своего воркера; глубже — отказ.

    Обход с памятью по `id` (аргументы могут содержать повторы и кольца); в чанки и прочие неконтейнеры не заходит."""
    for value in (*args, *kwargs.values()):
        if isinstance(value, RemoteObjectRef):
            if value.worker_token != worker_token:
                raise RemoteObjectError(f'ссылка {value!r} — объект другого воркера: объекты живут только там, '
                                        f'где созданы')
        else:
            _refuse_nested(value, set())


def _refuse_nested(value, seen):
    if isinstance(value, RemoteObjectRef):
        raise RemoteObjectError(f'ссылка {value!r} вложена в аргумент: ссылки разрешаются только на верхнем уровне '
                                f'аргументов задачи')
    if isinstance(value, (list, tuple, set, frozenset, dict)):
        if id(value) in seen:
            return
        seen.add(id(value))
        items = (*value.keys(), *value.values()) if isinstance(value, dict) else value
        for item in items:
            _refuse_nested(item, seen)


# --- задачи и ответы ----------------------------------------------------------------------------------------------

def _check_path(module, qualname):
    if not isinstance(module, str) or not module or not isinstance(qualname, str) or not qualname:
        raise TypeError('путь задачи — непустые строки модуля и полного имени')


def _check_arguments(args, kwargs):
    if type(args) is not tuple:
        raise TypeError(f'аргументы задачи — кортеж, получено {type(args).__name__}')
    kwargs = {} if kwargs is None else kwargs
    if type(kwargs) is not dict or not all(isinstance(key, str) for key in kwargs):
        raise TypeError('именованные аргументы задачи — словарь со строковыми ключами')
    return args, kwargs


def _check_object_id(object_id):
    if isinstance(object_id, bool) or not isinstance(object_id, int) or object_id < 0:
        raise TypeError(f'номер удалённого объекта — целое ≥ 0, получено {object_id!r}')
    return object_id


def _check_name(name, what):
    if not isinstance(name, str) or not name:
        raise TypeError(f'{what} — непустая строка, получено {name!r}')
    return name


class WorkerTask:
    """Абстрактная задача воркера: `await do_work(side) → результат` на стороне исполнения.

    `side` — сторона исполнения (`kernel.workers.executor.WorkerSide`): она знает, как разрешить путь, как звать
    тело (прямо, `await` или в пуле потоков) и где таблица объектов; задача выбирает, что из этого ей нужно."""

    #: Задача завершения: после ответа на неё исполнитель выходит.
    ends_executor = False

    async def do_work(self, side):
        raise NotImplementedError


class CallTask(WorkerTask):
    """Вызов функции по пути с аргументами (`args` — кортеж, `kwargs` — словарь)."""

    __slots__ = ('module', 'qualname', 'args', 'kwargs')

    def __init__(self, module, qualname, args=(), kwargs=None):
        _check_path(module, qualname)
        self.module = module
        self.qualname = qualname
        self.args, self.kwargs = _check_arguments(args, kwargs)

    @classmethod
    def from_callable(cls, fn, args=(), kwargs=None):
        module, qualname = path_of(fn)
        return cls(module, qualname, args, kwargs)

    async def do_work(self, side):
        return await side.invoke(self.module, self.qualname, self.args, self.kwargs)

    def __repr__(self):
        return f'CallTask({self.module}.{self.qualname})'


class ExitTask(WorkerTask):
    """Задача штатного завершения: исполнитель отвечает `0` и выходит."""

    ends_executor = True

    async def do_work(self, side):
        return 0

    def __repr__(self):
        return 'ExitTask()'


class CreateObjectTask(WorkerTask):
    """Создать удалённый объект: вызвать класс или функцию по пути и положить результат в таблицу; ответ — номер."""

    __slots__ = ('module', 'qualname', 'args', 'kwargs')

    def __init__(self, module, qualname, args=(), kwargs=None):
        _check_path(module, qualname)
        self.module = module
        self.qualname = qualname
        self.args, self.kwargs = _check_arguments(args, kwargs)

    async def do_work(self, side):
        return await side.create(self.module, self.qualname, self.args, self.kwargs)

    def __repr__(self):
        return f'CreateObjectTask({self.module}.{self.qualname})'


class CallMethodTask(WorkerTask):
    """Вызвать метод удалённого объекта."""

    __slots__ = ('object_id', 'name', 'args', 'kwargs')

    def __init__(self, object_id, name, args=(), kwargs=None):
        self.object_id = _check_object_id(object_id)
        self.name = _check_name(name, 'имя метода')
        self.args, self.kwargs = _check_arguments(args, kwargs)

    async def do_work(self, side):
        return await side.call_method(self.object_id, self.name, self.args, self.kwargs)

    def __repr__(self):
        return f'CallMethodTask(#{self.object_id}.{self.name})'


class GetAttributeTask(WorkerTask):
    """Прочитать свойство удалённого объекта."""

    __slots__ = ('object_id', 'name')

    def __init__(self, object_id, name):
        self.object_id = _check_object_id(object_id)
        self.name = _check_name(name, 'имя свойства')

    async def do_work(self, side):
        return await side.get_attribute(self.object_id, self.name)


class SetAttributeTask(WorkerTask):
    """Записать свойство удалённого объекта."""

    __slots__ = ('object_id', 'name', 'value')

    def __init__(self, object_id, name, value):
        self.object_id = _check_object_id(object_id)
        self.name = _check_name(name, 'имя свойства')
        self.value = value

    async def do_work(self, side):
        return await side.set_attribute(self.object_id, self.name, self.value)


class ReleaseObjectTask(WorkerTask):
    """Освободить удалённый объект (убрать из таблицы)."""

    __slots__ = ('object_id',)

    def __init__(self, object_id):
        self.object_id = _check_object_id(object_id)

    async def do_work(self, side):
        return await side.release(self.object_id)


class NextTask(WorkerTask):
    """Шаг итерации удалённого объекта (обычного или асинхронного итератора): ответ `(есть_значение, значение)`.

    Отдельная задача, а не вызов `__next__`: `StopIteration` внутри корутины Питон превращает в `RuntimeError`
    (PEP 479), поэтому «конец» различает сторона исполнения и отвечает флагом."""

    __slots__ = ('object_id',)

    def __init__(self, object_id):
        self.object_id = _check_object_id(object_id)

    async def do_work(self, side):
        return await side.next(self.object_id)


class ClearObjectsTask(WorkerTask):
    """Очистить таблицу объектов: ответ `(удалено, не_удалось)`."""

    async def do_work(self, side):
        return await side.clear()

    def __repr__(self):
        return 'ClearObjectsTask()'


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


def _pack_create(task, context):
    return Record(LABEL_CREATE_OBJECT_TASK, (VERSION, task.module, task.qualname,
                                             context.pack_value_non_atomic(task.args),
                                             context.pack_value_non_atomic(task.kwargs)))


async def _pack_create_async(task, context):
    return Record(LABEL_CREATE_OBJECT_TASK, (VERSION, task.module, task.qualname, await context.pack_value_async(task.args),
                                             await context.pack_value_async(task.kwargs)))


def _unpack_create(record, context):
    _version, module, qualname, args, kwargs = _fields(record, 5, 'создания объекта')
    return CreateObjectTask(module, qualname, context.unpack_value_non_atomic(args),
                            context.unpack_value_non_atomic(kwargs))


async def _unpack_create_async(record, context):
    _version, module, qualname, args, kwargs = _fields(record, 5, 'создания объекта')
    return CreateObjectTask(module, qualname, await context.unpack_value_async(args),
                            await context.unpack_value_async(kwargs))


def _pack_method(task, context):
    return Record(LABEL_CALL_METHOD_TASK, (VERSION, task.object_id, task.name, context.pack_value_non_atomic(task.args),
                                           context.pack_value_non_atomic(task.kwargs)))


async def _pack_method_async(task, context):
    return Record(LABEL_CALL_METHOD_TASK, (VERSION, task.object_id, task.name, await context.pack_value_async(task.args),
                                           await context.pack_value_async(task.kwargs)))


def _unpack_method(record, context):
    _version, object_id, name, args, kwargs = _fields(record, 5, 'вызова метода')
    return CallMethodTask(object_id, name, context.unpack_value_non_atomic(args), context.unpack_value_non_atomic(kwargs))


async def _unpack_method_async(record, context):
    _version, object_id, name, args, kwargs = _fields(record, 5, 'вызова метода')
    return CallMethodTask(object_id, name, await context.unpack_value_async(args),
                          await context.unpack_value_async(kwargs))


def _pack_get(task, context):
    return Record(LABEL_GET_ATTRIBUTE_TASK, (VERSION, task.object_id, task.name))


def _unpack_get(record, context):
    _version, object_id, name = _fields(record, 3, 'чтения свойства')
    return GetAttributeTask(object_id, name)


def _pack_set(task, context):
    return Record(LABEL_SET_ATTRIBUTE_TASK, (VERSION, task.object_id, task.name, context.pack_value_non_atomic(task.value)))


async def _pack_set_async(task, context):
    return Record(LABEL_SET_ATTRIBUTE_TASK, (VERSION, task.object_id, task.name, await context.pack_value_async(task.value)))


def _unpack_set(record, context):
    _version, object_id, name, value = _fields(record, 4, 'записи свойства')
    return SetAttributeTask(object_id, name, context.unpack_value_non_atomic(value))


async def _unpack_set_async(record, context):
    _version, object_id, name, value = _fields(record, 4, 'записи свойства')
    return SetAttributeTask(object_id, name, await context.unpack_value_async(value))


def _single_id_kind(label, cls, what):
    def pack(task, context):
        return Record(label, (VERSION, task.object_id))

    def unpack(record, context):
        _version, object_id = _fields(record, 2, what)
        return cls(object_id)

    return StructureKind(label, VERSION, pack, unpack, entity_types=(cls,))


def _pack_clear(task, context):
    return Record(LABEL_CLEAR_OBJECTS_TASK, (VERSION,))


def _unpack_clear(record, context):
    _fields(record, 1, 'очистки таблицы объектов')
    return ClearObjectsTask()


def _pack_ref(ref, context):
    return Record(LABEL_OBJECT_REF, (VERSION, ref.object_id, ref.worker_token, ref.worker_name))


def _unpack_ref(record, context):
    _version, object_id, worker_token, worker_name = _fields(record, 4, 'ссылки на объект')
    return RemoteObjectRef(object_id, worker_token, worker_name)


def _pack_path(path, context):
    return Record(LABEL_CALLABLE_PATH, (VERSION, path.module, path.qualname))


def _unpack_path(record, context):
    _version, module, qualname = _fields(record, 3, 'пути к вызываемому')
    return CallablePath(module, qualname)


KINDS = (
    StructureKind(LABEL_CALL_TASK, VERSION, _pack_call, _unpack_call, _pack_call_async, _unpack_call_async,
                  entity_types=(CallTask,), children=lambda task: (task.args, task.kwargs)),
    StructureKind(LABEL_EXIT_TASK, VERSION, _pack_exit, _unpack_exit, entity_types=(ExitTask,)),
    StructureKind(LABEL_TASK_RESULT, VERSION, _pack_result, _unpack_result, _pack_result_async, _unpack_result_async,
                  entity_types=(TaskResult,), children=lambda result: (result.value,)),
    StructureKind(LABEL_TASK_FAILURE, VERSION, _pack_failure, _unpack_failure, entity_types=(TaskFailure,)),
    StructureKind(LABEL_CREATE_OBJECT_TASK, VERSION, _pack_create, _unpack_create, _pack_create_async,
                  _unpack_create_async, entity_types=(CreateObjectTask,), children=lambda task: (task.args, task.kwargs)),
    StructureKind(LABEL_CALL_METHOD_TASK, VERSION, _pack_method, _unpack_method, _pack_method_async,
                  _unpack_method_async, entity_types=(CallMethodTask,), children=lambda task: (task.args, task.kwargs)),
    StructureKind(LABEL_GET_ATTRIBUTE_TASK, VERSION, _pack_get, _unpack_get, entity_types=(GetAttributeTask,)),
    StructureKind(LABEL_SET_ATTRIBUTE_TASK, VERSION, _pack_set, _unpack_set, _pack_set_async, _unpack_set_async,
                  entity_types=(SetAttributeTask,), children=lambda task: (task.value,)),
    _single_id_kind(LABEL_RELEASE_OBJECT_TASK, ReleaseObjectTask, 'освобождения объекта'),
    _single_id_kind(LABEL_NEXT_TASK, NextTask, 'шага итерации'),
    StructureKind(LABEL_CLEAR_OBJECTS_TASK, VERSION, _pack_clear, _unpack_clear, entity_types=(ClearObjectsTask,)),
    StructureKind(LABEL_OBJECT_REF, VERSION, _pack_ref, _unpack_ref, entity_types=(RemoteObjectRef,)),
    StructureKind(LABEL_CALLABLE_PATH, VERSION, _pack_path, _unpack_path, entity_types=(CallablePath,)),
)

for _kind in KINDS:
    kernel_register_structure_kind_non_atomic(_kind)
del _kind
