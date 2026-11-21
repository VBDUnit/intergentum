# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Эффектор — паспорт и класс сеанса (концепт и арх 043 §2; ТЗ 1.11г §1 п.1–9, §2.4; записка §4).

Эффектор — как «эффект» в программах обработки контента: стек эффекторов последовательно преобразует контент, и тип
контента по ходу может меняться. Модуль создаёт паспорт конкретного вида (`Decoder`, `Encoder`, `Processor`,
`Converter`, `Generator`, `Analyzer`) и регистрирует его в менеджере (`kernel_register_effector_atomic`). Экземпляр
эффектора — сеанс: один на каждое использование, со своим состоянием.

Паспорт неизменяем: имя, вид, типы входа и выхода, схема параметров, класс сеанса (или ссылка «класс внешней среды»
`ExternalClass` — код, который процесс системы не импортирует), способ исполнения, признаки потока, атрибуты
маршрутизации. Исполнение — методами самого эффектора (`invoke`, `invoke_async`, `session`, `session_async`): объект
в руках вызывающего, как акт; работу делает менеджер, к которому эффектор привязан регистрацией. Гейты — в `gates`.

Модуль ядра не импортирует: паспорта создают модули и стоковые эффекторы, исполнение берёт привязанный менеджер.
"""
from kernel.lib import wildcards
from kernel.multimodal.errors import EffectorExecutionError
from kernel.multimodal.schema import Schema
from kernel.multimodal.session import AsyncEffectorSession, EffectorSession, is_async_session

__all__ = ('EXECUTION_IN_PROCESS_ONLY', 'EXECUTION_POOL_ONLY', 'EXECUTION_BOTH', 'EXECUTIONS', 'PREFER_IN_PROCESS',
           'PREFER_POOL', 'PREFERENCES', 'KIND_ENCODER', 'KIND_DECODER', 'KIND_PROCESSOR', 'KIND_CONVERTER',
           'KIND_GENERATOR', 'KIND_ANALYZER', 'NOT_UNIVERSAL', 'UNIVERSAL_BINARY', 'UNIVERSAL_BINARY_AND_TEXT',
           'UNIVERSALITIES', 'accepts_input', 'RECOGNITION_PATTERN', 'is_refusal', 'is_recognizer', 'ExternalClass',
           'Effector', 'Encoder', 'Decoder', 'Processor', 'Converter', 'Generator', 'Analyzer')

EXECUTION_IN_PROCESS_ONLY = 'in_process_only'
EXECUTION_POOL_ONLY = 'pool_only'
EXECUTION_BOTH = 'both'
EXECUTIONS = (EXECUTION_IN_PROCESS_ONLY, EXECUTION_POOL_ONLY, EXECUTION_BOTH)
#: Желаемое исполнение при вызове (применяется, где регистрация дала выбор).
PREFER_IN_PROCESS = 'in_process'
PREFER_POOL = 'pool'
PREFERENCES = (PREFER_IN_PROCESS, PREFER_POOL)

KIND_ENCODER = 'encoder'
KIND_DECODER = 'decoder'
KIND_PROCESSOR = 'processor'
KIND_CONVERTER = 'converter'
KIND_GENERATOR = 'generator'
KIND_ANALYZER = 'analyzer'

#: Универсальность входа (арх 043; ТЗ 1.15ж, пакет 6.5): только объявленные типы / любой бинарный чанк / любой
#: бинарный и текстовый. Универсальный эффектор в маршрутах не участвует.
NOT_UNIVERSAL = 'not_universal'
UNIVERSAL_BINARY = 'universal_binary'
UNIVERSAL_BINARY_AND_TEXT = 'universal_binary_and_text'
UNIVERSALITIES = (NOT_UNIVERSAL, UNIVERSAL_BINARY, UNIVERSAL_BINARY_AND_TEXT)


class ExternalClass:
    """Ссылка на класс сеанса во внешней среде (модуль и имя) — без импорта у процесса системы: код внешней среды
    живёт вне системы и исполняется только в воркере. Ссылку статически проверяет линтер (`external_class_reference`)."""

    __slots__ = ('module', 'qualname')

    def __init__(self, module, qualname):
        if not isinstance(module, str) or not module or not isinstance(qualname, str) or not qualname:
            raise TypeError('класс внешней среды — непустые строки модуля и имени')
        self.module = module
        self.qualname = qualname

    def __eq__(self, other):
        return isinstance(other, ExternalClass) and (other.module, other.qualname) == (self.module, self.qualname)

    def __hash__(self):
        return hash((self.module, self.qualname))

    def __repr__(self):
        return f'ExternalClass({self.module}.{self.qualname})'


def _hints(values):
    if isinstance(values, str):
        values = (values,)
    return tuple(value.casefold() if isinstance(value, str) else value for value in (values or ()))


def accepts_input(effector, hint, is_text):
    """Принимает ли эффектор на вход чанк с подсказкой типа `hint` (текстовый — `is_text`) по своей универсальности:
    не универсальный — только объявленные типы; универсальный бинарный — любой бинарный, текстовый — только
    объявленный; универсальный бинарный и текстовый — любой."""
    universality = effector.universality
    if universality == UNIVERSAL_BINARY_AND_TEXT:
        return True
    if universality == UNIVERSAL_BINARY and not is_text:
        return True
    return hint in effector.input_types


#: Маска имён анализаторов распознавания типа (концепт 043 «Конвенция наличия простых анализаторов», арх 043 §7а).
RECOGNITION_PATTERN = 'analyzer_*_is_content'


def is_refusal(value):
    """Отказ анализатора распознавания: `False`, `None` (голые — единственное, что такой анализатор отдаёт мимо правила
    «структура — словарь»), `{'value': False}`, `{'value': None}` — равноправно (решение владельца 23.10)."""
    if isinstance(value, dict):
        value = value.get('value')
    return value is False or value is None


def is_recognizer(effector):
    """Анализатор распознавания типа — по виду и маске имени."""
    return effector.KIND == KIND_ANALYZER and wildcards.matches(RECOGNITION_PATTERN, effector.name.casefold())


class Effector:
    """Паспорт эффектора (абстрактный; регистрируются подвиды)."""

    KIND = None

    __slots__ = ('_name', '_session', '_async_session', '_input_types', '_output_types', '_parameters', '_execution', '_input_stream',
                 '_output_stream', '_routable', '_lossy', '_cost', '_universality', '_max_duration', '_prose', '_manager', '_owner',
                 '_state', '_deleters', '_alive', '_worker_task_timeout')

    def __init__(self, *, name, session, async_session=None, input_types=(), output_types=(), parameters=(),
                 execution=EXECUTION_IN_PROCESS_ONLY, input_stream=False, output_stream=False, routable=False, lossy=None,
                 cost=100, universality=NOT_UNIVERSAL, max_duration=None, worker_task_timeout=None, prose=None):
        """`session` — класс сеанса (синхронный, асинхронный или `ExternalClass`); `async_session` — второй,
        асинхронный комплект тела у эффектора с синхронным `session` (вердикт 1.11г: синхронная попытка идёт
        синхронным телом, асинхронный запуск — асинхронным, без него — синхронным). `max_duration` — верхний
        адекватный предел работы в худшем случае, секунды; обязателен — без него регистрация отказывает (арх 043
        «Предел времени»; из пределов звеньев складывается дедлайн цепочки). `worker_task_timeout` —
        секунды на отдельную задачу воркера; `None` — настройка пула."""
        if self.KIND is None:
            raise TypeError('Effector — абстрактный паспорт: регистрируется конкретный вид (Decoder, Encoder, …)')
        self._name = name.casefold() if isinstance(name, str) else name
        self._session = session
        self._async_session = async_session
        self._input_types = _hints(input_types)
        self._output_types = _hints(output_types)
        self._parameters = parameters if isinstance(parameters, Schema) else Schema(tuple(parameters or ()))
        self._execution = execution
        self._input_stream = input_stream
        self._output_stream = output_stream
        self._routable = routable
        self._lossy = lossy
        self._cost = cost
        self._universality = universality
        self._max_duration = max_duration
        self._worker_task_timeout = worker_task_timeout
        self._prose = prose
        self._manager = None
        self._owner = None
        self._state = None                 # ячейка занятости (`sync/busy_cell.py`), даёт менеджер при регистрации
        self._deleters = 0                 # удаления с ожиданием, присоединившиеся к закрытой ячейке (под замком)
        self._alive = False

    # --- паспорт ---

    @property
    def name(self):
        return self._name

    @property
    def kind(self):
        return self.KIND

    @property
    def session_class(self):
        return self._session

    @property
    def async_session_class(self):
        """Второй, асинхронный комплект тела или `None`."""
        return self._async_session

    @property
    def sync_session_class(self):
        """Синхронное тело — им идёт синхронная попытка; `None` у асинхронного и у класса внешней среды."""
        session = self._session
        return None if isinstance(session, ExternalClass) or is_async_session(session) else session

    @property
    def async_body_class(self):
        """Тело асинхронного запуска: асинхронный комплект, а без него — синхронный (в процессе-воркере он читает
        файлы сам; в процессе системы на теле не в памяти откажет — ошибка с подсказкой)."""
        return self._async_session if self._async_session is not None else self._session

    @property
    def input_types(self):
        return self._input_types

    @property
    def output_types(self):
        return self._output_types

    @property
    def parameters(self):
        return self._parameters

    @property
    def execution(self):
        return self._execution

    @property
    def input_stream(self):
        return self._input_stream

    @property
    def output_stream(self):
        return self._output_stream

    @property
    def routable(self):
        return self._routable

    @property
    def lossy(self):
        return self._lossy

    @property
    def cost(self):
        return self._cost

    @property
    def universality(self):
        return self._universality

    @property
    def max_duration(self):
        return self._max_duration

    @property
    def worker_task_timeout(self):
        return self._worker_task_timeout

    @property
    def prose(self):
        return self._prose

    @property
    def owner(self):
        return self._owner

    @property
    def is_alive(self):
        return self._alive

    @property
    def is_external(self):
        return isinstance(self._session, ExternalClass)

    @property
    def asynchronous(self):
        """Синхронного тела нет: попытка синхронно невозможна; у класса внешней среды — `None` (неизвестно)."""
        return None if self.is_external else is_async_session(self._session)

    def __repr__(self):
        return f'{type(self).__name__}({self._name!r})'

    # --- исполнение (работу делает привязанный менеджер) ---

    def _executor(self):
        if self._manager is None or not self._alive:
            raise EffectorExecutionError(f'эффектор «{self._name}» не зарегистрирован (снят или ещё не регистрировался)')
        return self._manager.execution

    def can_run_sync(self, preferred_execution=None):
        """Есть ли смысл пытаться синхронно: синхронное тело есть и место исполнения — процесс системы. Сама
        попытка может не удаться (тело чанка не в памяти) — это ответ `try_invoke`, не этой проверки."""
        if not self._alive or self.sync_session_class is None:
            return False
        return self._manager.execution.place_of(self, preferred_execution, quiet=True) == EXECUTION_IN_PROCESS_ONLY

    def can_run_async(self):
        """Асинхронно можно всегда, пока эффектор зарегистрирован."""
        return self._alive

    def try_invoke(self, input=None, parameters=None, *, preferred_execution=None):
        """Попытаться выполнить одну итерацию синхронно: `(True, результат)` либо `(False, None)` — синхронного тела
        нет, место — пул, или телу нужно тело чанка, которого нет в памяти (как у попытки чтения чанка). Ошибки
        входа, параметров и самого тела — исключения, как у асинхронного запуска."""
        return self._executor().try_invoke(self, input, parameters, preferred_execution)

    async def invoke_async(self, input=None, parameters=None, *, preferred_execution=None):
        """Одна итерация асинхронно — в процессе или в пуле по способу исполнения."""
        return await self._executor().invoke_async(self, input, parameters, preferred_execution)

    def session(self, input=None, parameters=None, *, preferred_execution=None):
        """Синхронный сеанс (`with`): итерация, `setup`, `feed`, `finish` (только если `can_run_sync`); отказ
        попытки посреди сеанса — `SyncAttemptRefusedError` вызывающему (целиком или ничего делает цепочка)."""
        return self._executor().session(self, input, parameters, preferred_execution)

    def session_async(self, input=None, parameters=None, *, preferred_execution=None):
        """Асинхронный сеанс (`async with`): асинхронная итерация, `setup_async`, `feed_async`, `finish_async`."""
        return self._executor().session_async(self, input, parameters, preferred_execution)


class Encoder(Effector):
    """Кодировщик: сырьё → кодированный формат; объявляет сжатие без потерь и с потерями (оба «нет» — легально)."""

    KIND = KIND_ENCODER
    __slots__ = ('_lossless_compression', '_lossy_compression')

    def __init__(self, *, lossless_compression=None, lossy_compression=None, **passport):
        super().__init__(**passport)
        self._lossless_compression = lossless_compression
        self._lossy_compression = lossy_compression

    @property
    def lossless_compression(self):
        return self._lossless_compression

    @property
    def lossy_compression(self):
        return self._lossy_compression


class Decoder(Effector):
    """Декодировщик: кодированный формат → сырьё."""

    KIND = KIND_DECODER
    __slots__ = ()


class Processor(Effector):
    """Обработчик: тот же тип на входе и выходе (`types`); извлекатель — обработчик с именем по роли `extractor_`."""

    KIND = KIND_PROCESSOR
    __slots__ = ()

    def __init__(self, *, types=(), **passport):
        super().__init__(input_types=types, output_types=types, **passport)


class Converter(Effector):
    """Конвертер: пары «тип входа → тип выхода» — словарь или последовательность пар.

    Последовательностью у одного входа может быть несколько выходов (разбор контейнера: pdf → markdown, pdf → png, …;
    решение владельца 28.10) — только у немаршрутизируемого: маршрутизатор зовёт звено без ожидаемого выхода, и ребро
    обязано однозначно следовать из входа (гейт).

    Универсальный конвертер (`universality` ≠ `not_universal`) пар не объявляет — только типы выхода `output_types`
    (LLM-конвертер «любой контент → текст»; арх 043, v26.142): вход у него любой по универсальности. Пары у
    универсального и типы выхода мимо пар у обычного — отказ гейта."""

    KIND = KIND_CONVERTER
    __slots__ = ('_pairs', '_bare_outputs')

    def __init__(self, *, pairs=None, output_types=(), **passport):
        items = tuple(pairs.items()) if isinstance(pairs, dict) else tuple(pairs or ())
        for item in items:
            if not isinstance(item, tuple) or len(item) != 2:
                raise TypeError(f'конвертер: пара — кортеж «тип входа, тип выхода», получено {item!r}')
        unique = []
        for item in items:
            if item not in unique:
                unique.append(item)
        bare = _hints(output_types)
        super().__init__(input_types=tuple(dict.fromkeys(source for source, _ in unique)),
                         output_types=tuple(dict.fromkeys([target for _, target in unique] + list(bare))), **passport)
        self._bare_outputs = bool(bare)
        self._pairs = tuple((source.casefold() if isinstance(source, str) else source,
                             target.casefold() if isinstance(target, str) else target) for source, target in unique)

    @property
    def pairs(self):
        """Кортеж пар `(тип входа, тип выхода)` в порядке объявления, без повторов."""
        return self._pairs

    @property
    def bare_outputs(self):
        """Объявлены ли типы выхода без пар (`output_types`) — так делает только универсальный конвертер."""
        return self._bare_outputs


class Generator(Effector):
    """Генератор: структура → контент; схема входа обязательна у маршрутизируемого."""

    KIND = KIND_GENERATOR
    __slots__ = ('_input_schema',)

    def __init__(self, *, input_schema=None, **passport):
        super().__init__(**passport)
        self._input_schema = Schema(input_schema) if input_schema is not None else None

    @property
    def input_schema(self):
        return self._input_schema


class Analyzer(Effector):
    """Анализатор: контент → структура; схема выхода обязательна у маршрутизируемого."""

    KIND = KIND_ANALYZER
    __slots__ = ('_output_schema',)

    def __init__(self, *, output_schema=None, **passport):
        super().__init__(**passport)
        self._output_schema = Schema(output_schema) if output_schema is not None else None

    @property
    def output_schema(self):
        return self._output_schema


#: Базовые классы сеанса — для гейтов («класс сеанса — наследник одного из них»).
SESSION_BASES = (EffectorSession, AsyncEffectorSession)
