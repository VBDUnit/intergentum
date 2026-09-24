# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модель актов (арх 041 §2, §7, §8, §10): оси, дескриптор аргументов, сведения об исполнении, нагрузки событий.

Три оси акта: ступень (атомарный / голый / обёрнутый), синхронность (sync / async), видимость (public /
private). Секретный аргумент маскируется одной заглушкой `SECRET_MASK` — объектом без значения и без
длины (арх 041 §10). Нагрузки событий — `EventPayload` с подменяемым полем: аргументы у «перед», результат
у «после»; обработчики видят копии, никогда живых объектов.
"""
import dataclasses

from kernel.events import EventPayload

KIND_ATOMIC = 'atomic'
KIND_BARE = 'bare'
KIND_WRAPPED = 'wrapped'
KINDS = (KIND_ATOMIC, KIND_BARE, KIND_WRAPPED)

SYNC = 'sync'
ASYNC = 'async'
SYNCS = (SYNC, ASYNC)

PUBLIC = 'public'
PRIVATE = 'private'
VISIBILITIES = (PUBLIC, PRIVATE)

#: Словесные типы аргументов дескриптора (арх 041 TODO «формат дескриптора»: набор стартовый, расширяем).
ARGUMENT_KINDS = frozenset(('any', 'none', 'bool', 'str', 'int', 'float', 'number', 'bytes', 'list', 'dict', 'set',
                            'tuple', 'talon', 'path'))

#: Категории конвенции концепта 041 «Соглашение об именовании категорий актов»; `secret.N` — по шаблону.
#: Неизвестная категория — предупреждение, не отказ: конвенция расширяема без правки ядра (арх 041 §8).
KNOWN_CATEGORIES = frozenset((
    'irreversible', 'danger',
    'local', 'lan', 'external',
    'filesystem', 'network', 'web_search', 'mail', 'messager', 'telephony', 'dialog', 'inference', 'rag',
    'database', 'process', 'clipboard', 'hardware.camera', 'hardware.display', 'hardware.bio',
    'hardware.audio_in', 'hardware.audio_out', 'hardware.sensor', 'hardware.actuator', 'hardware.ai',
    'hardware.gpu', 'hardware.quantum', 'system',
    'human', 'human.admin', 'human.client', 'human.stranger',
    'robot', 'robot.vehicle', 'robot.mobile', 'robot.fixed', 'robot.swarm',
    'money', 'legal', 'child', 'medicine', 'food', 'environment', 'private', 'public', 'safety', 'credential',
))

#: Имена типов событий исполнения (арх 041 §7, таблица; каталог `events_catalog_scopes` строки 13–19).
ACT_RUN_BEFORE = 'act_run_before_non_atomic'
ACT_RUN_AFTER = 'act_run_after_non_atomic'
ATOMIC_ACT_RUN_BEFORE = 'atomic_act_run_before_atomic'
ATOMIC_ACT_RUN_AFTER = 'atomic_act_run_after_atomic'
ASYNC_ACT_RUN_BEFORE = 'async_act_run_before_non_atomic'
ASYNC_ACT_RUN_AFTER = 'async_act_run_after_non_atomic'
ASYNC_ACT_CANCEL_BEFORE = 'async_act_cancel_before_non_atomic'
ASYNC_ACT_CANCEL_AFTER = 'async_act_cancel_after_non_atomic'
ACT_PROTOCOL_ERROR = 'act_protocol_error_non_atomic'


class _SecretMask:
    """Заглушка секретного аргумента: ни значения, ни длины; один объект на процесс."""

    __slots__ = ()

    def __repr__(self):
        return '<secret>'

    def __reduce__(self):
        return 'SECRET_MASK'


SECRET_MASK = _SecretMask()


@dataclasses.dataclass(frozen=True, slots=True)
class ActArgument:
    """Элемент дескриптора аргументов: имя, секретность (маскирование в событиях и кадрах), словесный тип."""

    name: str
    secret: bool = False
    kind: str = 'any'
    description: str = ''


@dataclasses.dataclass(frozen=True, slots=True)
class ActOutcome:
    """Возврат `run`/`run_async`: результат + сведения об исполнении (арх 041 §2, v26.53-de).

    `external_touched` — трогалась ли внешняя среда (у голого и атомарного всегда истина; у обёрнутого — по
    вызову тела или `raise_external_touched()`); `substituted_by` — владельцы подписок, подменявших аргументы
    или результат; `duration` — секунды по монотонным часам; `tasks` — ручки задач асинхронных подписчиков.
    """

    value: object
    external_touched: bool
    substituted_by: tuple = ()
    duration: float = 0.0
    tasks: tuple = ()


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ActBeforePayload(EventPayload):
    """Нагрузка «перед актом»: подменяемы аргументы (секретные позиции — заглушка, подмене не подлежат)."""

    act: str = ''
    kind: str = ''
    sync: str = ''
    categories: tuple = ()
    hints: tuple = ()
    caller: str | None = None
    arguments: tuple = ()
    SUBSTITUTABLE = frozenset({'arguments'})


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ActAfterPayload(EventPayload):
    """Нагрузка «после акта»: подменяем результат; `external_touched` — факт исполнения."""

    act: str = ''
    kind: str = ''
    sync: str = ''
    categories: tuple = ()
    hints: tuple = ()
    caller: str | None = None
    arguments: tuple = ()
    result: object = None
    external_touched: bool = True
    SUBSTITUTABLE = frozenset({'result'})


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ActCancelPayload(EventPayload):
    """Нагрузка «перед/после отмены асинхронного акта»."""

    act: str = ''
    categories: tuple = ()
    hints: tuple = ()
    caller: str | None = None


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ActProtocolErrorPayload(EventPayload):
    """Нагрузка «ошибка протокола»: направление (`input`/`output`) и причина."""

    act: str = ''
    caller: str | None = None
    direction: str = ''
    reason: str = ''


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ActRegistryPayload(EventPayload):
    """Нагрузка производных событий реестра (регистрация, удаление, затенение, расстенение)."""

    act: str = ''
    owner: str = ''
    operation: str = ''
