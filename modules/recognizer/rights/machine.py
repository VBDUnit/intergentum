# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Машина прав (ТЗ 2.3 §2.9, арх модуля §5 п.2–4) — одна функция для вызова, каталога, публичных функций и утверждений.

Сообщение-право опознаётся метой `type=tool`; под замком разбирается только шапка — имя тула и признак запрета
(`tool`, `deny` — ключи верхнего уровня строгого YAML), без деревьев. Порядок решения: снимок всех прав по родословной
одним восходящим поиском → отбор по имени (имя или алиас права резолвится в тул) → запрет где угодно — отказ → сильное
в своей ленте — можно → только слабое (мета `extended_tool`): у тула `only_direct_resolution` — отказ, иначе сильное
по родословной — можно, нет — отказ. Исключений нет: тулы каталога — под теми же правилами (вердикт Р16).

Какими правами проверяются аргументы (решение владельца 05.11–06.11: ограничения предков — только для слабых прав):
при своём сильном — только правами своей ленты; при одном слабом — своими и лент выше до ближайшей ленты с сильным
правом на тул включительно. Этот набор — `Verdict.rights`: по нему же триада, копии прав у обёрток, ссылки для
восстановления из снимка и публичные функции.

Запрет-маска `tool: "*"` + `deny: true` (решение владельца 30.10, «Заблокировать все права» модуля ролей) — запрет
всех тулов: где угодно по родословной он сильнее любого права, как обычный запрет. Право на `*` без запрета ничего не
даёт — маска бывает только у запрета."""
import dataclasses

from kernel.entities.chunks import TextChunk
from kernel.entities.predicates import COND_EQUALS, MessagePredicate, SearchOptions
from modules.recognizer.launch.common import EXTENDED_KEY, ONLY_DIRECT_KEY, TYPE_KEY, TYPE_TOOL, snapshot_meta

ALLOWED = 'allowed'
DENIED = 'denied'                                   # запрет на тул где угодно по родословной
NO_RIGHT = 'no_right'                               # в своей ленте права на тул нет
ONLY_DIRECT = 'only_direct'                         # только слабое право, а тулу нужно прямое сильное
NO_STRONG = 'no_strong'                             # только слабое право, сильного по родословной нет

HEADER_TOOL = 'tool'
#: Имя в шапке запрета — «все тулы».
ALL_TOOLS = '*'
HEADER_DENY = 'deny'
_TRUE = frozenset(('true', 'yes', 'on'))


@dataclasses.dataclass(frozen=True)
class Right:
    """Сообщение-право из снимка: чья лента, сообщение (снимок), имя тула из шапки как написано, запрет, слабое,
    в своей ли ленте."""
    activity_id: object
    message: object
    tool: str
    deny: bool
    extended: bool
    own: bool


@dataclasses.dataclass(frozen=True)
class Verdict:
    """Решение по тулу: `ALLOWED` или причина отказа; права снимка на этот тул, которыми проверяются аргументы (у
    отказа — все права на тул по родословной)."""
    reason: str
    rights: tuple

    @property
    def allowed(self):
        return self.reason == ALLOWED


def snapshot(ctx, activity_id, *, world=None):
    """Когерентные снимки всех сообщений-прав по родословной (своя лента первой, ближние раньше)."""
    collect = ctx.kernel_collect_messages_ascending_atomic if world is None else world.collect_messages
    found = collect(
        activity_id, MessagePredicate(meta_key=TYPE_KEY, meta_condition=COND_EQUALS, meta_value=TYPE_TOOL),
        SearchOptions(backwards=True, snapshot=True))
    return from_messages(found, activity_id)


def from_messages(found, activity_id):
    """Тот же разбор заголовков для снимка мира и пока не установленной партии прав."""
    out = []
    for owner, message in found:
        header = parse_header(text_of(message))
        if header is None:
            continue                                     # шапки нет — не право (битое сообщение не даёт и не запрещает)
        tool, deny = header
        meta = snapshot_meta(message)
        out.append(Right(owner, message, tool, deny, meta.get(EXTENDED_KEY) is True, owner == activity_id))
    return tuple(out)


def parse_header(text):
    """Шапка права: ключи верхнего уровня `tool` и `deny` → `(имя, запрет)` или `None`, если имени нет."""
    tool = None
    deny = False
    for line in text.split('\n'):
        if not line or line[0] in ' \t#-':
            continue
        key, colon, value = line.partition(':')
        if not colon:
            continue
        value = value.split(' #', 1)[0].strip().strip('"\'')
        key = key.strip()
        if key == HEADER_TOOL and value:
            tool = value
        elif key == HEADER_DENY:
            deny = value.lower() in _TRUE
    return (tool, deny) if tool else None


def decide(ctx, tool, rights, aliases, *, world=None):
    """Решение по туле `tool` (сведения ядра) над снимком `rights`."""
    find = ctx.kernel_find_tool_atomic if world is None else world.find_tool
    mine = tuple(right for right in rights if _names(find, right.tool, aliases) == tool.name)
    blocked = tuple(right for right in rights if right.deny and right.tool == ALL_TOOLS)
    if blocked or any(right.deny for right in mine):
        return Verdict(DENIED, mine + blocked)
    allows = [right for right in mine if not right.deny]
    if any(right.own and not right.extended for right in allows):
        return Verdict(ALLOWED, tuple(right for right in mine if right.own))
    if not any(right.own for right in allows):
        return Verdict(NO_RIGHT, mine)
    if dict(tool.meta).get(ONLY_DIRECT_KEY) is True:
        return Verdict(ONLY_DIRECT, mine)
    if any(not right.extended for right in allows):
        return Verdict(ALLOWED, _up_to_strong(mine))
    return Verdict(NO_STRONG, mine)


def _up_to_strong(rights):
    """Права слабого пути: лента за лентой от своей вверх — до ближайшей ленты с сильным правом на тул включительно
    (снимок идёт лентами подряд, своя первой); ленты выше в проверку не входят."""
    strong = next(right.activity_id for right in rights if not right.extended)
    out = []
    for right in rights:
        if out and out[-1].activity_id == strong and right.activity_id != strong:
            break
        out.append(right)
    return tuple(out)


def accessible(ctx, rights, aliases):
    """Тулы, доступные по снимку (кандидаты нечёткого сопоставления, каталог): сведения ядра по имени."""
    out = {}
    for right in rights:
        name = _names(ctx.kernel_find_tool_atomic, right.tool, aliases)
        if name is None or name in out:
            continue
        found = ctx.kernel_find_tool_atomic(name, False)
        if found is not None and decide(ctx, found[0], rights, aliases).allowed:
            out[name] = found[0]
    return tuple(out[name] for name in sorted(out))


def _names(find, written, aliases):
    found = find(written, aliases)
    return found[0].name if found is not None else None


def text_of(message):
    """Текст снимка сообщения-права: текстовые чанки подряд."""
    return ''.join(chunk.text for chunk in message.chunks if isinstance(chunk, TextChunk))
