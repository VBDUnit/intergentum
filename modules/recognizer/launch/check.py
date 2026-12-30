# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Функция-проверка перед запуском тула (ТЗ 2.3 §2.12–§2.13; арх модуля §6, §11) — вне замка, её зовёт ядро до тела.

Синхронный этап отдал ей снимок прав (вердикт Р1): для каждого звена вызова (у цепочки — каждого: у `tool_room` ядро
переносит проверку обёртки на корень комнаты) — права снимка на тул звена. Здесь: полный разбор прав (кеш по
сообщению и поколению), смертельная триада по настройке, по каждому переданному аргументу — ограничения всех прав
снимка разом («каждое следующее право сужает», «И»); аргумент без единого ограничения невалиден всегда; асинхронные
узлы ждутся. Провал — объяснение в ленту активности с меткой `forward_group` (пересылка доставит его вместе со строкой
ядра) и `False`.

Ссылки на права снимка ложатся документом `recognizer.deferred_checks` в первое сообщение активности (после `---`):
по нему проверка собирается заново, когда активность восстанавливается из снимка, — права находятся по ссылкам,
поколение сменилось или права нет — честный отказ «права изменились после вызова»."""
import dataclasses
import datetime
from collections import Counter

from kernel.activities.errors import MessageNotFoundError
from kernel.acts.errors import ActNotAllowedError
from kernel.acts.names import LOCAL_TIME_ACT_NAME
from kernel.entities.activity import PAYLOAD_ARGUMENT, ToolActivity, ToolLaunchParams
from kernel.entities.chunks import Chunk, TextChunk
from kernel.entities.identifiers import AgentActivityId, Identifier, RoomId, ToolActivityId
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.entities.predicates import COND_EXISTS, MessagePredicate, SearchOptions
from kernel.rules import CheckContext
from kernel.tools import NotInToolBodyError
from kernel.notifications import SEVERITY_WARNING
from kernel.rules.errors import (AssertionCheckError, AssertionContextError, AssertionUnavailableError,
                                 HistoricalFactsUnavailable)
from modules.recognizer import state, texts
from modules.recognizer.launch.common import AUTO_EXPORT_MARK_KEY, EXPORT_KEY, FORWARD_GROUP_KEY, IMPORT_KEY, PRIVATE_CONSTRAINTS
from modules.recognizer.rights import body as bodies
from modules.recognizer.rights import machine

DOCUMENT_KEY = 'recognizer.deferred_checks'
#: Чанк документа в первом сообщении активности: отдельный YAML-документ после разделителя.
DOCUMENT_PREFIX = '\n---\n'
#: Значение `import`, по которому подсчёт идёт и по ветке автора сообщения (концепт «imports и exports»).
IMPORT_FROM_ACTIVITY = 'activity'
LIST_SEPARATOR = ';'
LINEAGE = SearchOptions(backwards=True, snapshot=True)
OWN_FEED_FROM_START = SearchOptions(stop_at_start=True, backwards=False)


@dataclasses.dataclass(frozen=True)
class RightRef:
    """Право снимка: чья лента, сообщение, поколение на момент вызова, текст."""
    activity_id: object
    message_id: object
    generation: int
    text: str


@dataclasses.dataclass(frozen=True)
class CheckLink:
    """Звено вызова для проверки: тул, аргументы без нагрузки (настоящие значения), права снимка на этот тул,
    умолчания неуказанных необязательных аргументов — пары «имя, значение», которые тул получит, если их не указать.
    Проверяется то, что в итоге пойдёт в тул (концепт «Этап 2»; решение владельца 02.11)."""
    tool: str
    arguments: tuple
    rights: tuple
    defaults: tuple = ()


#: Вид отказа «аргумент без единого ограничения» — его различает `targets`: нет ограничения — нельзя ничего.
NO_CONSTRAINT = 'no_constraint'


class _Refusal(Exception):
    """Проверка не пропустила звено; `text` — объяснение для ленты, `kind` — вид отказа, если он кому-то нужен."""

    def __init__(self, text, kind=None):
        super().__init__(text)
        self.text = text
        self.kind = kind


def links_of(ctx, params, rights_of):
    """Звенья вызова от головы к хвосту нагрузки: `rights_of(имя тула)` → кортеж `RightRef`; у каждого — умолчания
    неуказанных необязательных аргументов из регистрации тула (их ядро подставит при запуске)."""
    out = []
    while params is not None:
        arguments = tuple(pair for pair in params.arguments if pair[0] != PAYLOAD_ARGUMENT)
        out.append(CheckLink(params.tool_name, arguments, rights_of(params.tool_name),
                             defaults_of(ctx, params.tool_name, arguments)))
        params = dict(params.arguments).get(PAYLOAD_ARGUMENT)
    return tuple(out)


def defaults_of(ctx, tool_name, arguments):
    """Умолчания необязательных аргументов, которых нет в `arguments`: `ToolArgument.default` регистрации (`044` §2);
    аргумент без умолчания тело не получает вовсе — проверять нечего."""
    found = ctx.kernel_find_tool_atomic(tool_name, False)
    if found is None:
        return ()
    given = {name.casefold() for name, _value in arguments}
    return tuple((argument.name, argument.default) for argument in found[0].arguments
                 if argument.default is not None and argument.name.casefold() not in given)


def effective_arguments(ctx, tool, arguments, rights):
    """Пустые необязательные вложения без ограничения во всех действующих правах равносильны пропуску."""
    empty = {name.casefold() for name, value in arguments if isinstance(value, (tuple, list)) and not value}
    if not empty:
        return arguments
    omitted = {arg.name for arg in tool.arguments if arg.name in empty and arg.optional and arg.kind == 'chunks'}
    for right in rights:
        if not omitted:
            break
        omitted.difference_update(bodies.constrained_names(ctx, right, omitted))
    return tuple((name, value) for name, value in arguments if name.casefold() not in omitted)


def refs_of(rights):
    """Права снимка машины прав (`machine.Right`) → ссылки для проверки; запреты сюда не доходят: звено с запретом
    не исполняется."""
    return tuple(RightRef(right.activity_id, right.message.id, right.message.generation, machine.text_of(right.message))
                 for right in rights if not right.deny)


def make(ctx, links):
    """Функция-проверка для `ToolLaunchParams.launch_check`: корутина-функция без аргументов."""
    async def launch_check():
        return await _run(ctx, links)
    return launch_check


def document(links):
    """Текст чанка документа: ссылки на права снимка по звеньям (строгий YAML; id и имена тулов — без спецсимволов)."""
    lines = [f'{DOCUMENT_KEY}:']
    for link in links:
        lines.append(f'  - tool: {link.tool}')
        if not link.rights:
            lines.append('    rights: 0')
            continue
        lines.append('    rights:')
        for right in link.rights:
            lines.append(f'      - activity: {right.activity_id.value}')
            lines.append(f'        message: {right.message_id.value}')
            lines.append(f'        generation: {right.generation}')
    return DOCUMENT_PREFIX + '\n'.join(lines) + '\n'


def is_mine(ctx, activity_id):
    """Первое сообщение активности несёт документ распознавателя (дёшево, под замком: поиск строки)."""
    return _document_chunk(ctx, activity_id) is not None


def restored(ctx, activity_id, tool_name, arguments):
    """Проверка для активности, восстановленной из снимка: документ и права читаются, когда ядро её позовёт (вне
    замка); аргументы — из записи активности (секреты в ней — заглушкой, их ограничения не пройдут: честный отказ)."""
    async def launch_check():
        try:
            links = _links_from_document(ctx, activity_id, tool_name, arguments)
        except _Refusal as refusal:
            _explain(ctx, refusal.text)
            return False
        return await _run(ctx, links)
    return launch_check


# --- проверка ---

async def _run(ctx, links):
    me = ctx.kernel_get_current_activity_atomic()
    context = CheckContext(now=_now(ctx), caller=me.emitter_id)
    allowed, text = await evaluate(ctx, me.id, links, context)
    if not allowed:
        _explain(ctx, text)
    return allowed


async def probe(ctx, caller, link):
    """Проверка изнутри того же вызова сохраняет его привязки; у будущего вызова ещё нет его активности."""
    try:
        current = ctx.kernel_get_current_activity_atomic()
    except NotInToolBodyError:
        current = None
    existing = None
    if isinstance(current, ToolActivity) and current.emitter_id == caller and current.tool_name == link.tool:
        existing = current.id
    try:
        now = _now(ctx)
    except ActNotAllowedError:
        now = None  # дерево, которому нужно точное время, получит «не проверено»
    context = CheckContext(now=now, caller=caller, prospective=True, call_id=existing)
    return await evaluate(ctx, existing or caller, (link,), context)


async def evaluate(ctx, activity_id, links, context):
    """Общая оценка запуска и пробы. Публикацией причины управляет вызывающий."""
    variables = {}
    try:
        for link in links:
            for name, right, rule, root, count in jobs(ctx, activity_id, link, variables):
                if _pending_auto_export(ctx, context, link, rule):
                    return None, texts.text('probe.pending_export')
                try:
                    result = await ctx.kernel_check_assertion_tree_async(rule.tree, root, context)
                except ActNotAllowedError:
                    if context.prospective:
                        return None, texts.text('probe.act_unavailable')
                    raise
                except AssertionCheckError as error:
                    detail = _detail(ctx, link, name, rule, str(error))
                    if context.prospective and isinstance(error, (AssertionContextError, AssertionUnavailableError)):
                        return None, detail
                    raise _Refusal(texts.text('check.error', tool=link.tool, argument=name, detail=detail))
                if result is not True:
                    raise _Refusal(_failure(ctx, link, name, right, rule, result, count))
    except _Refusal as refusal:
        return False, refusal.text
    return True, ''


def _pending_auto_export(ctx, context, link, rule):
    if not context.prospective or context.call_id is not None or bodies.EXPORTS not in rule.uses:
        return False
    return dict(ctx.kernel_get_tool_info_atomic(link.tool).meta).get(AUTO_EXPORT_MARK_KEY)


def check_sync(ctx, activity_id, links, *, cached_only, prospective=False, preview=False):
    """Синхронная проверка аргументов звеньев теми же правилами (публичные функции): `(проверено, можно, текст)`.
    Для оглавления вне замка пробуем синхронный ответ для данной пары имени и раздела. Решение о нужных ветках
    принимает сам движок. Для остальных клиентов сохраняем отказ от деревьев с асинхронными узлами.
    При `cached_only` (под замком) проверка невозможна также тогда, когда права нет в кеше или дерево не
    объявлено синхронным: разбирать и гонять тяжёлое под замком нельзя. «Сейчас» — из грубых часов ядра (`_now_coarse`):
    публичные функции зовут и тулы без флага внешнего взаимодействия, акт времени им запрещён."""
    context = CheckContext(now=_now_coarse(ctx), caller=_caller_id(activity_id), prospective=prospective)
    variables = {}
    try:
        for link in links:
            for name, right, rule, root, count in jobs(ctx, activity_id, link, variables, cached_only=cached_only,
                                                      preview=preview):
                tree = rule.tree
                if _pending_auto_export(ctx, context, link, rule):
                    return False, None, ''
                if (not preview and tree.has_async_nodes) or (cached_only and not tree.is_sync_allowed):
                    return False, None, ''
                try:
                    result = tree.check(root, context)
                except AssertionCheckError as error:
                    if preview or (prospective and isinstance(error, (AssertionContextError, AssertionUnavailableError))):
                        return False, None, ''
                    raise _Refusal(texts.text('check.error', tool=link.tool, argument=name,
                                                          detail=_detail(ctx, link, name, rule, str(error))))
                if result is not True:
                    if preview:
                        return True, False, ''
                    raise _Refusal(_failure(ctx, link, name, right, rule, result, count))
    except (NotCached, _RecipientUnknown):
        return False, None, ''
    except _Refusal as refusal:
        return True, False, refusal.text
    return True, True, ''


def _caller_id(activity_id):
    """Вызывающий для утверждений `activity.*` — активность, от чьего имени проверяется вызов (id; иное — нет)."""
    return activity_id if isinstance(activity_id, (AgentActivityId, ToolActivityId, RoomId)) else None


class _RecipientUnknown(Exception):
    """В собираемой пачке пока нет адресата, по чьей ленте считать импорт и экспорт."""


class NotCached(Exception):
    """Право не разобрано заранее: под замком разбирать его нельзя."""


def jobs(ctx, activity_id, link, variables, *, cached_only=False, known=(), preview=False):
    """Проверки звена по порядку — `(аргумент, право, правило, корень, число правил на аргумент)`; правила, которые
    отказывают без дерева (право не разобрано, триада, аргумент без ограничения, неизвестная переменная), — `_Refusal`.
    `known` — значения других аргументов, которые не проверяются, но доступны ограничениям по `uses`."""
    parsed = _parse_rights(ctx, link, cached_only=cached_only)
    given = {name.casefold(): value for name, value in tuple(known) + link.defaults + link.arguments}
    if not preview:
        _warn_failing_defaults(ctx, link, parsed)
    for name, value in link.arguments:
        rules = _rules(parsed, name)
        if not rules:
            raise _Refusal(texts.text('check.no_constraint', tool=link.tool, argument=name), NO_CONSTRAINT)
        for right, rule in rules:
            yield name, right, rule, root_of(ctx, activity_id, link, rule, name, value, given, variables), len(rules)
    for name, value in link.defaults:
        # умолчание без ограничения — можно: это и есть «если не указывать» (арх модуля §8, `recognizer_tool_targets`)
        rules = _rules(parsed, name)
        for right, rule in rules:
            yield name, right, rule, root_of(ctx, activity_id, link, rule, name, value, given, variables), len(rules)


def _parse_rights(ctx, link, *, cached_only=False, world=None):
    cache = None if world is None else {}
    parsed = []
    for right in link.rights:
        try:
            parsed.append((right, bodies.parse(ctx, right.message_id, right.generation, right.text,
                                               cached_only=cached_only, cache=cache)))
        except bodies.NotParsed:
            raise NotCached() from None
        except bodies.RightParseError as error:
            missing = next((issue for issue in error.issues if issue.stage == 'name'), None) if world is not None else None
            if missing is not None:
                raise HistoricalFactsUnavailable(missing.message) from error
            if world is not None:
                for issue in error.issues:
                    if issue.stage == 'parameters' and issue.name is not None:
                        world.check_version(issue.name)
            raise _Refusal(texts.text('check.broken_right', tool=link.tool, where=_where(right), detail=str(error)))
    triad = state.SETTINGS.triad.deny_lethal_triad if world is None else world.deny_lethal_triad
    if triad and any(body.lethal for _, body in parsed):
        raise _Refusal(texts.text('check.triad', tool=link.tool))
    return parsed


def effective_rules(ctx, tool, rights):
    """Те же применимые правила по полям, что и при запуске. Битое право блокирует всё звено."""
    try:
        parsed = _parse_rights(ctx, CheckLink(tool.name, (), refs_of(rights)))
    except _Refusal:
        return None
    return tuple(body for _, body in parsed), {
        arg.name: tuple(rule for _, rule in _rules(parsed, arg.name)) for arg in tool.arguments}


def _rules(parsed, name):
    return [(right, body.arguments[name.casefold()]) for right, body in parsed
            if name.casefold() in body.arguments and body.arguments[name.casefold()].tree is not None]


def _warn_failing_defaults(ctx, link, parsed):
    """Право, чьё ограничение не пропускает умолчание необязательного аргумента тула, — предупреждение один раз на
    (право, поколение, аргумент): вызов без этого аргумента такое право отвергнет всегда. Синхронные деревья без
    доп-переменных проверяются сразу; остальные — честным отказом при вызове (подсказка, не защита)."""
    for name, value in defaults_of(ctx, link.tool, ()):
        for right, rule in _rules(parsed, name):
            key = (right.message_id.value, right.generation, link.tool, name.casefold())
            if rule.uses or not rule.tree.is_sync_allowed or not state.DEFAULTS_CHECKED.try_add(key, True):
                continue
            try:
                passed = rule.tree.check(value, CheckContext()) is True
            except AssertionCheckError:
                continue
            if not passed:
                ctx.kernel_notify_atomic(SEVERITY_WARNING, 'recognizer.default_fails_constraint',
                                         {'tool': link.tool, 'argument': name, 'activity': right.activity_id.value,
                                          'message': right.message_id.value})


def targets(ctx, activity_id, tool, refs, argument, candidates, known, *, world=None):
    """Проверить аргумент по всем применимым правам. Асинхронные деревья пропускаются."""
    if not candidates:
        return []
    now = _now_coarse(ctx) if world is None else world.now
    link = CheckLink(tool.name, (), refs)
    try:
        parsed = _parse_rights(ctx, link, world=world)
    except _Refusal:
        return []
    if world is None:
        _warn_failing_defaults(ctx, link, parsed)
        context = CheckContext(now=now, caller=_caller_id(activity_id))
    else:
        context = CheckContext(now=now, caller=_caller_id(activity_id), world=world, reason_depth=0, language='en')
    rules = tuple(rule for _, rule in _rules(parsed, argument))
    if not rules:
        return _by_default(tool, argument, candidates)

    variables = {}
    given = {name.casefold(): value for name, value in known}
    out = []
    unresolved = None
    for candidate in candidates:
        value = candidate.value if isinstance(candidate, Identifier) else candidate
        given[argument.casefold()] = value
        try:
            suitable = _target_suitable(ctx, activity_id, link, rules, context, argument, value, given, variables)
        except HistoricalFactsUnavailable as error:
            if unresolved is None:
                unresolved = error
        else:
            if suitable:
                out.append(candidate)
    if unresolved is not None:
        raise unresolved
    return out


def _target_suitable(ctx, activity_id, link, rules, context, argument, value, given, variables):
    unavailable = None
    for rule in rules:
        try:
            if context.world is not None and rule.tree.has_async_nodes:
                for node in rule.tree.iter_nodes():
                    context.world.check_definition(node.assertion)
                continue
            # Живая проверка собирает uses до пропуска асинхронного дерева.
            root = root_of(ctx, activity_id, link, rule, argument, value, given, variables, world=context.world)
            if not rule.tree.has_async_nodes and rule.tree.check(root, context) is not True:
                return False
        except HistoricalFactsUnavailable as error:
            if unavailable is None:
                unavailable = error
        except (_Refusal, AssertionCheckError):
            return False
    if unavailable is not None:
        raise unavailable
    return True


def _by_default(tool, argument, candidates):
    """Аргумент без единого ограничения: подходит только кандидат, равный умолчанию необязательного аргумента."""
    declared = next((item for item in tool.arguments if item.name == argument.casefold()), None)
    if declared is None or not declared.optional or declared.default is None:
        return []
    return [candidate for candidate in candidates
            if (candidate.value if isinstance(candidate, Identifier) else candidate) == declared.default]


def _failure(ctx, link, name, right, rule, reason, count):
    """Объяснение провала в ленту. Причина движка цитирует значения; если проверялся секретный аргумент — сам или
    доп-переменной по `uses`, — причина не пишется: значение секрета в ленту не попадает (концепт «Секретные
    аргументы тулов»; разбор прав 02.11)."""
    if _private_constraints(ctx, link.tool):
        return texts.text('check.restricted', tool=link.tool, argument=name)
    secret = _secret_names(ctx, link.tool)
    hidden = name.casefold() in secret or any(used in secret for used in rule.uses)
    text = texts.text('check.failed', tool=link.tool, argument=name, rule=rule.description or rule.tree.prose(),
                      reason=texts.text('check.reason_hidden') if hidden else _reason(reason))
    if count > 1:
        text += '\n' + texts.text('check.several', where=_where(right), count=count)
    return text


def _detail(ctx, link, name, rule, text):
    """Текст ошибки проверки в ленту — без значения секрета (как у причины провала)."""
    if _private_constraints(ctx, link.tool):
        return texts.text('check.restricted', tool=link.tool, argument=name)
    secret = _secret_names(ctx, link.tool)
    if name.casefold() in secret or any(used in secret for used in rule.uses):
        return texts.text('check.reason_hidden')
    return text


def _private_constraints(ctx, tool_name):
    found = ctx.kernel_find_tool_atomic(tool_name, False)
    return not found or dict(found[0].meta).get(PRIVATE_CONSTRAINTS)


def _secret_names(ctx, tool_name):
    found = ctx.kernel_find_tool_atomic(tool_name, False)
    return {argument.name.casefold() for argument in found[0].arguments if argument.secret} if found else set()


def root_of(ctx, activity_id, link, rule, name, value, given, variables, *, world=None):
    """Корень проверки: значение аргумента; при заявленных доп-переменных — словарь `{value, имя: значение}`."""
    if not rule.uses:
        return _value(value)
    root = {bodies.VALUE: _value(value)}
    for used in rule.uses:
        if used in (bodies.IMPORTS, bodies.EXPORTS):
            if activity_id is None:
                raise _RecipientUnknown()
            if used not in variables:
                variables[bodies.IMPORTS], variables[bodies.EXPORTS] = _flows(ctx, activity_id, world=world)
            root[used] = variables[used]
        elif used == bodies.GLOBAL_VARS:
            if used not in variables:
                pairs = ctx.kernel_global_get_pairs_atomic() if world is None else world.global_pairs()
                variables[used] = dict(pairs)
            root[used] = variables[used]
        elif used in given:
            root[used] = _value(given[used])
        elif used not in _argument_names(ctx, link.tool, world=world):
            raise _Refusal(texts.text('check.variable', tool=link.tool, argument=name, variable=used))
        # аргумент тула не передан и умолчания нет: тело его не получит — в корне ключа нет (ТЗ finish_task §1а)
    return root


def _argument_names(ctx, tool_name, *, world=None):
    """Имена аргументов тула по регистрации (в нижнем регистре); тула нет — пусто."""
    found = ctx.kernel_find_tool_atomic(tool_name, False) if world is None else world.find_tool(tool_name)
    return {argument.name.casefold() for argument in found[0].arguments} if found is not None else set()


def _value(value):
    """Значение аргумента для дерева: текст — как есть; вложения — чанк или кортеж чанков."""
    if isinstance(value, tuple) and len(value) == 1 and isinstance(value[0], Chunk):
        return value[0]
    return value


def _flows(ctx, activity_id, *, world=None):
    """Счётчики `import` / `export` по ленте и родословной (без значений — канон анти-утечки); `import=activity` —
    ещё и по ветке автора сообщения; каждая активность обходится один раз."""
    find = ctx.kernel_find_activity_atomic if world is None else world.find_activity
    collect = ctx.kernel_collect_messages_ascending_atomic if world is None else world.collect_messages
    imports, exports = {}, {}
    import_sources = {}
    seen = set()
    pending = [activity_id]
    while pending:
        start = pending.pop()
        if start.value in seen or find(start) is None:
            continue
        seen.add(start.value)
        for key, counts in ((IMPORT_KEY, imports), (EXPORT_KEY, exports)):
            found = collect(
                start, MessagePredicate(meta_key=key, meta_condition=COND_EXISTS), LINEAGE)
            for owner, message in found:
                seen.add(owner.value)
                items = _items(_meta(message).get(key))
                if key == EXPORT_KEY:
                    for item in items:
                        counts[item] = counts.get(item, 0) + 1
                    continue
                origin = next((value for meta_key, value in message.meta
                               if meta_key.area == AREA_SEMILOCAL and meta_key.owner == 'compress'
                               and meta_key.name == 'compress.old_chunks.info' and isinstance(value, dict)
                               and isinstance(value.get('source'), str)), {})
                source = (owner, origin.get('source', message.id.value))
                previous = import_sources.setdefault(source, {})
                for item, number in Counter(items).items():
                    delta = number - previous.get(item, 0)
                    if delta > 0:
                        counts[item] = counts.get(item, 0) + delta
                        previous[item] = number
                if IMPORT_FROM_ACTIVITY in items and isinstance(message.author, Identifier) \
                        and origin.get('author_is_activity', True):
                    pending.append(message.author)
    return imports, exports


def _items(value):
    if isinstance(value, str):
        return [item.strip() for item in value.split(LIST_SEPARATOR) if item.strip()]
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value]
    return []


def _meta(message):
    return {key.name: value for key, value in message.meta}


def _explain(ctx, text):
    activity = ctx.kernel_get_current_activity_atomic()
    message = Message((TextChunk(text),))
    message.meta.set(AREA_GLOBAL, FORWARD_GROUP_KEY, texts.text('check.group'))
    activity.feed.add_message_atomic(message)


def _now_coarse(ctx):
    """Календарное «сейчас» без акта — снимок грубых часов ядра (`CoarseTime.local`): точность ± период
    `kernel_clock_period_ms` (по умолчанию 1 с); деревьям `dt.*` подсказок этого хватает. Функция-проверка перед
    запуском берёт точное время актом (`_now`): её скоуп актов не ограничен."""
    return ctx.kernel_get_coarse_time_atomic().local


def _now(ctx):
    year, month, day, hour, minute, second, micro, offset = ctx.kernel_get_act_atomic(LOCAL_TIME_ACT_NAME).run().value
    return datetime.datetime(year, month, day, hour, minute, second, micro,
                             tzinfo=datetime.timezone(datetime.timedelta(seconds=offset)))


def _where(right):
    owner = right.activity_id.value if right.activity_id is not None else 'pending'
    return f'{owner} / {right.message_id.value}'


def _reason(reason):
    if isinstance(reason, str):
        return reason
    if isinstance(reason, (list, tuple)):
        return '; '.join(_reason(item) for item in reason)
    return str(reason)


# --- восстановление ---

def _document_chunk(ctx, activity_id):
    found = ctx.kernel_find_message_ascending_atomic(activity_id, MessagePredicate(author=activity_id), OWN_FEED_FROM_START)
    if found is None:
        return None
    for chunk in found[1].chunks_non_atomic():
        if isinstance(chunk, TextChunk) and chunk.text.startswith(DOCUMENT_PREFIX + DOCUMENT_KEY + ':'):
            return chunk
    return None


def _links_from_document(ctx, activity_id, tool_name, arguments):
    chunk = _document_chunk(ctx, activity_id)
    if chunk is None:
        raise _Refusal(texts.text('check.rights_changed', tool=tool_name))
    entries = ctx.kernel_parse_strict_yaml_non_atomic(chunk.text[len(DOCUMENT_PREFIX):])[0][DOCUMENT_KEY]
    names = [entry['tool'] for entry in entries]
    if tool_name not in names:
        raise _Refusal(texts.text('check.rights_changed', tool=tool_name))
    entries = entries[names.index(tool_name):]           # корень комнаты: голова цепочки уже исполнена — комната есть
    by_tool = {}
    for entry in entries:
        refs = []
        for item in entry['rights'] if isinstance(entry['rights'], list) else ():
            owner = Identifier.parse(item['activity'])
            message_id = Identifier.parse(item['message'])
            live = ctx.kernel_find_activity_atomic(owner)
            message = _live_message(ctx, owner, message_id) if live is not None else None
            if message is None or message.generation_atomic() != item['generation']:
                raise _Refusal(texts.text('check.rights_changed', tool=entry['tool']))
            text = ''.join(part.text for part in message.chunks_non_atomic() if isinstance(part, TextChunk))
            refs.append(RightRef(owner, message_id, item['generation'], text))
        by_tool.setdefault(entry['tool'], tuple(refs))
    params = ToolLaunchParams(tool_name, tuple(arguments))
    links = links_of(ctx, params, lambda name: by_tool.get(name, ()))
    if [link.tool for link in links] != [entry['tool'] for entry in entries][:len(links)]:
        raise _Refusal(texts.text('check.rights_changed', tool=tool_name))
    return links


def _live_message(ctx, owner, message_id):
    try:
        return ctx.kernel_get_message_atomic(owner, message_id)
    except MessageNotFoundError:
        return None
