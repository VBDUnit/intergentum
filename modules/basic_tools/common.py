# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общая обвязка тел: своя активность, разбор аргументов (id, флаги, числа), горизонт комнаты, отметка `tool_state`
в собственной ленте и её поиск при рестарте, описания аргументов на двух языках."""
from kernel.entities.activity import AGENT, ROOM, TOOL, RoomActivity
from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import (AgentActivityId, Identifier, IdentifierError, MessageId, RoomId,
                                         ToolActivityId)
from kernel.entities.message import Message
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.tools import ToolArgument
from modules.basic_tools import state
from modules.basic_tools import texts

MODULE = 'basic_tools'
TOOL_STATE_KEY = 'tool_state'
OPERATOR_KEY = 'operator'
#: Прерывание тула чужим сообщением под слотом (канон v26.100): мета тулов ожидания и сигнал модуля распознавания в
#: собственной ленте тела — полулокальная метка `recognizer.interrupt` (пишет только он) и текст `/interrupt`.
INTERRUPT_ON_NEWER_KEY = 'interrupt_on_newer_message'
RECOGNIZER = 'recognizer'
RECOGNIZER_INTERRUPT_KEY = 'recognizer.interrupt'
INTERRUPT_WORD = '/interrupt'
ACTIVITY_KINDS = (AgentActivityId, ToolActivityId, RoomId)
TRUE_WORDS = ('true', 'yes', '1', 'да')
FALSE_WORDS = ('false', 'no', '0', 'нет')


def argument(name, ru, en, *, kind='text', optional=False):
    return ToolArgument(name, kind, {'ru': ru, 'en': en}, optional=optional)


def secret_argument(name, ru, en):
    """Секретный аргумент: распознаватель прячет значение в ленте до запуска (концепт «Секретные аргументы тулов»)."""
    return ToolArgument(name, 'text', {'ru': ru, 'en': en}, secret=True)


def me():
    """Своя инструментальная активность (живой объект ядра)."""
    return state.CTX.kernel_get_current_activity_atomic()


def parse_id(value, expected=ACTIVITY_KINDS):
    """Текст → идентификатор: `(id, None)` либо `(None, текст отказа)`."""
    try:
        return Identifier.parse(value if isinstance(value, str) else str(value), expected=expected), None
    except IdentifierError as error:
        return None, texts.refusal('bad_id', text=value, error=error)


def parse_message_id(value):
    return parse_id(value, (MessageId,))


def parse_flag(name, value, default):
    """`true`/`false` текстом → `(bool, None)` либо `(None, текст отказа)`."""
    if value is None:
        return default, None
    word = str(value).strip().casefold()
    if word in TRUE_WORDS:
        return True, None
    if word in FALSE_WORDS:
        return False, None
    return None, texts.refusal('bad_flag', name=name, value=value)


def parse_positive(name, value, default=None):
    """Число больше нуля текстом → `(число, None)` либо `(None, текст отказа)`; пусто — умолчание."""
    if value is None or str(value).strip() == '':
        return default, None
    try:
        number = float(str(value).strip())
    except ValueError:
        return None, texts.refusal('bad_number', name=name, value=value)
    if number <= 0 or number != number:
        return None, texts.refusal('bad_number', name=name, value=value)
    return int(number) if number == int(number) else number, None


def find(activity_id):
    """Живая активность по id либо `None`."""
    return state.CTX.kernel_find_activity_atomic(activity_id)


def in_my_room(me_activity, target):
    """Адресат в своей комнате: жилец комнаты или комната-ребёнок (её родитель — наша комната). Сама комната
    вызвавшего — не внутри (её лента — лента корневой, пишут в корневую)."""
    return target.room_id == me_activity.room_id and target.id != me_activity.room_id


def kind_of(activity):
    return ROOM if isinstance(activity, RoomActivity) else activity.kind


def is_agent(activity):
    return kind_of(activity) == AGENT


def is_tool_or_room(activity):
    return kind_of(activity) in (TOOL, ROOM)


def nearest_ancestor(cards, *, agents, tools, room_id=None, lookup=None):
    """Ближайший живой по родословной `cards` (снизу вверх), подходящий по флагам; `room_id` — только из этой комнаты;
    `None` — нет."""
    for card in reversed(cards):
        ancestor = find(card.activity_id) if lookup is None else lookup(card)
        if ancestor is None or (room_id is not None and ancestor.room_id != room_id):
            continue
        if (agents and is_agent(ancestor)) or (tools and is_tool_or_room(ancestor)):
            return ancestor
    return None


def mark(me_activity, text):
    """Сообщение-отметка состояния тула для собственной ленты (`tool_state=true`, полулокально, владелец — модуль)."""
    message = Message((TextChunk(text),), author=me_activity.id)
    message.meta.set(AREA_SEMILOCAL, TOOL_STATE_KEY, True)
    return message


def own_marks(me_activity):
    """Отметки `tool_state` модуля в собственной ленте (снимками), в порядке ленты; чужой владелец записи не в счёт."""
    out = []
    for snapshot in me_activity.feed.snapshot_non_atomic().messages:
        for key, value in snapshot.meta:
            if key.name == TOOL_STATE_KEY and key.area == AREA_SEMILOCAL and key.owner == MODULE and value is True:
                out.append(snapshot)
                break
    return out


def message_text(message):
    """Текст сообщения (живого или снимка): текстовые чанки склеены."""
    chunks = message.chunks if hasattr(message, 'generation') else message.chunks_non_atomic()
    return ''.join(chunk.text for chunk in chunks if hasattr(chunk, 'text'))


def is_interrupt(message):
    """Сигнал «прервись» модуля распознавания: его полулокальная метка и текст `/interrupt`; без метки — не сигнал."""
    marked = any(key.name == RECOGNIZER_INTERRUPT_KEY and key.area == AREA_SEMILOCAL and key.owner == RECOGNIZER
                 and value is True for key, value in message.meta.pairs())
    return marked and message_text(message).strip() == INTERRUPT_WORD


def name_of(activity):
    """Имя активности для текста: id, вид, имя тула."""
    kind = kind_of(activity)
    if kind == AGENT:
        return f'{activity.id.value} ({kind})'
    return f'{activity.id.value} ({kind} {activity.tool_name})' if activity.tool_name else f'{activity.id.value} ({kind})'
