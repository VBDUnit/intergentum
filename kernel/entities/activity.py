# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Записи активностей, параметры создания, родословная, инфо-снимки (концепт 020; арх 020 §1, §6.1; арх 030; арх 040 §3.0).

Иерархия записей — по видам концепта 020/030 (вердикт архитектора, 1.7):

    Activity                 — база: идентификатор, эмиттер, комната, время создания, мета, лента, родословная
    AgentActivity(Activity)  — ничего сверх базы: агентная активность — структура данных, её двигает модуль извне
    ToolActivity(Activity)   — плюс имя тула, модуль-владелец, аргументы запуска (проекция — первое сообщение) и
                               признак «запуск с предварительной проверкой»; тело исполняет обвязка менеджера тулов
    RoomActivity(ToolActivity)      — абстрактная: плюс корневая активность и режим изоляции; имя тула — имя
                                      породившего комнатного тула, у комнаты от программной двери — `None`
      LocalRoomActivity             — комната в текущем процессе (арх 030 §4.1)
      RemoteRoomActivity            — абстрактная: оболочка над дочерним процессом (той же системой; арх 030 §4.2–4.3)
        RemoteProcessRoomActivity   — отдельный процесс (заход 1.14)
        RemoteContainerRoomActivity — контейнер (заход 1.14)

Поведения (тело, ожидание, завершение) нет ни у одного класса — только данные и методы-операции. Модулю активность
отдаётся ЖИВЫМ объектом (`kernel_get_activity_atomic`): её публичные методы — делегаты в операции менеджера
активностей (реализация одна, там же замок ядра и события); имена носят класс операции постфиксом, как функции
ядра (вердикт 1.7), чтения неизменяемых полей — свойства. Лента наружу не отдаётся: она за методами активности.
Инфо-снимок той же иерархии (`ActivityInfo` / `AgentActivityInfo` / `ToolActivityInfo` / `RoomInfo`) — для
событий, GUI и снимков. Всё, кроме
ленты и меты, неизменяемо после создания. Родословная — frozen-кортеж карточек предков по цепочке эмиттеров ВНУТРИ
комнаты, от корня к создателю (`AgentCard` / `ToolCard`; комната в родословной — `ToolCard` с признаком `room`); у
корневой активности она пуста — комната внутрь родословной не входит.
"""
import dataclasses
import datetime
import inspect

from kernel.entities.base import MutableObjectWithSubscribers
from kernel.entities.chunks import Chunk
from kernel.entities.message import Message
from kernel.entities.identifiers import AgentActivityId, Identifier, RoomId, ToolActivityId
from kernel.entities.meta import AREAS, DOOR_ACTIVITY, Meta, validate_key_name, validate_value

#: Метки видов — для нагрузок событий и инфо-снимков (не дискриминатор в коде: код различает записи типом).
AGENT = 'agent'
TOOL = 'tool'
ROOM = 'room'
KINDS = (AGENT, TOOL, ROOM)
#: Зарезервированное имя аргумента вызова: нагрузка тула высшего порядка — съеденный распознавателем следующий
#: вызов, разобранный (`ToolLaunchParams`); у комнатного тула с корнем-тулом из него строится корневая (§4а).
PAYLOAD_ARGUMENT = 'tool'
#: Режимы изоляции комнаты (арх 030 §4); удалённые — заход 1.14 (классы и параметры — 1.10).
ISOLATION_LOCAL = 'local'
ISOLATION_PROCESS = 'process'
ISOLATION_CONTAINER = 'container'
ISOLATIONS = (ISOLATION_LOCAL, ISOLATION_PROCESS, ISOLATION_CONTAINER)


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
    """Аргументы вызова тула — `(имя, значение)`: значение — текст либо кортеж чанков (арх 020 §1); под
    зарезервированным именем `tool` — только разобранный вызов-нагрузка (`ToolLaunchParams`, приложение §4а)."""
    out = []
    for pair in arguments:
        if not isinstance(pair, tuple) or len(pair) != 2 or not isinstance(pair[0], str) or not pair[0]:
            raise TypeError(f'аргумент вызова — кортеж (имя, значение), получено {pair!r}')
        name, value = pair
        if name.casefold() == PAYLOAD_ARGUMENT:
            if not isinstance(value, ToolLaunchParams):
                raise TypeError(f'аргумент «{PAYLOAD_ARGUMENT}» зарезервирован под нагрузку тула высшего порядка — '
                                f'разобранный вызов ToolLaunchParams, получено {type(value).__name__}')
            out.append((PAYLOAD_ARGUMENT, value))
            continue
        if isinstance(value, ToolLaunchParams):
            raise TypeError(f'вызов-нагрузка передаётся только под именем «{PAYLOAD_ARGUMENT}», не «{name}»')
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


def check_start_messages(messages):
    """Стартовые сообщения ленты создаваемой активности (приложение к ТЗ 1.10 §4): кортеж `Message`, ещё не в лентах."""
    out = tuple(messages)
    for message in out:
        if not isinstance(message, Message):
            raise TypeError(f'стартовое сообщение — Message, получено {type(message).__name__}')
        if message.meta.is_bound:
            raise ValueError(f'стартовое сообщение {message.id.value} уже лежит в ленте')
    return out


def check_launch_check(function):
    """Функция-проверка при запуске (приложение к ТЗ 1.10 §3): корутина-функция без аргументов → `True`/`False`."""
    if function is None:
        return None
    if not inspect.iscoroutinefunction(function):
        raise TypeError('launch_check — async def без аргументов, возвращающая True (запускать) или False')
    return function


# --- параметры создания (арх 020 §1; приложение к ТЗ 1.10 §3, §4) ---

@dataclasses.dataclass(frozen=True, slots=True)
class ToolLaunchParams:
    """Параметры запуска тула: имя, аргументы, пары меты создаваемой активности; необязательные функция-проверка
    перед телом (содержимое ядру безразлично) и стартовые сообщения ленты (после первого сообщения ядра)."""

    tool_name: str
    arguments: tuple = ()
    meta: tuple = ()
    launch_check: object = dataclasses.field(default=None, kw_only=True, compare=False)
    start_messages: tuple = dataclasses.field(default=(), kw_only=True)

    def __post_init__(self):
        if not isinstance(self.tool_name, str) or not self.tool_name:
            raise ValueError('имя тула — непустая строка')
        object.__setattr__(self, 'arguments', check_arguments(self.arguments))
        object.__setattr__(self, 'meta', check_meta_pairs(self.meta))
        object.__setattr__(self, 'launch_check', check_launch_check(self.launch_check))
        object.__setattr__(self, 'start_messages', check_start_messages(self.start_messages))


@dataclasses.dataclass(frozen=True, slots=True)
class AgentActivityParams:
    """Параметры агентной активности: пары меты и стартовые сообщения — наполнение (роль, задача) делают модули
    после создания (по ключам меты и стартовым сообщениям, канон ролей)."""

    meta: tuple = ()
    start_messages: tuple = dataclasses.field(default=(), kw_only=True)

    def __post_init__(self):
        object.__setattr__(self, 'meta', check_meta_pairs(self.meta))
        object.__setattr__(self, 'start_messages', check_start_messages(self.start_messages))


# --- карточки родословной (арх 020 §6.1) ---

@dataclasses.dataclass(frozen=True, slots=True)
class LineageCard:
    """Карточка предка: идентификатор и комната; вид — типом карточки."""

    activity_id: Identifier
    room_id: Identifier | None

    @property
    def kind(self):
        raise NotImplementedError


@dataclasses.dataclass(frozen=True, slots=True)
class AgentCard(LineageCard):
    """Карточка агентного предка: ничего сверх базы (ролей ядро не знает)."""

    @property
    def kind(self):
        return AGENT


@dataclasses.dataclass(frozen=True, slots=True)
class ToolCard(LineageCard):
    """Карточка инструментального предка: имя тула; у комнаты — признак `room` (имя — породившего комнатного тула,
    `None` у комнаты от программной двери)."""

    tool_name: str | None = None
    room: bool = False

    @property
    def kind(self):
        return ROOM if self.room else TOOL


# --- инфо-снимки (наружу вместо записей; без ленты и без меты) ---

@dataclasses.dataclass(frozen=True, slots=True)
class ActivityInfo:
    id: Identifier
    kind: str
    emitter_id: Identifier | None
    room_id: Identifier | None
    created: datetime.datetime | None       # с поясом, из `system_acts.local_datetime()`
    lineage: tuple
    is_root: bool
    generation: int


@dataclasses.dataclass(frozen=True, slots=True)
class AgentActivityInfo(ActivityInfo):
    pass


@dataclasses.dataclass(frozen=True, slots=True)
class ToolActivityInfo(ActivityInfo):
    tool_name: str | None = None            # `None` — у комнаты от программной двери (тула нет)
    tool_owner: str | None = None
    arguments: tuple = ()
    launch_checked: bool = False


@dataclasses.dataclass(frozen=True, slots=True)
class RoomInfo(ToolActivityInfo):
    root_activity_id: Identifier | None = None
    isolation: str = ISOLATION_LOCAL
    shell_state: str | None = None          # у удалённой комнаты — `SHELL_*`; у локальной — `None`


#: Состояния оболочки процессной комнаты у родителя (ТЗ 1.15 §1 п.28): «заказана» (оболочка есть, тела нет) →
#: «соединяется с телом» (процесс запускается, канала ещё нет) → «тело подключено» (канал мира присоединён).
#: Переходы — только атомарные операции под `KernelLock` родителя.
SHELL_ORDERED = 'ordered'
SHELL_CONNECTING = 'connecting'
SHELL_ATTACHED = 'attached'
SHELL_STATES = (SHELL_ORDERED, SHELL_CONNECTING, SHELL_ATTACHED)


# --- записи реестра ---

class Activity(MutableObjectWithSubscribers):
    """База записей: поля закрыты; лента и мета живые, остальное неизменяемо. Поведения нет."""

    __slots__ = ('_manager', '_id', '_emitter_id', '_room_id', '_created', '_meta', '_feed', '_lineage')
    ID_TYPE = None
    KIND = None

    def __init__(self, manager, identifier, emitter_id, room_id, created, feed, lineage):
        if type(self) is Activity:
            raise TypeError('Activity абстрактна: создавай AgentActivity, ToolActivity или комнату')
        if not isinstance(identifier, self.ID_TYPE):
            raise TypeError(f'{type(self).__name__}: идентификатор — {self.ID_TYPE.__name__}, '
                            f'получено {type(identifier).__name__}')
        MutableObjectWithSubscribers.__init__(self)
        self._manager = manager
        self._id = identifier
        self._emitter_id = emitter_id
        self._room_id = room_id
        self._created = created
        self._meta = Meta(DOOR_ACTIVITY, f'activity.meta:{identifier.value}')
        self._meta.subscribe(self, container=True)
        # Подписку ленты на активность (контейнерное ребро; у комнаты — пассажир) ставит менеджер: он знает владельца.
        self._feed = feed
        self._lineage = tuple(lineage)

    @property
    def id(self):
        return self._id

    @property
    def kind(self):
        return self.KIND

    @property
    def emitter_id(self):
        return self._emitter_id

    @property
    def room_id(self):
        return self._room_id

    @property
    def created(self):
        return self._created

    @property
    def meta(self):
        return self._meta

    @property
    def lineage(self):
        return self._lineage

    @property
    def is_root(self):
        """Признак корневой: эмиттер равен родительской комнате (концепт 030); отдельного флага нет."""
        return self._emitter_id is not None and self._emitter_id == self._room_id

    def _card(self):
        raise NotImplementedError

    def _info_fields(self):
        return (self._id, self.KIND, self._emitter_id, self._room_id, self._created, self._lineage, self.is_root,
                self._feed.change_counter)

    def _info(self):
        raise NotImplementedError

    # --- операции (делегаты в менеджер активностей; реализация одна) ---

    def info_atomic(self):
        return self._manager.kernel_get_activity_info_atomic(self._id)

    def exists_atomic(self):
        return self._manager.kernel_activity_exists_atomic(self._id)

    def children_atomic(self):
        return self._manager.kernel_get_child_activities_atomic(self._id)

    def live_emitter_atomic(self):
        return self._manager.kernel_find_live_emitter_atomic(self._id)

    def top_room_atomic(self):
        return self._manager.kernel_find_top_room_atomic(self._id)

    def generation_atomic(self):
        return self._manager.kernel_get_generation_atomic(self._id)

    def feed_generations_atomic(self):
        return self._manager.kernel_get_feed_generations_atomic(self._id)

    def feed_length_atomic(self):
        return self._manager.kernel_get_feed_length_atomic(self._id)

    def get_message_atomic(self, message_id):
        return self._manager.kernel_get_message_atomic(self._id, message_id)

    def get_message_at_atomic(self, index):
        return self._manager.kernel_get_message_at_atomic(self._id, index)

    def messages_non_atomic(self, from_index=0, max_count=None):
        """Живая выборка: кортеж живых сообщений на момент; `max_count` — потолок."""
        return self._manager.kernel_get_feed_messages_non_atomic(self._id, from_index, max_count)

    def feed_snapshot_non_atomic(self, from_index=0, max_count=None, light=False):
        return self._manager.kernel_get_feed_snapshot_non_atomic(self._id, from_index, max_count, light)

    def find_messages_atomic(self, meta_key, meta_value=None, backwards=True):
        return self._manager.kernel_find_messages_atomic(self._id, meta_key, meta_value, backwards)

    def find_in_lineage_atomic(self, meta_key, meta_value=None, first_only=False):
        return self._manager.kernel_find_in_lineage_atomic(self._id, meta_key, meta_value, first_only)

    def find_message_ascending_atomic(self, predicate, options):
        return self._manager.kernel_find_message_ascending_atomic(self._id, predicate, options)

    def collect_messages_ascending_atomic(self, predicate, options):
        return self._manager.kernel_collect_messages_ascending_atomic(self._id, predicate, options)

    def find_messages_iterative_non_atomic(self, predicate, batch=None, limit=None):
        if batch is None:
            return self._manager.kernel_find_messages_iterative_non_atomic(self._id, predicate, limit=limit)
        return self._manager.kernel_find_messages_iterative_non_atomic(self._id, predicate, batch, limit)

    def add_message_atomic(self, message):
        return self._manager.kernel_add_message_atomic(self._id, message)

    def insert_message_after_atomic(self, anchor_message_id, message):
        return self._manager.kernel_insert_message_after_atomic(self._id, anchor_message_id, message)

    def insert_message_at_atomic(self, index, message):
        return self._manager.kernel_insert_message_at_atomic(self._id, index, message)

    def remove_message_atomic(self, message_id, *, expected_generation=None):
        return self._manager.kernel_remove_message_atomic(self._id, message_id, expected_generation=expected_generation)

    def replace_message_content_atomic(self, message_id, source_message, meta_mode, *, expected_generation=None):
        return self._manager.kernel_replace_message_content_atomic(self._id, message_id, source_message, meta_mode,
                                                                   expected_generation=expected_generation)

    def replace_or_add_message_atomic(self, message_id_or_none, message):
        return self._manager.kernel_replace_or_add_message_atomic(self._id, message_id_or_none, message)

    def replace_feed_range_atomic(self, from_message_id, to_message_id, new_messages):
        return self._manager.kernel_replace_feed_range_atomic(self._id, from_message_id, to_message_id, new_messages)

    def replace_messages_by_meta_atomic(self, meta_key, new_messages, stop_when_key_not_found=True, *, meta_value=None,
                                        insert_at=None):
        return self._manager.kernel_replace_messages_by_meta_atomic(self._id, meta_key, new_messages,
                                                                    stop_when_key_not_found, meta_value=meta_value,
                                                                    insert_at=insert_at)

    def replace_messages_by_indexes_atomic(self, start_index, count, new_messages):
        return self._manager.kernel_replace_messages_by_indexes_atomic(self._id, start_index, count, new_messages)

    def create_tool_activity_atomic(self, params):
        """Инструментальная активность с этой активностью как эмиттером."""
        return self._manager.kernel_create_tool_activity_atomic(self._id, params)

    def create_tool_room_atomic(self, params, isolation=ISOLATION_LOCAL, meta=()):
        """Комната с корнем-тулом программной дверью, эта активность — эмиттер (приложение к ТЗ 1.10 §4а)."""
        return self._manager.kernel_create_tool_room_atomic(self._id, params, isolation, meta)

    def create_agent_room_atomic(self, params, isolation=ISOLATION_LOCAL, meta=()):
        """Комната с корнем-агентом программной дверью, эта активность — эмиттер."""
        return self._manager.kernel_create_agent_room_atomic(self._id, params, isolation, meta)

    def delete_atomic(self):
        """Рубить с плеча (императив `020` §5); у корневой и комнаты — ошибка-указатель на снос комнаты."""
        return self._manager.kernel_delete_activity_atomic(self._id)

    async def delete_async(self, cancel=True):
        """Отменить работающее тело (или дождаться естественной смерти при `cancel=False`), затем удалить."""
        return await self._manager.kernel_delete_activity_async(self._id, cancel)

    def __repr__(self):
        return f'{type(self).__name__}({self._id.value})'


class AgentActivity(Activity):
    """Агентная: лента плюс мета; никакого собственного кода — её двигает модуль-интерпретатор извне."""

    __slots__ = ()
    ID_TYPE = AgentActivityId
    KIND = AGENT

    def _card(self):
        return AgentCard(self._id, self._room_id)

    def _info(self):
        return AgentActivityInfo(*self._info_fields())


class ToolActivity(Activity):
    """Инструментальная: вызов конкретного тула; тело исполняет обвязка менеджера тулов, не запись. Аргументы
    запуска — поле записи (источник для рестарта из снимка; первое сообщение — проекция); секретные — заглушкой."""

    __slots__ = ('_tool_name', '_tool_owner', '_arguments', '_launch_checked')
    ID_TYPE = ToolActivityId
    KIND = TOOL
    #: Комнату может породить не тул, а функция ядра — тогда имени тула у неё нет (приложение к ТЗ 1.10 §4а).
    TOOL_NAME_OPTIONAL = False

    def __init__(self, manager, identifier, emitter_id, room_id, created, feed, lineage, tool_name, tool_owner,
                 arguments=(), launch_checked=False):
        if (tool_name is None and not type(self).TOOL_NAME_OPTIONAL) or (
                tool_name is not None and (not isinstance(tool_name, str) or not tool_name)):
            raise ValueError('имя тула инструментальной активности — непустая строка')
        Activity.__init__(self, manager, identifier, emitter_id, room_id, created, feed, lineage)
        self._tool_name = tool_name
        self._tool_owner = tool_owner
        self._arguments = tuple(arguments)
        self._launch_checked = bool(launch_checked)

    @property
    def tool_name(self):
        return self._tool_name

    @property
    def tool_owner(self):
        return self._tool_owner

    @property
    def arguments(self):
        """Аргументы запуска `(имя, значение)`: строки и кортежи чанков; секретные значения — заглушкой."""
        return self._arguments

    @property
    def launch_checked(self):
        """Запуск сопровождала функция-проверка вызывающего (при восстановлении из снимка её надо вернуть)."""
        return self._launch_checked

    def _card(self):
        return ToolCard(self._id, self._room_id, self._tool_name)

    def _info(self):
        return ToolActivityInfo(*self._info_fields(), self._tool_name, self._tool_owner, self._arguments,
                                self._launch_checked)


class RoomActivity(ToolActivity):
    """Комната (абстрактная): инструментальная активность породившего её комнатного тула с корневой; лента — та же
    коллекция, что у корневой (арх 030 §1). Рождается сразу комнатой — вместе с корневой, одной атомарной операцией
    (приложение к ТЗ 1.10 §4а). Имя тула и владелец — породившего комнатного тула; комнату от программной двери
    породил не тул, и имени тула у неё нет (`None`). Аргументы — аргументы вызова комнатного тула (источник для
    повторной настройки корневой при восстановлении из снимка). Первого сообщения с аргументами у комнаты нет.
    Вид изоляции — типом наследника; создаёт только менеджер активностей."""

    __slots__ = ('_root_id',)
    ID_TYPE = RoomId
    KIND = ROOM
    ISOLATION = None
    TOOL_NAME_OPTIONAL = True

    def __init__(self, manager, identifier, emitter_id, parent_room_id, created, feed, lineage, tool_name, tool_owner,
                 arguments, launch_checked, root_id):
        if type(self).ISOLATION is None:
            raise TypeError(f'{type(self).__name__} абстрактна: создавай комнату конкретного режима изоляции')
        ToolActivity.__init__(self, manager, identifier, emitter_id, parent_room_id, created, feed, lineage,
                              tool_name, tool_owner, arguments, launch_checked)
        self._root_id = root_id

    def _card(self):
        return ToolCard(self._id, self._room_id, self._tool_name, True)

    @property
    def root_id(self):
        return self._root_id

    @property
    def isolation(self):
        return type(self).ISOLATION

    def _info(self):
        return RoomInfo(*self._info_fields(), self._tool_name, self._tool_owner, self._arguments, self._launch_checked,
                        self._root_id, type(self).ISOLATION, self.shell_state)

    @property
    def shell_state(self):
        """Состояние оболочки процессной комнаты (`SHELL_*`); у локальной комнаты оболочки нет — `None`."""
        return None

    def root_activity_atomic(self):
        """Живая корневая активность комнаты."""
        return self._manager.kernel_get_activity_atomic(self._root_id)

    def create_agent_activity_atomic(self, params):
        """Агентная активность в этой комнате (эмиттер — активность из контекста действия)."""
        return self._manager.kernel_create_agent_activity_atomic(self._id, params)

    def delete_room_long_atomic(self):
        return self._manager.kernel_delete_room_long_atomic(self._id)


class LocalRoomActivity(RoomActivity):
    """Комната в текущем процессе: тот же экземпляр ядра, лента общая с корневой физически (арх 030 §4.1)."""

    __slots__ = ()
    ISOLATION = ISOLATION_LOCAL


class RemoteRoomActivity(RoomActivity):
    """Абстрактная оболочка над дочерним процессом — такой же системой; её лента у родителя — зеркало ленты корневой
    ребёнка через stdio (арх 030 §4.2); транспорт — заход 1.14. Состояние оболочки (ТЗ 1.15 §1 п.28) меняют только
    атомарные операции менеджеров комнат и каналов — дверью менеджера активностей `kernel_set_room_shell_state_atomic`."""

    __slots__ = ('_shell_state',)

    def __init__(self, *args):
        RoomActivity.__init__(self, *args)
        self._shell_state = SHELL_ORDERED

    @property
    def shell_state(self):
        return self._shell_state


class RemoteProcessRoomActivity(RemoteRoomActivity):
    __slots__ = ()
    ISOLATION = ISOLATION_PROCESS


class RemoteContainerRoomActivity(RemoteRoomActivity):
    __slots__ = ()
    ISOLATION = ISOLATION_CONTAINER


#: Класс комнаты по режиму изоляции (арх 030 §4).
ROOM_CLASSES = {ISOLATION_LOCAL: LocalRoomActivity, ISOLATION_PROCESS: RemoteProcessRoomActivity,
                ISOLATION_CONTAINER: RemoteContainerRoomActivity}
