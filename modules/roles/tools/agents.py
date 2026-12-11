# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`create_agent` (алиас `spawn_agent`) и `create_agent_extended` (ТЗ 2.5 §2.8–§2.9; решения 22.10 Ро6; концепт 110 §5).

Порядок у рождения: набор роли собирается вне замка → агент рождается сразу с набором одной операцией ядра (эмиттер —
эта инструментальная активность: 110 §5, краевой случай шустрого агента — не баг) → регулировка инференса, если есть
прицел (`inference_adjust` по процедуре 060; нет инференса или функции — ответ называет, что прицел не применён) →
задача сообщением (текст + вложения по ссылке). Агента будит задача: без реплики собеседника он не генерирует, поэтому
регулировка ложится до первой генерации. Без задачи агент молчит; `task_in_prose` — задача только в прозе, будит
нейтральное стартовое. Тул агента не ждёт.

Снимок посреди тела (снапшот-контракт «рестарт со сверкой»): потомок-агент этой активности уже есть — второго не
создавать, доложить задачу, если её ещё нет (сверка по метке `roles.task` в ленте потомка)."""
from kernel.entities.activity import AgentActivity, AgentActivityParams
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.modules import FUNCTION_ATOMIC
from kernel.tools import ToolArgument
from modules.roles import grants, rolefile, state, texts
from modules.roles.build import assemble, window
from modules.roles.build.errors import RoleBuildError
from modules.roles.tools.common import ADDITIONAL_ARGUMENT, answer, argument, me, parse_additional

TIMEOUT = 600
TASK_KEY = 'roles.task'
#: Подпись отправителя для инференса (ТЗ контракта вызова §3.1): задачу пишет тул `create_agent` (и умирает сразу),
#: подпись — тот, кто его вызвал; вызвало окно (`inference.hide_from` на нём — пишет человек) — подписи нет.
FROM_KEY = 'inference.from'
HIDE_FROM_KEY = 'inference.hide_from'
INFERENCE = 'inference'
ADJUST = 'inference_adjust'
#: Прицел из аргументов тула → имена регулировки инференса (арх инференса §3.1: провайдер — источник, модель — внутри).
AIM = (('provider', 'provider'), ('model', 'target_model'))
_TRUE, _FALSE = ('true', 'yes'), ('false', 'no')

ARGUMENTS = (
    argument('role', 'роль агента: имя или абсолютный путь файла роли в папке модуля',
             'the agent role: a name or an absolute path of a role file in a module folder'),
    argument('task', 'задача агенту; нет — агент ждёт сообщения', 'the task for the agent; none — it waits for a message',
             optional=True),
    argument('provider', 'прицел провайдера инференса', 'the inference provider aim', optional=True),
    argument('model', 'желаемая модель', 'the preferred model', optional=True),
    ToolArgument('attachments', 'chunks', {'ru': 'вложения к задаче — по ссылке', 'en': 'attachments to the task — by reference'},
                 optional=True),
    argument('generation_params', 'параметры генерации построчно key=value', 'generation parameters, key=value per line',
             optional=True),
    ADDITIONAL_ARGUMENT,
)
EXTRA_RIGHTS = argument('extra_rights', 'доп-права списком в формате прав файла роли (слабые)',
                        'extra rights as a list in the role file right format (weak)')


def _scalar(value):
    """Значение строки `key=value`: целое, дробное, да/нет — числами и булевыми (инференс сравнивает числа), иначе
    строка — только синтаксис, глубокая проверка — у инференса."""
    lowered = value.strip().lower()
    if lowered in _TRUE:
        return True
    if lowered in _FALSE:
        return False
    for kind in (int, float):
        try:
            return kind(value.strip())
        except ValueError:
            pass
    return value.strip()


def parse_generation_params(text):
    """`key=value` построчно → `(словарь, отказ | None)`; ключ — без пробелов, пустые строки пропускаются."""
    out = {}
    for line in (text or '').splitlines():
        if not line.strip():
            continue
        key, sign, value = line.partition('=')
        key = key.strip()
        if not sign or not key or ' ' in key:
            return None, f'the line «{line.strip()}» is not «key=value»'
        out[key] = _scalar(value)
    return out, None


def parse_extra_rights(ctx, text):
    """`extra_rights` (список прав строгим YAML в формате файла роли) → `(список, отказ | None)`."""
    try:
        documents = ctx.kernel_parse_strict_yaml_non_atomic(text or '')
    except ValueError as error:
        return None, str(error)
    if len(documents) != 1 or not isinstance(documents[0], list):
        return None, 'it is a YAML list of rights, one «- tool: name» per right'
    try:
        return [rolefile.check_right(ctx, right, index) for index, right in enumerate(documents[0])], None
    except rolefile.RoleFileError as error:
        return None, str(error)


def _existing_child(ctx, me_activity):
    """Агент, которого эта активность уже родила (рестарт из снимка), или `None`."""
    for activity_id in ctx.kernel_get_descendants_atomic(me_activity.id):
        activity = ctx.kernel_find_activity_atomic(activity_id)
        if isinstance(activity, AgentActivity) and activity.emitter_id == me_activity.id:
            return activity
    return None


def _task_message(ctx, task_text, attachments, author):
    message = Message(((TextChunk(task_text),) if task_text else ()) + tuple(attachments or ()), author=author)
    message.meta.set(AREA_SEMILOCAL, TASK_KEY, True)
    tool = ctx.kernel_find_activity_atomic(author) if author is not None else None
    caller = ctx.kernel_find_activity_atomic(tool.emitter_id) if tool is not None and tool.emitter_id else None
    if caller is not None and caller.meta.find_visible(HIDE_FROM_KEY)[1] is True:
        message.meta.set(AREA_GLOBAL, HIDE_FROM_KEY, True)
    elif tool is not None and tool.emitter_id is not None:
        message.meta.set(AREA_GLOBAL, FROM_KEY, tool.emitter_id.value)
    return message


async def finish_existing(ctx, agent_id, task_text, attachments, *, author=None):
    """Доложить задачу рождённому потомку, если её ещё нет → положили ли."""
    if not task_text and not attachments:
        return False
    if ctx.kernel_find_messages_atomic(agent_id, TASK_KEY, None, False):
        return False
    ctx.kernel_add_message_atomic(agent_id, _task_message(ctx, task_text, attachments, author))
    return True


def aim(provider, model, generation_params):
    changes = dict(generation_params)
    for name, key in AIM:
        value = {'provider': provider, 'model': model}[name]
        if value:
            changes[key] = value
    return changes


async def adjust_async(ctx, agent_id, changes):
    """Регулировка инференса по процедуре 060 → заметка для ответа или `None`."""
    if not changes:
        return None
    if not ctx.kernel_module_exists_atomic(INFERENCE):
        return await texts.say(ctx, 'aim_not_applied', reason=await texts.say(ctx, 'aim_no_inference'))
    functions = {item.name: item for item in ctx.kernel_get_module_public_functions_atomic(INFERENCE)}
    function = functions.get(ADJUST)
    if function is None or function.function_class != FUNCTION_ATOMIC:
        return await texts.say(ctx, 'aim_not_applied', reason=await texts.say(ctx, 'aim_no_inference'))
    try:
        ctx.kernel_call_module_function_atomic(INFERENCE, ADJUST, agent_id, changes)
    except ValueError as error:
        return await texts.say(ctx, 'aim_not_applied', reason=error)
    return None


async def _create(role, task, provider, model, attachments, generation_params, additional_roles, extra_text=None):
    ctx, me_activity = state.CTX, me()
    params, refusal = parse_generation_params(generation_params)
    if refusal is not None:
        return await texts.say(ctx, 'refused_generation_params', reason=refusal)
    additional, refusal = await parse_additional(additional_roles)
    if refusal is not None:
        return refusal
    extra = None
    if extra_text is not None:
        rights_list, refusal = parse_extra_rights(ctx, extra_text)
        if refusal is not None:
            return await texts.say(ctx, 'refused_extra_rights', reason=refusal)
        extra = await assemble.extra_rights_async(ctx, rights_list, author=me_activity.id)
    existing = _existing_child(ctx, me_activity)
    changes = aim(provider, model, params)
    # Окно модели будущего агента — до рождения (решение архитектора 23.10, В1): роль ложится при рождении под это
    # окно; поставленная позже в живую ленту от имени тула, она будила бы агента без задачи.
    window_size = window.of_agent(ctx, existing.id) if existing is not None else window.of_child(ctx, me_activity.id,
                                                                                                    changes)
    try:
        built = await assemble.build_async(ctx, role, {'task': task} if task else None, author=me_activity.id,
                                           additional=additional, window=window_size)
    except RoleBuildError as error:
        return await texts.say(ctx, 'refused_role', reason=error)
    if built.standalone and (extra is not None or attachments):
        return await texts.say(ctx, 'refused_role', reason='standalone roles require a text task without extra rights')
    task_text = await task_text_async(ctx, built, task) if task else None
    if existing is not None:
        answer(me_activity, await texts.say(ctx, 'created_before', agent=existing.id.value, role=built.name))
        await finish_existing(ctx, existing.id, task_text, attachments, author=me_activity.id)
        return None
    start = built.messages + (extra.messages if extra is not None else ())
    agent_id = ctx.kernel_create_agent_activity_atomic(me_activity.room_id, AgentActivityParams(start_messages=start))
    if extra is not None:
        grants.warn_duplicates(ctx, agent_id)                # доп-права — стартовыми сообщениями, мимо Grant-API
    notes = [note for note in (await adjust_async(ctx, agent_id, changes),) if note]
    key = 'created' if task or attachments else 'created_no_task'
    text = await texts.say(ctx, key, agent=agent_id.value, role=built.name)
    if extra is not None and extra.only_direct:
        notes.append(await texts.say(ctx, 'extra_useless', tools=', '.join(extra.only_direct)))
    if extra is not None and extra.unknown:
        notes.append(await texts.say(ctx, 'extra_unknown', tools=', '.join(extra.unknown)))
    # Ответ — в свою ленту ДО задачи (110 §5, решение архитектора 23.10): без задачи субагент молчит, поэтому всё, что он
    # пришлёт, пока тул жив, ляжет после «агент создан» и уйдёт вызвавшему вместо него; тело завершается без значения.
    answer(me_activity, '\n'.join([text] + notes))
    if task or attachments:
        await finish_existing(ctx, agent_id, task_text, attachments, author=me_activity.id)
    return None


async def task_text_async(ctx, built, task):
    """Текст задачи: `task_in_prose` — задача уже в прозе, будит нейтральное стартовое."""
    return await texts.say(ctx, 'start') if built.task_in_prose else task


async def create_agent(role, task=None, provider=None, model=None, attachments=(), generation_params=None,
                       additional_roles=None):
    return await _create(role, task, provider, model, attachments, generation_params, additional_roles)


async def create_agent_extended(role, extra_rights, task=None, provider=None, model=None, attachments=(),
                                generation_params=None, additional_roles=None):
    return await _create(role, task, provider, model, attachments, generation_params, additional_roles,
                         extra_rights)


DESCRIPTION = {
    'ru': 'Создать агента в своей комнате: роль (что он умеет), задача (будит его), по желанию прицел модели и вложения. '
          'Возвращает id агента. Его ответ придёт к тебе сам — ждать и опрашивать не нужно; написать ему — send_message.',
    'en': 'Create an agent in your room: a role (what it can do), a task (wakes it up), optionally a model aim and '
          'attachments. Returns the agent id. Its answer comes to you by itself — no need to wait or poll; to write to '
          'it, use send_message.'}
#: Хвост описаний тулов создания агента: анонсы ролей, отфильтрованные правом (резолвер `public/describe.py`).
ANNOUNCES = {'ru': '\nРоли, доступные тебе:\n{{role_announces}}', 'en': '\nRoles available to you:\n{{role_announces}}'}


def described(extra=None):
    """Описание тула создания агента: база, своя добавка, анонсы ролей последними."""
    return {language: DESCRIPTION[language] + ((' ' + extra[language]) if extra else '') + ANNOUNCES[language]
            for language in DESCRIPTION}

TOOLS = (
    (dict(name='create_agent', aliases=('spawn_agent',), description=described(), arguments=ARGUMENTS, group=None,
          external=True, required=True, meta=(('roles.required_grant_constraints', ('attachments',)),),
          default_timeout=TIMEOUT), create_agent),
    (dict(name='create_agent_extended',
          description=described({'ru': 'Плюс доп-права агенту (слабые: работают при сильном праве выше).',
                                 'en': 'Plus extra rights for the agent (weak: they work only with a strong right '
                                       'above).'}),
          arguments=ARGUMENTS[:1] + (EXTRA_RIGHTS,) + ARGUMENTS[1:], group='roles', external=True, required=False,
          meta=(('only_direct_resolution', True),), default_timeout=TIMEOUT), create_agent_extended),
)
