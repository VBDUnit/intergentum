# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модель менеджера тулов (арх 044 §2; приложение к ТЗ 1.10 §1): неизменяемая регистрация `Tool`, аргумент
`ToolArgument`, дескриптор изменений `ToolChanges`, снимки наружу (`ToolInfo`, `GroupInfo`, `RunningTool`,
`SimpleToolRegistration`), нагрузки смысловых событий."""
import dataclasses
import datetime
import types

from kernel.entities.identifiers import Identifier
from kernel.events import SCOPE_OUTSIDE_LOCK, SCOPE_UNDER_LOCK, EventPayload, declare_event_kind
from kernel.language import pick_text
from sync.atomic import Atomic

TEXT = 'text'
CHUNKS = 'chunks'
ARGUMENT_KINDS = (TEXT, CHUNKS)
#: Опциональный тул без группы получает эту группу при регистрации (концепт 044).
ADDITIONAL_TOOLS_GROUP = 'additional_tools'
ADDITIONAL_TOOLS_DESCRIPTION = {'ru': 'дополнительные скрытые тулы разной функциональности',
                                'en': 'additional hidden tools of various functionality'}
#: Зарезервированные имена аргументов (арх 044 §2.1): ключ имени тула во всех колеях вызова.
RESERVED_ARGUMENT_NAMES = frozenset(('tool',))
#: Потолок таймаута жизни: [0, 2⁶⁴), кламп везде (арх 044 §7б).
MAX_TIMEOUT = 2 ** 64 - 1
#: Потолок длины имени тула и алиаса (арх 044 §2, v26.55): пересечение лимитов провайдеров инференса — OpenAI 64,
#: Anthropic и Gemini 128; адаптеры инференса имена не переименовывают, поэтому потолок держит регистрация.
MAX_TOOL_NAME_LENGTH = 64

#: Исходы завершения исполнения (нагрузка события «завершила исполнение»).
OUTCOME_RESULT = 'result'
OUTCOME_VOID = 'void'
OUTCOME_ERROR = 'error'
OUTCOME_STOPPED = 'stopped'
#: Причины остановки задачи-обвязки (приложение к ТЗ 1.10 §9).
STOP_DELETED = 'deleted'
STOP_CANCELLED = 'cancelled'
STOP_TIMEOUT = 'timeout'
STOP_UNLOADED = 'unloaded'
STOP_SHUTDOWN = 'shutdown'
#: Стадии записи исполнения (арх 020 §3).
STAGE_WAITING_LOOP = 'waiting_loop'
#: Тул родился на паузе мира: запуск тела модуля (и функции-проверки) ждёт снятия (ТЗ 1.15з §2.4; вердикт 3).
STAGE_WAITING_RESUME = 'waiting_resume'
STAGE_CHECKING = 'checking'
STAGE_RUNNING = 'running'
STAGE_FINISHING = 'finishing'

#: Смысловые события (каталог событий, строка 11; приложение к ТЗ 1.10 §9): под замком — выпускает атомарная
#: операция финала обвязки.
TOOL_FINISHED = declare_event_kind('tool_activity_finished_atomic', SCOPE_UNDER_LOCK,
                                   'инструментальная активность завершила исполнение (активность цела, лента финальна)')
TOOL_BODY_FINISHED_AFTER_DELETE = declare_event_kind(
    'tool_body_finished_after_delete_atomic', SCOPE_UNDER_LOCK,
    'тело тула завершилось после того, как его активность была удалена (снос снаружи)')


TOOL_EXECUTION_ENDED = declare_event_kind(
    'tool_execution_ended_non_atomic', SCOPE_OUTSIDE_LOCK,
    'задача исполнения закончилась, в том числе после замещения активности снимком')


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ExecutionEndedPayload(EventPayload):
    activity_id: Identifier
    execution_number: int


class ExecutionLifetime:
    """Локальное время жизни тела. Идентификатор активности может пережить несколько таких тел."""

    __slots__ = ('_activity_id', '_number', '_ended')
    _numbers = Atomic(1)

    def __init__(self, activity_id):
        self._activity_id = activity_id
        self._number = self._numbers.increment()
        self._ended = Atomic(False)

    @property
    def activity_id(self):
        return self._activity_id

    @property
    def number(self):
        return self._number

    @property
    def ended(self):
        return self._ended.get()


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ToolFinishedPayload(EventPayload):
    """Нагрузка событий завершения: идентификатор, тул, комната, исход, причина остановки, текст ошибки и её код —
    у штатного отказа тела (`ToolFailedError`) код модуля «модуль.событие», у прочих исходов `None`."""

    activity_id: Identifier | None = None
    tool_name: str = ''
    room_id: Identifier | None = None
    outcome: str = ''
    stop_reason: str | None = None
    error_text: str | None = None
    error_code: str | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class ToolArgument:
    """Аргумент тула: имя, вид (`text` | `chunks`), описание (словарь языков), опциональность, секретность,
    умолчание (ТЗ `TZ_kernel_settings_live` К2): строка — только у необязательного текстового несекретного аргумента;
    не передан при вызове — ядро подставляет его в запись активности, первое сообщение и тело. `None` — умолчания нет
    (не передан — тело аргумента не получает). Модуль берёт значение из своих настроек и кладёт в регистрацию; сменить
    на ходу — `kernel_update_tool_atomic`."""

    name: str
    kind: str = TEXT
    description: dict | None = None         # словарь языков
    optional: bool = False
    secret: bool = False
    default: str | None = None


# --- декларация корня комнатного тула (приложение к ТЗ 1.10 §4а, третий круг) ---

class RoomRootCreateParameters:
    """База деклараций корня комнатного тула: как из аргументов вызова рождается корневая. Абстрактна — регистрация
    принимает только наследников; конструкторы наследников — место для гейтов и будущих параметров."""

    __slots__ = ()


@dataclasses.dataclass(frozen=True, slots=True)
class RoomToolRootCreateParameters(RoomRootCreateParameters):
    """Корень — тул: корневая строится из нагрузки тула высшего порядка (съеденный распознавателем следующий вызов
    под аргументом `tool`); `wraps_next_call` у такого тула ставит ядро. `isolation_argument` — имя текстового
    аргумента с режимом изоляции комнаты. Флаги `allow_*` — в каких режимах комнату можно запускать (ТЗ 1.14 §1
    п.10): хотя бы один; режим не указан при вызове — первый разрешённый (`local` → `process` → `container`)."""

    isolation_argument: str | None = None
    allow_local: bool = True
    allow_process: bool = False
    allow_container: bool = False


@dataclasses.dataclass(frozen=True, slots=True)
class RoomAgentRootCreateParameters(RoomRootCreateParameters):
    """Корень — агент: `configure(agent, **аргументы_вызова) -> bool` — синхронная функция уровня модуля без
    замыканий, которую ядро зовёт под своим замком сразу после создания пустой корневой (внутри той же атомарной
    операции, от имени модуля-регистратора): она сама кладёт сообщения и мету корневой обычными операциями и
    возвращает `True`; `False`, исключение или удаление корневой — комната завершается с ошибкой. Единственный
    случай кода комнатного тула — и третий случай чужого кода под замком ядра (правила синхронных обработчиков)."""

    configure: object
    isolation_argument: str | None = None
    allow_local: bool = True
    allow_process: bool = False
    allow_container: bool = False


@dataclasses.dataclass(frozen=True, slots=True)
class Tool:
    """Регистрация тула — неизменяема; изменение тула — подмена записи (приложение к ТЗ 1.10 §2). У комнатного тула
    (`room_root` задан) тела нет: тело комнаты — ядерный ждун, флаг внешнего взаимодействия всегда ложь."""

    name: str
    aliases: tuple
    description: types.MappingProxyType
    group: str | None
    visible: bool
    required: bool
    external: bool
    meta: tuple
    arguments: tuple
    body: object
    wraps_next_call: bool
    default_timeout: int
    timeout_text: types.MappingProxyType | None
    owner: str
    room_root: object = None
    #: Тул сам соблюдает паузу мира (арх 044 §7г; решение владельца 30.10): ядро не задерживает старт его тела на
    #: паузе — ни при рождении, ни при воскрешении. Только по перечню `APPENDIX_pause_aware_tools.md`.
    pause_aware: bool = False
    help: object = dataclasses.field(default=None, repr=False, compare=False)

    @property
    def is_room_tool(self):
        return self.room_root is not None

    @property
    def secret_names(self):
        return frozenset(argument.name for argument in self.arguments if argument.secret)

    def argument(self, name):
        for argument in self.arguments:
            if argument.name == name:
                return argument
        return None


class _Absent:
    __slots__ = ()

    def __repr__(self):
        return 'ABSENT'


#: «Поле не меняется» в дескрипторе изменений (отличимо от `None`, который бывает значением: группа).
ABSENT = _Absent()


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ToolChanges:
    """Что меняется у тула (арх 044 §6): всё, кроме имени, алиасов и флага внешнего взаимодействия."""

    name: object = ABSENT
    aliases: object = ABSENT
    external: object = ABSENT
    description: object = ABSENT
    arguments: object = ABSENT
    meta: object = ABSENT
    group: object = ABSENT
    visible: object = ABSENT
    required: object = ABSENT
    wraps_next_call: object = ABSENT
    default_timeout: object = ABSENT
    timeout_text: object = ABSENT


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class RoomToolChanges(ToolChanges):
    """Изменения комнатного тула: всё, что у обычного, плюс декларация корня того же вида; принимается только
    комнатным тулом."""

    root: object = ABSENT


def describe(descriptions, language, system_language):
    """Текст описания на языке: нет языка — язык системы, нет и его — английский, нет и его — первый
    (цепочка `kernel.language.pick_text`); `system_language` — функция, ядро отдаёт актуальный."""
    return pick_text(descriptions, language, system_language() if system_language is not None else None)


@dataclasses.dataclass(frozen=True, slots=True)
class ToolInfo:
    """Дескриптор тула наружу: всё, кроме тела; снимок по природе."""

    name: str
    aliases: tuple
    description: dict
    group: str | None
    visible: bool
    required: bool
    external: bool
    meta: tuple
    arguments: tuple
    wraps_next_call: bool
    default_timeout: int
    effective_timeout: int
    timeout_text: dict | None
    owner: str
    pause_aware: bool = False
    _language: object = dataclasses.field(default=None, repr=False, compare=False)

    help: object = dataclasses.field(default=None, repr=False, compare=False, kw_only=True)
    enabled: bool = dataclasses.field(default=True, kw_only=True)

    def describe(self, language=None):
        return describe(self.description, language, self._language)

    def description_body(self, language=None, *, node=None, argument=None):
        """Выбрать зарегистрированную часть справки. Подстановки здесь не выполняются."""
        if node is None:
            node = self.help.root
        elif node is not self.help.root and self.help.trace(node.address)[0][-1] is not node:
            from kernel.render import TextRenderError
            raise TextRenderError(f'{self.name}: узел другой регистрации')
        bank = node.bodies if argument is None else self.help.fields[argument]
        return describe(bank, language, self._language)

    def describe_argument(self, name, language=None):
        argument = next((item for item in self.arguments if item.name == name), None)
        if argument is None:
            raise KeyError(f'у тула «{self.name}» нет аргумента «{name}»')
        return describe(argument.description, language, self._language)


@dataclasses.dataclass(frozen=True, slots=True)
class RoomToolInfo(ToolInfo):
    """Дескриптор комнатного тула: как у тула плюс декларация корня (у корня-агента — с функцией настройки);
    `external` всегда ложь."""

    root: object = None


@dataclasses.dataclass(frozen=True, slots=True)
class GroupInfo:
    """Данные группы для каталога распознавателя: имя, описание (у `additional_tools`), тулы по обязательности."""

    name: str
    description: dict | None
    optional_tools: tuple
    required_tools: tuple


@dataclasses.dataclass(frozen=True, slots=True)
class RunningTool:
    """Снимок записи реестра исполнений (арх 020 §3)."""

    activity_id: Identifier
    tool_name: str
    owner: str
    room_id: Identifier | None
    started: datetime.datetime | None       # с поясом; `None`, пока тело не стартовало
    stage: str
    stop_reason: str | None
    timeout: int                            # секунды; 0 — таймаута нет
    elapsed_ticks: int                      # такты тикера `tools_timeout_tick` (арх 044 §7б), не секунды


@dataclasses.dataclass(frozen=True, slots=True)
class SimpleToolRegistration:
    """Итог упрощённой регистрации: дескриптор тула и имя приватного акта (`None` у внутреннего тула)."""

    tool: ToolInfo
    act_name: str | None


def allowed_isolations(root):
    """Разрешённые режимы декларации корня комнатного тула по порядку выбора (ТЗ 1.14 §1 п.10)."""
    from kernel.entities.activity import ISOLATION_CONTAINER, ISOLATION_LOCAL, ISOLATION_PROCESS
    return tuple(mode for mode, allowed in ((ISOLATION_LOCAL, root.allow_local), (ISOLATION_PROCESS, root.allow_process),
                                            (ISOLATION_CONTAINER, root.allow_container)) if allowed)
