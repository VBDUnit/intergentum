# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Умное расширение и отзыв ограничений аргументов — верх Grant-API (арх модуля §8: «Умное расширение…», «Пробный
прогон», «Отзыв расширений»; канон v26.116–v26.117).

`additional_allow` — значение («писать агенту №5») либо условие — дерево утверждений структурой движка (словарь с
ключом `assert`: «всё из каталогов навыков»). Ограничения предков действуют только на слабые права (решение владельца
05.11–06.11): сильное право цели проверяется правами её ленты — расширяются все права цели на тул, права предков не
трогаются. Нет права — создаётся сильное. У цели на тул только слабые права — отказ: их потолок — сильное право выше,
расширение у цели не сработало бы. Права на тул и запреты по родословной даёт распознаватель
(`recognizer_get_tool_grants_chain`).

Запись — по сообщению: снимок → правка дерева (`trees.py`) → «сравнить и заменить» по поколению сообщения; конкурент
между чтением и записью — повтор с новым снимком. Сообщение-право не пересоздаётся (id тот же — досье
сборщика и снимки распознавателя целы), `grant_edited_by` дописывается. Ролевые права расширение правит (запрета нет:
расширения в ролевом праве умирают со сменой роли носителя — документированное свойство)."""
import dataclasses

from kernel.activities import MERGE_SILENT
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.modules import FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
from kernel.rules import AssertionCheckError, CheckContext, RulesEngineError
from kernel.activities.errors import ActivityNotFoundError, MessageNotFoundError
from kernel.notifications import SEVERITY_WARNING
from modules.roles import grants, state, trees
from modules.roles.build import assemble, rights
from modules.roles.build.rights import CONSTRAINT_LABEL

CHAIN = 'recognizer_get_tool_grants_chain'
CHECK_CALL = 'recognizer_check_tool_call'
MODE_VALUE = 'value'
MODE_CONDITION = 'condition'
#: Исходы отзыва (шаг 5): отозвано и больше нельзя / отозвано, но можно другими ветвями / условие — гарантий нет /
#: отказ (нечего отзывать, не наша форма).
RETRACTED = 'retracted'
STILL_ALLOWED = 'still_allowed'
RETRACTED_NO_GUARANTEE = 'retracted_no_guarantee'
REFUSED = 'refused'


@dataclasses.dataclass(frozen=True)
class RetractOutcome:
    """Исход отзыва: одно из `retracted` / `still_allowed` / `retracted_no_guarantee` / `refused` и пояснение."""
    status: str
    reason: str = ''


@dataclasses.dataclass(frozen=True)
class _Right:
    """Право на тул на родословной: чья лента, носитель, своё ли (лента цели), ограничение аргумента."""
    activity_id: object
    message_id: object
    own: bool
    tree: dict | None


@dataclasses.dataclass(frozen=True)
class _Plan:
    target: object
    tool: object
    argument: str
    mode: str
    value: object
    ours: dict
    own: tuple


# --- разбор запроса ---

def _canonical(ctx, source, fmt):
    """Дерево (YAML-текст или структура) → каноническая структура; не грузится строго — `GrantError`."""
    try:
        tree = ctx.kernel_parse_assertion_tree_non_atomic(source, fmt, strict=True)
        return ctx.kernel_serialize_assertion_tree_non_atomic(tree, 'structure')
    except RulesEngineError as error:
        raise grants.GrantError(f'дерево ограничения не загружается: {error}') from None


def _loaded(ctx, structure):
    return ctx.kernel_parse_assertion_tree_non_atomic(structure, 'structure', strict=True)


def _mode(ctx, allow):
    """Условие — дерево структурой (словарь с `assert`); иначе — значение."""
    if isinstance(allow, dict) and 'assert' in allow:
        return MODE_CONDITION, None, _canonical(ctx, allow, 'structure')
    return MODE_VALUE, allow, _canonical(ctx, {'assert': trees.VALUE_IN, 'values': [allow]}, 'structure')


def _tool(ctx, tool_name, argument):
    if not isinstance(tool_name, str) or not tool_name:
        raise grants.GrantError('имя тула — непустая строка')
    found = ctx.kernel_find_tool_atomic(tool_name, True)
    if found is None:
        raise grants.GrantError(f'тула «{tool_name}» нет')
    tool = found[0]
    if not any(item.name.casefold() == str(argument).casefold() for item in tool.arguments):
        raise grants.GrantError(f'у тула «{tool.name}» нет аргумента «{argument}»')
    return tool


def _chain(ctx, target, tool):
    name = grants.recognizer_function(ctx, CHAIN, FUNCTION_ATOMIC)
    return ctx.kernel_call_module_function_atomic(grants.RECOGNIZER, name, target, tool.name)


def _argument_tree(ctx, parsed, argument):
    """Ограничение аргумента в разобранном праве → каноническая структура или `None`; `uses` — отказ."""
    for name, spec in parsed.get('constraints', {}).items():
        if name.casefold() != argument.casefold():
            continue
        if spec.get('uses'):
            raise grants.GrantError(f'ограничение аргумента «{argument}» ссылается на другие аргументы (uses): '
                                    f'такое расширять и отзывать не умею')
        if spec.get('constraint') is None:
            return None
        return _canonical(ctx, spec['constraint'], 'yaml')
    return None


def _plan(ctx, target, tool_name, argument, allow, *, retracting=False):
    """Без записи: запрет по цепочке — отказ; у цели только слабые права — отказ; права цели на тул с ограничениями
    аргумента."""
    tool = _tool(ctx, tool_name, argument)
    mode, value, ours = _mode(ctx, allow)
    # Старое неоднозначное условие можно снять, но нельзя выдать или расширить им другое право.
    if not retracting and (tool.name.casefold(), argument.casefold()) in trees.NAME_LISTS:
        problem = trees.list_problem(ours)
        if problem:
            raise grants.GrantError(f'{tool.name}.{argument}: {problem}')
    parse = grants._parser(ctx)
    own, strong = [], False
    for entry in _chain(ctx, target, tool):
        if entry['deny']:
            if not retracting:
                raise grants.GrantError(f'операция невозможна: на тул «{tool.name}» стоит запрет в ленте '
                                        f'{entry["activity"]} — расширять под вечным запретом бессмысленно')
            continue
        if not entry['own']:
            continue                                      # права предков сильное право цели не ограничивают
        strong = strong or not entry['extended']
        message = ctx.kernel_get_message_atomic(entry['activity'], entry['message'])
        parsed = parse(message)
        if parsed is None:
            continue
        own.append(_Right(entry['activity'], entry['message'], True, _argument_tree(ctx, parsed, argument)))
    if not retracting and own and not strong:
        raise grants.GrantError(f'у активности на тул «{tool.name}» только слабое право: его потолок — сильное право '
                                f'выше по родословной, расширение у неё не сработало бы')
    return _Plan(target, tool, argument, mode, value, ours, tuple(own))


def _passes(ctx, plan, tree):
    """Режим значения: пропускает ли ограничение значение для цели как вызывающей (асинхронные узлы и ошибки
    проверки — «не знаю», то есть расширять)."""
    loaded = _loaded(ctx, tree)
    if loaded.has_async_nodes:
        return False
    try:
        return loaded.check(plan.value, CheckContext(caller=plan.target)) is True
    except AssertionCheckError:
        return False


# --- правки ---

def _own_edit(ctx, plan):
    """Правка дерева у цели (шаг 2)."""
    def edit(tree):
        if plan.mode == MODE_VALUE:
            return trees.add_value(tree, plan.value)
        return trees.edit_condition(tree, plan.ours, plan.tool.name, plan.argument)
    return edit


def _needs(ctx, plan, right, edit):
    """Нужна ли правка этого права: режим значения — ограничение не пропускает; дерево меняется."""
    if right.tree is None:
        return False
    if plan.mode == MODE_VALUE and _passes(ctx, plan, right.tree):
        return False
    if plan.mode == MODE_CONDITION and plan.ours in trees.branches(right.tree):
        return False                                      # условие уже стоит прямой веткой: пропускает и так
    return edit(right.tree) is not trees.UNCHANGED


def _text(message):
    return ''.join(chunk.text for chunk in message.chunks_non_atomic() if hasattr(chunk, 'text'))


def _prose(description, prose):
    """Проза ограничения в описании аргумента — заменить хвост после подписи (или дописать подпись языка описаний);
    пустая проза (ТЗ «Порядок 04.11» §7) — хвоста нет вовсе."""
    text = description or ''
    for label in CONSTRAINT_LABEL.values():
        at = text.rfind(label)
        if at >= 0:
            return text[:at] + label + prose if prose else text[:at].rstrip('\n')
    if not prose:
        return text
    language = state.SETTINGS.descriptions.inference_language
    label = CONSTRAINT_LABEL.get(language, CONSTRAINT_LABEL['en'])
    return f'{text}\n{label}{prose}' if text else f'{label}{prose}'


def rewrite(ctx, activity_id, message_id, edit, *, arguments=None):
    """Правка ограничений одного сообщения-права «сравнить и заменить»: `edit(структура) → новое | UNCHANGED | None`
    (`None` — ограничений не осталось: право снимается целиком). `arguments` — имена (casefold) или все. Вернуть,
    изменилось ли; конкурент — повтор со свежим снимком."""
    language = state.SETTINGS.descriptions.inference_language
    for _attempt in range(grants.CAS_ATTEMPTS):
        message = ctx.kernel_get_message_atomic(activity_id, message_id)
        generation = message.generation_atomic()
        documents = ctx.kernel_parse_strict_yaml_non_atomic(_text(message))
        document = documents[0]
        changed, removed = False, False
        for name, spec in dict(document.get('arguments') or {}).items():
            if not isinstance(spec, dict) or spec.get('constraint') is None:
                continue
            tree = _canonical(ctx, spec['constraint'], 'yaml')
            new = edit(tree) if arguments is None or name.casefold() in arguments else trees.UNCHANGED
            if new is trees.UNCHANGED:
                continue
            changed = True
            if new is None:
                removed = True
                break
            loaded = _loaded(ctx, new)
            spec['constraint'] = ctx.kernel_serialize_assertion_tree_non_atomic(loaded, 'yaml')
            spec['description'] = _prose(spec.get('description'), loaded.prose(language))
        if not changed:
            return False
        if removed:
            if message.cas_remove_atomic(generation):
                return True
            continue
        history = tuple(grants._own_pairs(message).get(grants.EDITED_BY_KEY) or ()) + (grants._caller(),)
        replacement = Message((TextChunk(ctx.kernel_dump_strict_yaml_non_atomic(documents, documents=True)
                                         if len(documents) > 1 else ctx.kernel_dump_strict_yaml_non_atomic(document)),))
        replacement.meta.set_many(AREA_SEMILOCAL, [(grants.EDITED_BY_KEY, list(history))])
        if ctx.kernel_cas_replace_message_content_atomic(generation, activity_id, message_id, replacement,
                                                         MERGE_SILENT).applied:
            return True
    raise grants.GrantError(f'право {message_id}: сообщение менялось все {grants.CAS_ATTEMPTS} попыток подряд — '
                            f'правка не легла')


def _create_spec(ctx, plan, others):
    """Права на тул у цели нет (шаг 1): сильное право, цели — наше, прочим аргументам — `others[имя]`. Словарь, а не
    функция: функцию в публичную функцию передать нельзя (правило пультов арх 060; ТЗ 2.7 §4 Р)."""
    if others is None:
        others = {}
    if not isinstance(others, dict):
        raise grants.GrantError('ограничения прочих аргументов — словарь «имя аргумента → дерево» (или None)')
    others = {str(name).casefold(): tree for name, tree in others.items()}
    arguments = {}
    for item in plan.tool.arguments:
        if item.name.casefold() == plan.argument.casefold():
            tree = plan.ours
        else:
            tree = others.get(item.name.casefold())
            if tree is None:
                if not item.optional:
                    raise grants.GrantError(f'обязательному аргументу «{item.name}» нужно ограничение')
                continue
            tree = _canonical(ctx, tree, 'structure' if isinstance(tree, dict) else 'yaml')
        arguments[item.name] = {'constraint': ctx.kernel_serialize_assertion_tree_non_atomic(_loaded(ctx, tree),
                                                                                             'yaml')}
    return {'tool': plan.tool.name, 'arguments': arguments}


def _first_constrainable(plan):
    """Права у цели есть, но ни одно не ограничивает аргумент: наше ограничение — первому из них."""
    return next(iter(plan.own), None)


async def refresh_async(ctx, activity_id, message_id):
    """Пересборка описаний сообщения-права после правки его ограничений (письмо сессии модулей 10.11): тем же
    рендером, что при сборке роли (`rights.rerender_async`), с нынешними деревьями и той же детализацией (мета
    `roles.lod` сообщения; у права вне ролевой пачки её нет — полная, как при его записи). Рендер — вне замка, запись —
    «сравнить и заменить» по поколению: правка между снимком и записью — повтор со свежим снимком. Сообщение исчезло —
    пересобирать нечего. Не легло за все попытки — WARNING: ограничения уже записаны, отстало только описание."""
    language = state.SETTINGS.descriptions.inference_language
    for _attempt in range(grants.CAS_ATTEMPTS):
        try:
            message = ctx.kernel_get_message_atomic(activity_id, message_id)
        except (ActivityNotFoundError, MessageNotFoundError):
            return
        generation = message.generation_atomic()
        text = _text(message)
        documents = ctx.kernel_parse_strict_yaml_non_atomic(text)
        lod = grants._own_pairs(message).get(assemble.LOD_KEY, 1.0)
        fresh = []
        for document in documents:
            rendered = await rights.rerender_async(ctx, document, language, lod=lod)
            fresh.append(document if rendered is None else rendered)
        new_text = (ctx.kernel_dump_strict_yaml_non_atomic(fresh, documents=True) if len(fresh) > 1
                    else ctx.kernel_dump_strict_yaml_non_atomic(fresh[0]))
        if new_text == text:
            return
        if ctx.kernel_cas_replace_message_content_atomic(generation, activity_id, message_id,
                                                         Message((TextChunk(new_text),)), MERGE_SILENT).applied:
            return
    ctx.kernel_notify_atomic(SEVERITY_WARNING, 'roles.description_refresh_failed',
                             f'право {message_id.value}: описания после правки ограничений не пересобраны — сообщение '
                             f'менялось все {grants.CAS_ATTEMPTS} попыток подряд')


# --- публичные ---

def check_extend(activity_id, tool, argument_name, additional_allow):
    """Пробный прогон: те же проверки, что у расширения, без записи → `None` (получилось бы) или причина."""
    ctx = state.CTX
    try:
        _plan(ctx, grants._activity_id(activity_id), tool, argument_name, additional_allow)
    except grants.GrantError as error:
        return str(error)
    return None


async def extend(activity_id, tool, argument_name, additional_allow, others):
    """Разрешить активности ещё вот это: правка её прав на тул или новое сильное право."""
    ctx = state.CTX
    target = grants._activity_id(activity_id)
    for _attempt in range(grants.CAS_ATTEMPTS):
        plan = _plan(ctx, target, tool, argument_name, additional_allow)
        if not plan.own:
            try:
                await grants.set_tool_grant(target, plan.tool.name, _create_spec(ctx, plan, others), 'add')
            except grants.GrantError:
                if grants._find(ctx, target, plan.tool.name, {}) is None:
                    raise
                continue                                  # конкурент создал право первым — по новой, уже правкой
        else:
            edited = []
            constrained = [right for right in plan.own if right.tree is not None]
            if constrained:
                for right in constrained:
                    edit = _own_edit(ctx, plan)
                    if _needs(ctx, plan, right, edit) and rewrite(ctx, right.activity_id, right.message_id, edit,
                                                                  arguments={plan.argument.casefold()}):
                        edited.append(right)
            else:
                right = _first_constrainable(plan)
                if _put_constraint(ctx, plan, right):
                    edited.append(right)
            for right in edited:
                await refresh_async(ctx, right.activity_id, right.message_id)
        return None
    raise grants.GrantError(f'право цели на «{tool}» создавалось конкурентами все {grants.CAS_ATTEMPTS} попыток подряд')


def _put_constraint(ctx, plan, right):
    """Право цели без ограничения аргумента: вписать наше ограничение (тем же «сравнить и заменить») → вписано ли."""
    text = ctx.kernel_serialize_assertion_tree_non_atomic(_loaded(ctx, plan.ours), 'yaml')
    language = state.SETTINGS.descriptions.inference_language
    for _attempt in range(grants.CAS_ATTEMPTS):
        message = ctx.kernel_get_message_atomic(right.activity_id, right.message_id)
        generation = message.generation_atomic()
        document = ctx.kernel_parse_strict_yaml_non_atomic(_text(message))[0]
        arguments = document.setdefault('arguments', {})
        name = next((key for key in arguments if key.casefold() == plan.argument.casefold()), plan.argument)
        spec = arguments.setdefault(name, {})
        if spec.get('constraint') is not None:
            return False                                  # конкурент вписал раньше: дальше — обычной правкой
        spec['constraint'] = text
        spec['description'] = _prose(spec.get('description'), _loaded(ctx, plan.ours).prose(language))
        history = tuple(grants._own_pairs(message).get(grants.EDITED_BY_KEY) or ()) + (grants._caller(),)
        replacement = Message((TextChunk(ctx.kernel_dump_strict_yaml_non_atomic(document)),))
        replacement.meta.set_many(AREA_SEMILOCAL, [(grants.EDITED_BY_KEY, list(history))])
        if ctx.kernel_cas_replace_message_content_atomic(generation, right.activity_id, right.message_id, replacement,
                                                         MERGE_SILENT).applied:
            return True
    raise grants.GrantError(f'право {right.message_id}: сообщение менялось все {grants.CAS_ATTEMPTS} попыток подряд')


def retract(activity_id, tool, argument_name, additional_allow):
    """Отозвать то, что раздало расширение, у самой активности → `RetractOutcome`. Природа — синтаксическая:
    снимаются только наши конструкции; запрет в цепочке и слабость права отзыву не мешают (чистка мёртвого)."""
    ctx = state.CTX
    target = grants._activity_id(activity_id)
    plan = _plan(ctx, target, tool, argument_name, additional_allow, retracting=True)
    if not plan.own:
        return RetractOutcome(REFUSED, f'у активности нет права на «{plan.tool.name}»: нечего отзывать')

    def own_edit(tree):
        if plan.mode == MODE_VALUE:
            return trees.remove_value(tree, plan.value)
        return trees.edit_condition(tree, plan.ours, plan.tool.name, plan.argument, remove=True)
    found = [right for right in plan.own if right.tree is not None and own_edit(right.tree) is not trees.UNCHANGED]
    if not found:
        return RetractOutcome(REFUSED, 'разрешение существует, но не в моей форме — реверсить не умею')
    only = {plan.argument.casefold()}
    for right in found:
        if rewrite(ctx, right.activity_id, right.message_id, own_edit, arguments=only):
            # Отзыв синхронный (зовут без ожидания), а рендер описаний — асинхронный: пересборка — задачей модуля.
            ctx.kernel_spawn_task_non_atomic(refresh_async, ctx, right.activity_id, right.message_id,
                                             name=f'roles: описания права {right.message_id.value}')
    if plan.mode == MODE_CONDITION:
        return RetractOutcome(RETRACTED_NO_GUARANTEE, 'реверс выполнен; гарантий итогового запрета для условий нет')
    name = grants.recognizer_function(ctx, CHECK_CALL, FUNCTION_NON_ATOMIC)
    verdict = ctx.kernel_call_module_function_non_atomic(grants.RECOGNIZER, name, target, plan.tool.name,
                                                         {plan.argument: plan.value})
    if not verdict['checked']:
        return RetractOutcome(RETRACTED_NO_GUARANTEE, 'реверс выполнен; итог проверить синхронно нельзя')
    if verdict['allowed']:
        return RetractOutcome(STILL_ALLOWED, f'значение всё ещё разрешено другими утверждениями — смотреть {CHAIN}')
    return RetractOutcome(RETRACTED, '')
