# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Запись активности, параметры создания, родословная, инфо-снимок (концепт 020; арх 020 §1, §6.1; арх 040 §3.0).

`Activity` — внутренняя запись реестра, наружу целиком не отдаётся (только `ActivityInfo`). Один класс на три
вида (агентная / инструментальная / комната): данные у видов почти одинаковы, а поведения у записи нет ни у
одного — агентную двигает модуль извне, инструментальную — обвязка исполнения (менеджер тулов, 1.10). Всё,
кроме ленты и меты, неизменяемо после создания. Родословная — frozen-кортеж карточек предков по цепочке
эмиттеров ВНУТРИ комнаты, от корня к создателю: у корневой активности она пуста (комната внутрь родословной
не входит — вердикт архитектора при открытии 1.7); карточка несёт имя тула, у агентной оно пустое (роли ядру
неизвестны).
"""
import dataclasses

from kernel.entities.base import MutableObjectWithSubscribers
from kernel.entities.chunks import Chunk
from kernel.entities.identifiers import AgentActivityId, RoomId, ToolActivityId
from kernel.entities.meta import AREAS, Meta, validate_key_name, validate_value

AGENT = 'agent'
TOOL = 'tool'
ROOM = 'room'
KINDS = (AGENT, TOOL, ROOM)
#: Имя тула, чьё тело принадлежит ядру, — комната (арх 030 §1).
ROOM_TOOL_NAME = 'room'
#: Режимы изоляции комнаты (арх 030 §4); в 1.7 поддержан только `local`.
ISOLATION_LOCAL = 'local'
ISOLATION_PROCESS = 'process'
ISOLATION_CONTAINER = 'container'
ISOLATIONS = (ISOLATION_LOCAL, ISOLATION_PROCESS, ISOLATION_CONTAINER)

ID_TYPES = {AGENT: AgentActivityId, TOOL: ToolActivityId, ROOM: RoomId}


def check_meta_pairs(pairs):
    """Пары меты при создании — `(область, ключ, значение)`; проверка на границе, владелец — вызывающий."""
    out = []
    for triple in pairs:
        if not isinstance(triple, tuple) or len(triple) != 3:
            raise TypeError(f'пара меты при создании — кортеж (область, ключ, значение), получено {triple!r}')
        area, key, value = triple
        if area not in AREAS:
            raise ValueError(f'область меты — одна из {AREAS}, получено {area!r}')
        validate_key_name(key)
        validate_value(value)
        out.append((area, key, value))
    return tuple(out)


def check_arguments(arguments):
    """Аргументы вызова тула — `(имя, значение)`: значение — текст либо кортеж чанков (арх 020 §1)."""
    out = []
    for pair in arguments:
        if not isinstance(pair, tuple) or len(pair) != 2 or not isinstance(pair[0], str) or not pair[0]:
            raise TypeError(f'аргумент вызова — кортеж (имя, значение), получено {pair!r}')
        name, value = pair
        if isinstance(value, str):
            out.append((name, value))
            continue
        if isinstance(value, Chunk):
            value = (value,)
        if isinstance(value, (tuple, list)) and value and all(isinstance(item, Chunk) for item in value):
            out.append((name, tuple(value)))
            continue
        raise TypeError(f'значение аргумента «{name}» — строка или непустой кортеж чанков, получено {type(value).__name__}')
    return tuple(out)


@dataclasses.dataclass(frozen=True, slots=True)
class ToolLaunchParams:
    """Параметры запуска тула: имя, аргументы, пары меты создаваемой активности (арх 020 §1)."""

    tool_name: str
    arguments: tuple = ()
    meta: tuple = ()

    def __post_init__(self):
        if not isinstance(self.tool_name, str) or not self.tool_name:
            raise ValueError('имя тула — непустая строка')
        object.__setattr__(self, 'arguments', check_arguments(self.arguments))
        object.__setattr__(self, 'meta', check_meta_pairs(self.meta))


@dataclasses.dataclass(frozen=True, slots=True)
class AgentActivityParams:
    """Параметры агентной активности: только пары меты — наполнение (роль, задача) делают модули после создания."""

    meta: tuple = ()

    def __post_init__(self):
        object.__setattr__(self, 'meta', check_meta_pairs(self.meta))


@dataclasses.dataclass(frozen=True, slots=True)
class LineageCard:
    """Карточка предка: идентификатор, вид, имя тула (у агентной — `None`), комната."""

    activity_id: object
    kind: str
    tool_name: str | None
    room_id: object


@dataclasses.dataclass(frozen=True, slots=True)
class ActivityInfo:
    """Инфо-снимок активности (наружу вместо записи): без ленты и без меты."""

    id: object
    kind: str
    emitter_id: object
    room_id: object
    tool_name: str | None
    tool_owner: str | None
    created: str | None
    lineage: tuple
    is_root: bool
    root_activity_id: object        # у комнаты — её корневая; у прочих — None
    generation: int


class Activity(MutableObjectWithSubscribers):
    """Запись реестра: поля закрыты; лента и мета живые, остальное неизменяемо."""

    __slots__ = ('_id', '_kind', '_emitter_id', '_room_id', '_tool_name', '_tool_owner', '_created', '_meta',
                 '_feed', '_lineage', '_root_id')

    def __init__(self, identifier, kind, emitter_id, room_id, tool_name, tool_owner, created, feed, lineage,
                 root_id=None):
        MutableObjectWithSubscribers.__init__(self)
        if kind not in KINDS:
            raise ValueError(f'вид активности — один из {KINDS}, получено {kind!r}')
        if not isinstance(identifier, ID_TYPES[kind]):
            raise TypeError(f'идентификатор активности вида {kind} — {ID_TYPES[kind].__name__}, '
                            f'получено {type(identifier).__name__}')
        self._id = identifier
        self._kind = kind
        self._emitter_id = emitter_id
        self._room_id = room_id
        self._tool_name = tool_name
        self._tool_owner = tool_owner
        self._created = created
        self._meta = Meta(f'activity.meta:{identifier.value}')
        self._meta.subscribe(self, container=True)
        # Подписку ленты на активность (контейнерное ребро; у комнаты — пассажир) ставит менеджер: он знает, кто владелец.
        self._feed = feed
        self._lineage = tuple(lineage)
        self._root_id = root_id

    @property
    def id(self):
        return self._id

    @property
    def kind(self):
        return self._kind

    @property
    def emitter_id(self):
        return self._emitter_id

    @property
    def room_id(self):
        return self._room_id

    @property
    def tool_name(self):
        return self._tool_name

    @property
    def tool_owner(self):
        return self._tool_owner

    @property
    def created(self):
        return self._created

    @property
    def meta(self):
        return self._meta

    @property
    def feed(self):
        return self._feed

    @property
    def lineage(self):
        return self._lineage

    @property
    def root_id(self):
        return self._root_id

    @property
    def is_root(self):
        """Признак корневой: эмиттер равен родительской комнате (концепт 030); отдельного флага нет."""
        return self._emitter_id is not None and self._emitter_id == self._room_id

    def card(self):
        return LineageCard(self._id, self._kind, self._tool_name if self._kind != AGENT else None, self._room_id)

    def info(self):
        return ActivityInfo(self._id, self._kind, self._emitter_id, self._room_id, self._tool_name, self._tool_owner,
                            self._created, self._lineage, self.is_root, self._root_id, self._feed.change_counter)

    def __repr__(self):
        return f'Activity({self._kind} {self._id.value})'
