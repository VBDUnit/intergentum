# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`create_agent_room` — комнатный тул с корнем-агентом (ТЗ 2.5 §2.9; решение архитектора 22.10 Ро4 — без правки ядра).

Тела у тула нет: тело комнаты — ядерный ждун, ответ комнаты — ответ корня. Функция настройки корня `configure` ядро
зовёт под своим замком сразу после создания пустого корня (третий случай чужого кода под замком — правила синхронных
обработчиков: ни актов, ни ожиданий, ни тяжёлого). Поэтому она ничего не собирает: ставит задачу модуля с id корня и
аргументами и отвечает «да» — у комнаты всегда есть корень, пустой на мгновение. Задача собирает набор вне замка и
кладёт его в пустую ленту корня одной операцией, затем регулировка, затем задача — как `create_agent` (§2.8). Ошибка
(роли нет, файл битый, триада, параметры) — текст ошибки в ленту корня и снос комнаты (смерть корня — смерть
комнаты), наружу уходит этот текст.

Снимок в окне «комната есть, набора нет»: при вливании модуль запоминает восстановленные корни комнат своего тула, по
«загрузка снимка кончилась» задача доделывает те, чья лента пуста, по аргументам из записи комнаты. В процессной
комнате функция настройки и задача исполняются в ребёнке — там свой модуль ролей и свои файлы."""
from kernel.activities.errors import ActivityNotFoundError
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.tools import RoomAgentRootCreateParameters
from modules.roles import grants, state, texts
from modules.roles.build import assemble
from modules.roles.build.errors import RoleBuildError
from modules.roles.tools import agents
from modules.roles.tools.common import argument, parse_additional

NAME = 'create_agent_room'


def configure_agent_room(agent, **arguments):
    """Функция настройки корня — под замком ядра: только постановка задачи модуля."""
    state.CTX.kernel_spawn_task_non_atomic(setup_async, agent.id, dict(arguments), name='roles.agent_room')
    return True


async def _fail(ctx, root_id, text, epoch):
    """Ошибка настройки: текст в ленту корня и снос комнаты (корень отдельно не сносится — его смерть и есть смерть
    комнаты, ядро сносит их вместе); лента комнаты — лента корня, наружу уходит этот текст."""
    if state.EPOCH.get() != epoch:
        return None
    root = ctx.kernel_find_activity_atomic(root_id)
    if root is None:
        return None                                      # комнату уже снесли — сообщать некому
    try:
        ctx.kernel_add_message_atomic(root_id, Message((TextChunk(text),)))
        ctx.kernel_delete_room_long_atomic(root.room_id)
    except ActivityNotFoundError:
        pass                                             # комнату уже снесли — сообщать некому


async def setup_async(root_id, arguments):
    """Набор → регулировка → задача в ленту корня. Набор кладётся заменой по `role_filepath` (не нашлось — в начало):
    настройка и доделка после снимка, сошедшиеся на одном корне, дают один набор, а не два. Задача прошлой жизни мира
    (эпоха сдвинулась загрузкой снимка) ничего не пишет."""
    ctx = state.CTX
    epoch = state.EPOCH.get()
    await ctx.kernel_wait_world_resumed_async()
    params, refusal = agents.parse_generation_params(arguments.get('generation_params'))
    if refusal is not None:
        return await _fail(ctx, root_id, await texts.say(ctx, 'refused_generation_params', reason=refusal), epoch)
    additional, refusal = await parse_additional(arguments.get('additional_roles'))
    if refusal is not None:
        return await _fail(ctx, root_id, refusal, epoch)
    task = arguments.get('task')
    try:
        built = await assemble.build_async(ctx, arguments.get('role'), {'task': task} if task else None,
                                           additional=additional)
    except RoleBuildError as error:
        return await _fail(ctx, root_id, await texts.say(ctx, 'refused_role', reason=error), epoch)
    if built.standalone:
        text = await texts.say(ctx, 'refused_role', reason='standalone roles require an ordinary child agent')
        return await _fail(ctx, root_id, text, epoch)
    if state.EPOCH.get() != epoch:
        return None
    try:
        grants.replace_role_pack(ctx, root_id, built.messages)
        notes = await agents.adjust_async(ctx, root_id, agents.aim(arguments.get('provider'), arguments.get('model'),
                                                                   params))
        task_text = await agents.task_text_async(ctx, built, task) if task else None
        await agents.finish_existing(ctx, root_id, task_text, arguments.get('attachments') or ())
    except ActivityNotFoundError:
        return None                                      # корень снесли, пока собирали: комнаты больше нет
    if notes:
        ctx.kernel_add_message_atomic(root_id, Message((TextChunk(notes),)))
    return None


def on_agent_created(payload):
    """Рождение агента при вливании снимка (`restored`) — кандидат на доделку (синхронно: только запомнить)."""
    if payload.activity_id is not None and payload.restored:
        state.RESTORED_ROOTS.set(payload.activity_id, True)
    return None


def on_snapshot_loading(payload):
    state.EPOCH.increment()
    state.RESTORED_ROOTS.clear()
    return None


def on_snapshot_loaded(payload):
    roots = tuple(state.RESTORED_ROOTS.keys_snapshot())
    state.RESTORED_ROOTS.clear()
    if roots:
        state.CTX.kernel_spawn_task_non_atomic(complete_async, state.CTX, roots, name='roles.agent_room_complete')
    return None


async def complete_async(ctx, roots):
    """Доделка после снимка: корень комнаты этого тула с пустой лентой — настроить заново по записи комнаты."""
    for root_id in roots:
        info = ctx.kernel_find_activity_atomic(root_id)
        if info is None or info.room_id is None or ctx.kernel_get_feed_messages_non_atomic(root_id):
            continue
        room = ctx.kernel_get_activity_info_atomic(info.room_id)
        if getattr(room, 'tool_name', None) != NAME or getattr(room, 'root_activity_id', None) != root_id:
            continue
        await setup_async(root_id, dict(room.arguments))


TOOL = dict(
    name=NAME,
    description={language: text + agents.ANNOUNCES[language] for language, text in {
        'ru': 'Создать агента в отдельной комнате: роль (что он умеет), задача (будит его), по желанию прицел модели и '
              'вложения, изоляция комнаты. Тул живёт, пока живёт комната, и отвечает ответом агента — дожидаться не '
              'нужно, ответ придёт сам.',
        'en': 'Create an agent in a separate room: a role (what it can do), a task (wakes it up), optionally a model '
              'aim, attachments and the room isolation. The tool lives as long as the room and answers with the agent '
              'answer — no need to wait for it, the answer comes by itself.'}.items()},
    arguments=agents.ARGUMENTS + (argument('isolation', 'изоляция комнаты: local или process',
                                           'room isolation: local or process', optional=True),),
    root=RoomAgentRootCreateParameters(configure=configure_agent_room, isolation_argument='isolation', allow_local=True,
                                       allow_process=True, allow_container=False),
    group='roles', required=False, default_timeout=0)
