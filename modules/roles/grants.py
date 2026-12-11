# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Grant-API — базовый слой прав (арх модуля §8; решения архитектора 27.10).

Право — сообщение-право в ленте активности (`type=tool`); Grant-API — единственная дверь, через которую права пишутся,
правятся и снимаются. В одной ленте на один тул бывают разные права — из роли, доп-роли, навыка, вольные: право
адресуется парой «тул + метки». Метки (`markers`) — пары «ключ меты, значение» на сообщении-праве, полулокальные ключи
модуля ролей (пишет только модуль: агент и чужой модуль их не подделают); вольное право — без меток.

Служебные ключи пишет только сам слой, через `markers` их не задать: `type`, `extended_tool` (сила — аргументом
`extended`), `grant_edited_by` (история правок: дописывается, не перезаписывается), `role` и ключи модуля `roles.*`,
`compress.disable`, `no_forward`. `role_filepath` в метках — только путь текущей роли активности: пачка навыка умирает
со сменой роли, подделать ролевую пачку нельзя. Права ролевой пачки (у них `role`) правит только установка роли: прочим
— только чтение.

Разбор права — у распознавателя (`recognizer_parse_right`, процедура 060): формат права — его приложение. Запись —
вне лока сборка текста (описания тулов — `build/assemble.py`, тот же код, что у ролей), финал — одна атомарная
операция ядра: вставка «сравнить и вставить» по поколению ленты или замена содержимого «сравнить и заменить» по
поколению сообщения — конкурент между чтением и записью даёт повтор, а не смесь."""
import dataclasses

from kernel.activities.model import REPLACE_ALL
from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import Identifier, IdentifierError
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.modules import FUNCTION_NON_ATOMIC
from kernel.notifications import SEVERITY_WARNING
from modules.roles import install, rolefile, state
from modules.roles.build import assemble, rights

MODULE = 'roles'
RECOGNIZER = 'recognizer'
PARSE_RIGHT = 'recognizer_parse_right'
TYPE_KEY = 'type'
EXTENDED_KEY = 'extended_tool'
EDITED_BY_KEY = 'grant_edited_by'
ROLE_KEY = install.KEY_NAME
ROLE_PATH_KEY = install.KEY_PATH
#: Служебные ключи сообщения-права: их пишет только слой (решение архитектора 27.10).
SERVICE_KEYS = frozenset((TYPE_KEY, EXTENDED_KEY, EDITED_BY_KEY, ROLE_KEY, 'compress.disable', 'no_forward'))
SERVICE_PREFIX = 'roles.'
MODES = ('add', 'replace', 'upsert')
#: Повторов «сравнить и записать» при конкуренте: каждый — новый снимок; дальше — честный отказ.
CAS_ATTEMPTS = 9
DUPLICATE = 'roles.duplicate_tool_right'
#: Метка пачки навыка (её ставит модуль навыков) — источник права в предупреждении о повторе.
SKILL_MARKER = 'skill_name'
SKILL_PACK = 'roles.skill_grant_pack'
#: Метка «второе право на тул — задуманное сужение» (канон 120, v26.178): такое право в повторы не идёт.
NARROWING_MARKER = 'grant_intended_narrowing'
FREE = 'free'


@dataclasses.dataclass(frozen=True)
class ToolGrant:
    """Право как есть: тул, запрет, сила, проза тула, ограничения аргументов (`{имя: {constraint, uses,
    description}}` — текст дерева как в праве), метки, носитель, из ролевой ли пачки, история правок."""
    tool: str
    deny: bool
    extended: bool
    description: str
    arguments: dict
    markers: dict
    message_id: object
    from_role: bool
    edited_by: tuple


class GrantError(ValueError):
    """Запись права не принята: причина словами."""


# --- разбор ---

def _activity_id(value):
    if isinstance(value, Identifier):
        return value
    try:
        return Identifier.parse(value)
    except IdentifierError as error:
        raise GrantError(f'активность «{value}»: {error}') from None


def recognizer_function(ctx, name, function_class):
    """Публичная функция распознавателя по процедуре 060: загружен ли, есть ли функция, тот ли класс — её имя."""
    if not ctx.kernel_module_exists_atomic(RECOGNIZER):
        raise GrantError('модуль распознавания вызовов тулов не загружен: права разбирать и проверять некому')
    functions = {item.name: item for item in ctx.kernel_get_module_public_functions_atomic(RECOGNIZER)}
    function = functions.get(name)
    if function is None or function.function_class != function_class:
        raise GrantError(f'у распознавателя нет {name} нужного класса')
    return name


def _parser(ctx):
    """Разбор права у распознавателя (`recognizer_parse_right`)."""
    name = recognizer_function(ctx, PARSE_RIGHT, FUNCTION_NON_ATOMIC)
    return lambda message: ctx.kernel_call_module_function_non_atomic(RECOGNIZER, name, message)


def _own_pairs(message):
    """Полулокальные пары модуля ролей на сообщении."""
    return {key.name: value for key, value in message.meta.pairs()
            if key.area == AREA_SEMILOCAL and key.owner == MODULE}


def _is_service(key):
    return key in SERVICE_KEYS or key.startswith(SERVICE_PREFIX)


def _markers_of(message):
    return {key: value for key, value in _own_pairs(message).items() if not _is_service(key)}


def _grant(message_id, message, parsed):
    own = _own_pairs(message)
    arguments = {name: dict(spec, description=parsed['arguments'].get(name, ''))
                 for name, spec in parsed.get('constraints', {}).items()}
    edited = own.get(EDITED_BY_KEY) or ()
    return ToolGrant(parsed['tool'], parsed['deny'], parsed['extended'], parsed['description'], arguments,
                     _markers_of(message), message_id, ROLE_KEY in own, tuple(edited))


def _rights(ctx, activity_id):
    """Права ленты: `(id сообщения, сообщение, разбор)` по порядку ленты; не разобралось — не право."""
    parse = _parser(ctx)
    out = []
    for message_id, message in ctx.kernel_find_messages_atomic(activity_id, TYPE_KEY, assemble.TYPE_TOOL, False):
        parsed = parse(message)
        if parsed is not None:
            out.append((message_id, message, parsed))
    return out


def _find(ctx, activity_id, tool_name, markers):
    tool = tool_name.casefold()
    for message_id, message, parsed in _rights(ctx, activity_id):
        if parsed['tool'].casefold() == tool and _markers_of(message) == markers:
            return message_id, message, parsed
    return None


def _check_markers(ctx, activity_id, markers):
    """Метки вызывающего → словарь; служебный ключ или чужой путь роли — `GrantError`."""
    if markers is None:
        return {}
    pairs = dict(markers)
    for key in pairs:
        if not isinstance(key, str) or not key:
            raise GrantError(f'ключ метки — непустая строка, получено {key!r}')
        if _is_service(key):
            raise GrantError(f'метка «{key}» — служебная: её пишет только Grant-API')
    if ROLE_PATH_KEY in pairs:
        current = install.current(ctx, activity_id)
        # Путь текущей роли либо пустая строка (арх ролей §8, v26.122): пачка с пустым путём ролью не опознаётся и
        # уходит с первой установкой или снятием роли.
        if pairs[ROLE_PATH_KEY] != '' and (current is None or pairs[ROLE_PATH_KEY] != current[1]):
            raise GrantError(f'метка «{ROLE_PATH_KEY}» — только путь текущей роли активности или пустая строка '
                             f'({current[1] if current else "роли нет"}), получено «{pairs[ROLE_PATH_KEY]}»')
    return pairs


def _caller():
    """Модуль, от чьего имени правят: ближайший кадр не модуля ролей."""
    for frame in reversed(state.CTX.kernel_get_action_context_atomic()):
        if frame.module is not None and frame.module != MODULE:
            return frame.module
    return MODULE


# --- чтение ---

def get_tool_grant(activity_id, tool_name, markers=()):
    """Право на тул ровно с этими метками (служебные не считаются) или `None`."""
    ctx = state.CTX
    target = _activity_id(activity_id)
    found = _find(ctx, target, tool_name, _check_labels(markers))
    return _grant(*found) if found is not None else None


def get_tool_grants_list(activity_id):
    """Все права ленты по порядку, у каждого — метки."""
    ctx = state.CTX
    return tuple(_grant(*item) for item in _rights(ctx, _activity_id(activity_id)))


def _check_labels(markers):
    """Метки для чтения: только форма (чтение ничего не подделает)."""
    if markers is None:
        return {}
    pairs = dict(markers)
    if not all(isinstance(key, str) and key for key in pairs):
        raise GrantError('ключ метки — непустая строка')
    return pairs


# --- запись ---

async def _text_async(ctx, tool_name, grant_spec, extended):
    """Текст сообщения-права: запрет — шапкой, право — тем же сборщиком, что у ролей (описания тулов)."""
    if not isinstance(grant_spec, dict):
        raise GrantError('право — отображение в формате секции tools: файла роли (или {tool, deny: true})')
    spec = dict(grant_spec)
    tool = spec.get('tool', tool_name)
    if not isinstance(tool, str) or tool.casefold() != tool_name.casefold():
        raise GrantError(f'право на тул «{tool}», а адрес — «{tool_name}»')
    found = ctx.kernel_find_tool_atomic(tool_name, True)
    if found is None:
        raise GrantError(f'тула «{tool_name}» нет')
    if spec.pop('deny', False) is True:
        if set(spec) - {'tool'}:
            raise GrantError('у запрета нет ничего, кроме tool и deny')
        return f'tool: {found[0].name}\ndeny: true\n'
    spec['tool'] = found[0].name
    try:
        right = rolefile.check_right(ctx, spec, 0)
    except rolefile.RoleFileError as error:
        raise GrantError(str(error)) from None
    built = await assemble.extra_rights_async(ctx, [right], strong=not extended, source='grant_api')
    if built.unknown:
        raise GrantError(f'тула «{tool_name}» нет')
    return ''.join(chunk.text for chunk in built.messages[0].chunks_non_atomic() if hasattr(chunk, 'text'))


def _message(text, extended, markers, edited_by):
    message = Message((TextChunk(text),))
    labels = [(TYPE_KEY, assemble.TYPE_TOOL), ('compress.disable', 1), ('no_forward', True)]
    if extended:
        labels.append((EXTENDED_KEY, True))
    message.meta.set_many(AREA_GLOBAL, labels)
    message.meta.set_many(AREA_SEMILOCAL, list(markers.items()) + [(EDITED_BY_KEY, list(edited_by))])
    return message


def _insert_index(ctx, activity_id):
    """Позиция нового права — после прав и роли в начале ленты (снимок ленты и его поколение)."""
    snapshot = ctx.kernel_get_feed_snapshot_non_atomic(activity_id)
    index = 0
    for message in snapshot.messages:
        meta = {key.name: value for key, value in message.meta}
        if meta.get(TYPE_KEY) != assemble.TYPE_TOOL and ROLE_PATH_KEY not in meta:
            break
        index += 1
    return snapshot.generation, index


async def set_tool_grant(activity_id, tool_name, grant_spec, mode, extended=False, markers=()):
    """Записать право с этими метками: `add` — не было → вставить, было → отказ; `replace` — было → правка чанков
    того же сообщения, не было → отказ; `upsert` — одно из двух. Вернуть id сообщения-права."""
    ctx = state.CTX
    if mode not in MODES:
        raise GrantError(f'режим — один из {", ".join(MODES)}, получено «{mode}»')
    if not isinstance(tool_name, str) or not tool_name:
        raise GrantError('имя тула — непустая строка')
    target = _activity_id(activity_id)
    pairs = _check_markers(ctx, target, markers)
    text = await _text_async(ctx, tool_name, grant_spec, bool(extended))
    editor = _caller()
    for _attempt in range(CAS_ATTEMPTS):
        found = _find(ctx, target, tool_name, pairs)
        if found is None:
            if mode == 'replace':
                raise GrantError(f'права на «{tool_name}» с метками {pairs} нет — заменять нечего')
            generation, index = _insert_index(ctx, target)
            outcome = ctx.kernel_cas_insert_message_at_atomic(generation, target, index,
                                                              _message(text, bool(extended), pairs, (editor,)))
        else:
            if mode == 'add':
                raise GrantError(f'право на «{tool_name}» с метками {pairs} уже есть — add не пишет второе')
            message_id, message, _parsed = found
            if ROLE_KEY in _own_pairs(message):
                raise GrantError(f'право на «{tool_name}» — из ролевой пачки: его правит только установка роли')
            history = tuple(_own_pairs(message).get(EDITED_BY_KEY) or ()) + (editor,)
            outcome = ctx.kernel_cas_replace_message_content_atomic(
                message.generation_atomic(), target, message_id, _message(text, bool(extended), pairs, history),
                REPLACE_ALL)
        if outcome.applied:
            warn_duplicates(ctx, target)
            return outcome.result if found is None else found[0]
    raise GrantError(f'право на «{tool_name}»: лента менялась все {CAS_ATTEMPTS} попыток подряд — запись не легла')


async def replace_skill_grants(activity_id, skill_name, tools, deny, expected_generation):
    """Заменить декларацию навыка одной записью при неизменном поколении ленты."""
    ctx = state.CTX
    if _caller() != 'skills' or not isinstance(skill_name, str) or not skill_name:
        raise GrantError('only skills can replace a named skill grant pack')
    target = _activity_id(activity_id)
    generation, index = _insert_index(ctx, target)
    if generation != expected_generation:
        raise GrantError('the recipient feed changed while preparing the skill; load it again')
    problems = rights.problems(ctx, tools, deny)
    if problems:
        raise GrantError('\n'.join(problems))
    current = install.current(ctx, target)
    pairs = {SKILL_PACK: skill_name, SKILL_MARKER: skill_name, ROLE_PATH_KEY: current[1] if current else ''}
    messages = []
    for spec in (*tools, *({'tool': tool, 'deny': True} for tool in deny)):
        content = await _text_async(ctx, spec['tool'], spec, False)
        messages.append(_message(content, False, pairs, ('skills',)))
    outcome = ctx.kernel_cas_replace_messages_by_meta_atomic(
        generation, target, SKILL_PACK, messages, False, meta_value=skill_name, insert_at=index if messages else None)
    if not outcome.applied:
        raise GrantError('the recipient feed changed while preparing the skill; load it again')
    if messages:
        warn_duplicates(ctx, target)


def replace_role_pack(ctx, activity_id, messages):
    """Ролевая пачка — тем же слоем (установка роли лежит поверх Grant-API): одной атомарной операцией ядра заменить
    все сообщения с `role_filepath` по всей ленте набором (вместе с пачками навыков под этой ролью); не нашлось —
    положить набор в начало ленты; пустой набор — снять. Вернуть вынутые сообщения."""
    removed = ctx.kernel_replace_messages_by_meta_atomic(activity_id, ROLE_PATH_KEY, tuple(messages), False,
                                                         insert_at=0 if messages else None)
    if messages:
        warn_duplicates(ctx, activity_id)
    return removed


def _source(message):
    own = _own_pairs(message)
    if own.get(SKILL_MARKER):
        return f'skill {own[SKILL_MARKER]}'
    if own.get(ROLE_PATH_KEY):
        return f'role {own[ROLE_PATH_KEY]}'
    return FREE


def warn_duplicates(ctx, activity_id):
    """Повтор тула в ленте (канон v26.178): два права (не запреты) на один тул распознаватель пересекает
    по «И» — право молча сужается. Тул с двумя и более правами → WARNING `roles.duplicate_tool_right` с тулом и
    источниками (роль — путь файла, навык — имя, вольное — `free`), один раз на (активность, тул, набор источников).
    Только эта лента: пересечение с правами предков задумано каноном. Не считается только право с меткой
    `grant_intended_narrowing` — задуманное сужение (канон v26.178: её ставит модуль, который кладёт такое право; в стоке
    — модуль навыков на право навыка на `load_skill`); о тулах других модулей модуль ролей не знает."""
    sources = {}
    for _message_id, message, parsed in _rights(ctx, activity_id):
        if not parsed['deny'] and not _own_pairs(message).get(NARROWING_MARKER):
            sources.setdefault(parsed['tool'].casefold(), []).append(_source(message))
    for tool, found in sources.items():
        if len(found) < 2 or not state.WARNED.try_add((DUPLICATE, activity_id.value, tool, tuple(sorted(found))), True):
            continue
        ctx.kernel_notify_atomic(SEVERITY_WARNING, DUPLICATE, {
            'text': f'в ленте {activity_id.value} {len(found)} права на тул {tool} ({"; ".join(found)}): распознаватель '
                    f'пересекает их ограничения по «И», и право сужается. Оставьте одно право на тул — роль, '
                    f'доп-роли, навыки и вольные права не должны повторять тул',
            'activity': activity_id.value, 'tool': tool, 'sources': tuple(found)})


def remove_tool_grant(activity_id, tool_name, markers=()):
    """Снять право с этими метками → было ли; ролевое — отказ (его снимает установка роли)."""
    ctx = state.CTX
    target = _activity_id(activity_id)
    found = _find(ctx, target, tool_name, _check_labels(markers))
    if found is None:
        return False
    message_id, message, _parsed = found
    if ROLE_KEY in _own_pairs(message):
        raise GrantError(f'право на «{tool_name}» — из ролевой пачки: его снимает только установка роли')
    ctx.kernel_remove_message_atomic(target, message_id)
    return True
