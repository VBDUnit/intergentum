# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции распознавателя (ТЗ 2.3 §2.17; арх модуля §8) — единая точка проверки прав системы наружу.

Все — та же машина прав, что решает каждый вызов (снимок прав по родословной, запрет где угодно, сильное и слабое,
`only_direct_resolution`), и та же проверка аргументов, что у функции-проверки перед запуском: «можно по функции, а
вызвать нельзя» невозможно по построению. Под замком (атомарные) деревья ограничений не разбираются и тяжёлое не
гоняется: право не в кеше или дерево не синхронное — честное «не проверено». Это подсказки другим модулям и GUI, не
защита: при вызове тул проверяется как обычно.

Причина отказа — слово машины прав (`denied`, `no_right`, `only_direct`, `no_strong`) либо `unknown` (тула нет),
`constraint` (не пропустило ограничение аргумента), `not_checked` (проверить здесь нельзя)."""
from kernel.activities.errors import ActivityNotFoundError
from kernel.entities.activity import ToolLaunchParams
from kernel.entities.message import MessageNotInFeedError
from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC, RemoteControl
from kernel.tools import ToolArgumentsError, ToolDisabledError, ToolNotFoundError, is_secret_placeholder
from kernel.rules.errors import HistoricalFactsUnavailable
from modules.recognizer import state, texts
from modules.recognizer.detector.model import Segment
from modules.recognizer.launch import check, pipeline
from modules.recognizer.launch.common import EXTENDED_KEY, TYPE_KEY, TYPE_TOOL, snapshot_meta
from modules.recognizer.rights import body as bodies
from modules.recognizer.rights import machine, presentation

UNKNOWN = 'unknown'
CONSTRAINT = 'constraint'
NOT_CHECKED = 'not_checked'


def _verdict(ctx, activity_id, tool_name, *, world=None):
    """Тул по имени или алиасу и решение машины прав по нему → `(сведения тула, решение)`; тула нет — `(None, None)`."""
    aliases = state.SETTINGS.detector.allow_aliases if world is None else world.allow_aliases
    find = ctx.kernel_find_tool_atomic if world is None else world.find_tool
    found = find(tool_name, aliases)
    if found is None:
        return None, None
    rights = machine.snapshot(ctx, activity_id, world=world)
    return found[0], machine.decide(ctx, found[0], rights, aliases, world=world)


def _refusal_text(reason, tool_name):
    key = f'refused.{reason}'
    return texts.text(key, tool=tool_name) if texts.has(key) else ''


def recognizer_is_tool_allowed(activity_id, tool_name):
    """Можно ли активности тул — машина прав без разбора деревьев аргументов → `{'allowed', 'reason'}`."""
    tool, verdict = _verdict(state.CTX, activity_id, tool_name)
    if tool is None:
        return {'allowed': False, 'reason': UNKNOWN}
    return {'allowed': verdict.allowed, 'reason': verdict.reason}


def recognizer_try_check_tool_call(activity_id, tool_name, arguments):
    """Попытка проверить вызов с аргументами под замком: права в кеше и деревья синхронные — вердикт, иначе «не
    проверено» → `{'checked', 'allowed', 'reason', 'text'}`."""
    return _check(activity_id, tool_name, arguments, cached_only=True)


def recognizer_check_tool_call(activity_id, tool_name, arguments):
    """Проверка вызова с аргументами вне замка: полный разбор прав и проверка ограничений; дерево с асинхронными
    узлами — «не проверено» (ждать здесь нельзя) → `{'checked', 'allowed', 'reason', 'text'}`."""
    return _check(activity_id, tool_name, arguments, cached_only=False)


def _check_right(ctx, activity_id, tool_name):
    tool, verdict = _verdict(ctx, activity_id, tool_name)
    if tool is None or not verdict.allowed:
        reason = UNKNOWN if tool is None else verdict.reason
        return tool, (), dict(checked=True, allowed=False, reason=reason, text=_refusal_text(reason, tool_name))
    return tool, check.refs_of(verdict.rights), None


async def recognizer_check_tool_call_async(activity_id, tool_name, arguments):
    """Проверить один вариант вызова от непосредственного эмиттера; никаких сообщений от пробы."""
    ctx = state.CTX
    if ctx.kernel_find_activity_atomic(activity_id) is None:
        return dict(checked=False, allowed=None, reason=NOT_CHECKED, text=texts.text('probe.caller'))
    try:
        tool, rights, refusal = _check_right(ctx, activity_id, tool_name)
    except ActivityNotFoundError:
        return dict(checked=False, allowed=None, reason=NOT_CHECKED, text=texts.text('probe.caller'))
    if refusal is not None:
        return refusal
    if tool.wraps_next_call:
        return dict(checked=False, allowed=None, reason=NOT_CHECKED, text=texts.text('probe.chain'))
    try:
        params = ToolLaunchParams(tool.name, tuple(dict(arguments).items()))
    except (ValueError, TypeError):
        return dict(checked=True, allowed=False, reason='arguments', text=texts.text('probe.arguments'))
    try:
        given = ctx.kernel_validate_tool_call_atomic(params)
    except ToolArgumentsError as error:
        return dict(checked=True, allowed=False, reason='arguments',
                    text=texts.text('refused.arguments', tool=tool.name, detail=str(error)))
    except (ToolDisabledError, ToolNotFoundError) as error:
        return dict(checked=True, allowed=False, reason='unavailable',
                    text=texts.text('refused.unavailable', tool=tool.name, detail=str(error)))
    given = check.effective_arguments(ctx, tool, given, rights)
    values = dict(given)
    for arg in tool.arguments:
        if arg.secret and is_secret_placeholder(values.get(arg.name)):
            return dict(checked=True, allowed=False, reason='secret_stub',
                        text=texts.text('refused.secret_stub', tool=tool.name, argument=arg.name))
    link = check.CheckLink(tool.name, given, rights, check.defaults_of(ctx, tool.name, given))
    try:
        allowed, text = await check.probe(ctx, activity_id, link)
    except (ActivityNotFoundError, ToolNotFoundError):
        return dict(checked=False, allowed=None, reason=NOT_CHECKED, text=texts.text('probe.changed'))
    if allowed is None:
        return dict(checked=False, allowed=None, reason=NOT_CHECKED, text=text)
    return dict(checked=True, allowed=allowed, reason=machine.ALLOWED if allowed else CONSTRAINT, text=text)


def _check(activity_id, tool_name, arguments, *, cached_only):
    ctx = state.CTX
    tool, rights, refusal = _check_right(ctx, activity_id, tool_name)
    if refusal is not None:
        return refusal
    given = check.effective_arguments(ctx, tool, tuple(dict(arguments or {}).items()), rights)
    link = check.CheckLink(tool.name, given, rights)
    checked, allowed, text = check.check_sync(ctx, activity_id, (link,), cached_only=cached_only)
    if not checked:
        return {'checked': False, 'allowed': None, 'reason': NOT_CHECKED, 'text': ''}
    return {'checked': True, 'allowed': allowed, 'reason': machine.ALLOWED if allowed else CONSTRAINT, 'text': text}


def recognizer_list_allowed_tools(activity_id):
    """Имена тулов, разрешённых активности здесь и сейчас (по наличию прав; ограничения аргументов — при вызове)."""
    ctx = state.CTX
    rights = machine.snapshot(ctx, activity_id)
    return [tool.name for tool in machine.accessible(ctx, rights, state.SETTINGS.detector.allow_aliases)]


def recognizer_get_tool_grants_chain(activity_id, tool_name, max_results=None):
    """Права на тул, которыми проверяются аргументы вызова, — от верхней ленты к активности: при своём сильном —
    своя лента, при одном слабом — до ближайшей ленты с сильным правом включительно; при отказе — все права и запреты
    по родословной. Чья лента, сообщение, запрет, слабое, своя ли лента, сырой текст права (подсветка в GUI,
    расширение ограничений модуля ролей). Тула нет — пустой список. Не задан `max_results` — предел из
    `[rights].max_grants`."""
    tool, verdict = _verdict(state.CTX, activity_id, tool_name)
    if tool is None:
        return []
    ordered = tuple(reversed(verdict.rights))            # снимок — своя лента первой, новые раньше; здесь — от корня
    return [{'activity': right.activity_id, 'message': right.message.id, 'deny': right.deny,
             'extended': right.extended, 'own': right.own, 'text': machine.text_of(right.message)}
            for right in ordered[:max(0, state.SETTINGS.rights.max_grants if max_results is None else max_results)]]


def recognizer_tool_targets(activity_id, tool_name, argument_name, candidates, known_args=None, *, world=None):
    """Список адресатов в живом мире либо результат проверки по подготовленной позиции."""
    ctx = state.CTX
    if world is None:
        return _tool_targets(ctx, activity_id, tool_name, argument_name, candidates, known_args)
    from modules.recognizer.rights.history import HistoricalWorld

    try:
        historical = HistoricalWorld(ctx, world)
    except HistoricalFactsUnavailable as error:
        return {'status': 'not_computable', 'reason': str(error)}
    return _historical_targets(ctx, historical, activity_id, tool_name, argument_name, candidates, known_args)


def recognizer_historical_tool_targets(queries, candidates, *, world, progress: RemoteControl = None):
    """Ответы в порядке запросов `(активность, тул, аргумент)` для одной позиции. Пульт может прервать расчёт."""
    from modules.recognizer.rights.history import HistoricalWorld

    ctx = state.CTX
    try:
        historical = HistoricalWorld(ctx, world)
    except HistoricalFactsUnavailable as error:
        unavailable = {'status': 'not_computable', 'reason': str(error)}
        return [unavailable.copy() for _ in queries]
    answers = []
    for activity_id, tool, argument in queries:
        if progress is not None:
            progress.check_non_atomic()
        answers.append(_historical_targets(ctx, historical, activity_id, tool, argument, candidates, None))
    return answers


def _historical_targets(ctx, historical, activity_id, tool, argument, candidates, known_args):
    try:
        targets = _tool_targets(ctx, activity_id, tool, argument, candidates, known_args, world=historical)
    except HistoricalFactsUnavailable as error:
        return {'status': 'not_computable', 'reason': str(error)}
    return {'status': 'ok', 'targets': targets}


def _tool_targets(ctx, activity_id, tool_name, argument_name, candidates, known_args, *, world=None):
    tool, verdict = _verdict(ctx, activity_id, tool_name, world=world)
    if tool is None or not verdict.allowed:
        return []
    known = tuple((name, value) for name, value in dict(known_args or {}).items() if name != argument_name)
    return check.targets(ctx, activity_id, tool, check.refs_of(verdict.rights), argument_name, tuple(candidates),
                         known, world=world)


#: Регистрации: (имя, делегат, класс, описание) — `main.py` раскладывает их в `kernel_register_public_function_atomic`.
def _view(message):
    """Живое сообщение или его снимок → `(мета «имя → значение», текст, поколение)`."""
    if hasattr(message, 'generation_atomic'):
        found, kind = message.meta.find_visible(TYPE_KEY)
        extended_found, extended = message.meta.find_visible(EXTENDED_KEY)
        meta = {TYPE_KEY: kind} if found else {}
        if extended_found:
            meta[EXTENDED_KEY] = extended
        if meta.get(TYPE_KEY) != TYPE_TOOL:
            return meta, '', None
        text = ''.join(chunk.text for chunk in message.chunks_non_atomic() if hasattr(chunk, 'text'))
        try:
            return meta, text, message.generation_atomic()
        except MessageNotInFeedError:
            return meta, text, None                      # свободное сообщение: вне ленты не меняется — ключ (id, None)
    return snapshot_meta(message), machine.text_of(message), message.generation


def recognizer_parse_right(message):
    """Разбор сообщения-права (ТЗ 2.5 §5; решение архитектора 22.10: разбор права — зона распознавателя) → `{tool,
    deny, extended, description, arguments: {имя: описание}, constraints: {имя: {constraint, uses}}}` (текст дерева
    ограничения как в праве — для Grant-API ролей, решение 27.10) или `None` — не право (нет `type=tool`, нет шапки, битый
    текст). Тот же разбор и кеш «id сообщения + поколение», что у проверок вызова; деревья наружу не отдаются. Функция на
    сообщение, а не «все права активности»: вызывающий читает права по своему снимку ленты."""
    meta, text, generation = _view(message)
    if meta.get(TYPE_KEY) != TYPE_TOOL:
        return None
    header = machine.parse_header(text)
    if header is None:
        return None
    try:
        parsed = bodies.parse(state.CTX, message.id, generation, text)
    except bodies.RightParseError:
        return None
    tool, deny = header
    return {'tool': tool, 'deny': deny, 'extended': meta.get(EXTENDED_KEY) is True, 'description': parsed.description,
            'arguments': {name: rule.description for name, rule in parsed.arguments.items()},
            'constraints': {name: {'constraint': rule.constraint, 'uses': rule.uses}
                            for name, rule in parsed.arguments.items()}}


def recognizer_find_call_start(text):
    """Где в тексте начинается первый вызов тула — законченный или оборванный на середине (потуга) → позиция или
    `None` (стык loop_guard, `FORCE_CLOSE_THINK`: размышление не обрезается и не закрывается внутри начатого вызова,
    канон loop_guard П2). Тот же детектор, что разбирает сообщения: маркеры колей и самолокализация по известным именам
    тулов; текст смотрится как обычный ответ (не размышление). Ничего не исполняет и не пишет."""
    if not text:
        return None
    ctx = state.CTX
    report = state.DETECTOR.detect((Segment(0, text, None),), lambda name: pipeline.known(ctx, name))
    starts = [call.span[0] for call in report.calls] + [attempt.span[0] for attempt in report.attempts]
    return min(starts) if starts else None


FUNCTIONS = (
    ('recognizer_help_outlines', presentation.outlines, FUNCTION_NON_ATOMIC,
     'Оглавления, доступные по партии прав до установки, для оценки бюджета.'),
    ('recognizer_tool_presentations', presentation.presentations, FUNCTION_NON_ATOMIC,
     'Корни, доступные переходы и аргументы по действующим правам. Без запуска тулов.'),
    ('recognizer_is_tool_allowed', recognizer_is_tool_allowed, FUNCTION_ATOMIC,
     'Можно ли активности тул: машина прав распознавателя без проверки аргументов → {allowed, reason}.'),
    ('recognizer_try_check_tool_call', recognizer_try_check_tool_call, FUNCTION_ATOMIC,
     'Попытка проверить вызов тула с аргументами под замком: права в кеше и деревья синхронные — вердикт, иначе '
     '«не проверено» → {checked, allowed, reason, text}.'),
    ('recognizer_check_tool_call', recognizer_check_tool_call, FUNCTION_NON_ATOMIC,
     'Проверка вызова тула с аргументами: полный разбор прав и ограничений; асинхронные узлы — «не проверено» → '
     '{checked, allowed, reason, text}.'),
    ('recognizer_check_tool_call_async', recognizer_check_tool_call_async, FUNCTION_ASYNC,
     'Проверка прав на один предполагаемый вызов, включая асинхронные ограничения → {checked, allowed, reason, text}.'),
    ('recognizer_list_allowed_tools', recognizer_list_allowed_tools, FUNCTION_ATOMIC,
     'Имена тулов, разрешённых активности здесь и сейчас.'),
    ('recognizer_get_tool_grants_chain', recognizer_get_tool_grants_chain, FUNCTION_ATOMIC,
     'Все права и запреты на тул по родословной активности, от корневой к ней: кто выдал, вид, сырой текст.'),
    ('recognizer_parse_right', recognizer_parse_right, FUNCTION_NON_ATOMIC,
     'Разбор сообщения-права: {tool, deny, extended, description, arguments: {имя: описание}} или None — не право. '
     'Деревья ограничений наружу не отдаются.'),
    ('recognizer_find_call_start', recognizer_find_call_start, FUNCTION_NON_ATOMIC,
     'Где в тексте начинается первый вызов тула (законченный или оборванный) — позиция или None. Ничего не '
     'исполняет.'),
    ('recognizer_tool_targets', recognizer_tool_targets, FUNCTION_NON_ATOMIC,
     'Подсказка по ограничениям адресата. В живом мире возвращает список. С подготовленной позицией world — '
     'словарь со статусом ok и адресатами либо not_computable и причиной.'),
    ('recognizer_historical_tool_targets', recognizer_historical_tool_targets, FUNCTION_NON_ATOMIC,
     'Пакет подсказок по ограничениям адресата в одной записанной позиции. Возвращает результаты в порядке запросов.'),
)
