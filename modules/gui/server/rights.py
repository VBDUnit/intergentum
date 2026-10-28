# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Права GUI-активности (арх gui, справочный блок «Папка `.gui`», §13 — канон v26.95, v26.97).

Права человека — права GUI-активности: то, что приходит ей по родословной от поднявшего, плюс права, которые gui при
первом старте `launch_gui` выдаёт себе сам:
- на свои тулы `[rights].tools` (только зарегистрированные: механики нет — нет и права) — «можно всё» по каждому
  аргументу схемы (`const.true`);
- на тулы модулей из их `.gui/rights/` — списки прав в формате секции `tools:` файла роли, только на тулы самого модуля
  (проверено при скане).

Сообщения-права строит модуль ролей — `roles_build_rights(права, strong=…)` по обязательной процедуре (модуля или
функции нет — прав нет). Кладёт их в свою ленту сам gui; автор — тот, кто поднял GUI (автором права не может быть его
получатель). У GUI без эмиттера (её поднял старт системы) автор — служебный `universe` дверью ядра
`kernel_add_universe_message_atomic` (v26.97); двери в ядре нет — прав нет, с оповещением.

Сила — `[rights].strength`: `strong` / `weak` / `room_root` (по умолчанию: корень своей комнаты — сильные, иначе —
слабые); передаётся только аргументом `strong`. Права своих тулов и каждого файла модуля строятся отдельными вызовами:
битый файл одного модуля (`ValueError` модуля ролей) не лишает прав остальных — WARNING `gui.gui_file_invalid`."""
from kernel.entities.message import Message
from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
from kernel.notifications import SEVERITY_WARNING
from kernel.tools import ToolNotFoundError

from modules.gui import state

ROLES = 'roles'
BUILD = 'roles_build_rights'
UNIVERSE_DOOR = 'kernel_add_universe_message_atomic'
STRONG, WEAK, ROOM_ROOT = 'strong', 'weak', 'room_root'
OWN = 'gui'


def own_right(info):
    """Право «можно всё» на тул — в формате секции `tools:` файла роли."""
    return {'tool': info.name,
            'arguments': {argument.name: {'constraint': 'assert: const.true\n'} for argument in info.arguments}}


def strong(ctx, activity_id):
    """Сильное ли право по `[rights].strength`."""
    strength = state.SETTINGS.rights.strength
    if strength == STRONG:
        return True
    if strength == WEAK:
        return False
    return ctx.kernel_get_activity_info_atomic(activity_id).is_root


def _build_class(ctx):
    """Шаги 1–2 процедуры: модуль ролей загружен и функция есть → её класс; иначе `None`."""
    if not ctx.kernel_module_exists_atomic(ROLES):
        return None
    return next((info.function_class for info in ctx.kernel_get_module_public_functions_atomic(ROLES)
                 if info.name == BUILD), None)


async def _build(ctx, function_class, rights, is_strong):
    if function_class == FUNCTION_ASYNC:
        return await ctx.kernel_call_module_function_async(ROLES, BUILD, list(rights), strong=is_strong)
    if function_class == FUNCTION_ATOMIC:
        return ctx.kernel_call_module_function_atomic(ROLES, BUILD, list(rights), strong=is_strong)
    return ctx.kernel_call_module_function_non_atomic(ROLES, BUILD, list(rights), strong=is_strong)


def _signed(message, author):
    """Свободное сообщение-право от модуля ролей → то же сообщение от автора-поднявшего (автор ставится при рождении
    сообщения, поэтому — копия: чанки по ссылке, мета пара в пару)."""
    copy = Message(tuple(message.chunks_non_atomic()), author=author)
    for key, value in message.meta.pairs():
        copy.meta.set(key.area, key.name, value)
    return copy


def _own_rights(ctx):
    out = []
    for name in state.SETTINGS.rights.tools:
        try:
            out.append(own_right(ctx.kernel_get_tool_info_atomic(name)))
        except ToolNotFoundError:
            continue                                      # механики нет — права нет
    return out


async def grant(ctx, activity_id):
    """Выдать себе права → сколько сообщений-прав легло в ленту (нет модуля ролей или двери автора — 0)."""
    function_class = _build_class(ctx)
    if function_class not in (FUNCTION_ASYNC, FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC):
        return 0                                          # модуля ролей нет — прав нет (канон v26.83)
    emitter = ctx.kernel_get_activity_info_atomic(activity_id).emitter_id
    if emitter is None and not hasattr(ctx, UNIVERSE_DOOR):
        # CANON-QUESTION: дверь ядра `kernel_add_universe_message_atomic` (v26.97) в коде ядра ещё нет — GUI, которую
        # поднял старт системы, подписать права некому; прав нет, оповещение — чтобы это было видно.
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.gui_file_invalid',
                                 {'module': OWN, 'file': 'rights', 'reason': 'нет двери ядра для автора universe'})
        return 0
    is_strong = strong(ctx, activity_id)
    batches = [(OWN, '[rights].tools', _own_rights(ctx))]
    # Права модулей — из скана `.gui`; GUI, поднятая стартом системы, приходит сюда раньше, чем он кончился.
    await state.SCANNED.wait(lambda: ctx.kernel_find_activity_atomic(activity_id) is not None)
    contributions = state.CONTRIBUTIONS
    batches += [(module, name, rights) for module, name, rights in (contributions.rights if contributions else ())]
    count = 0
    for module, name, rights in batches:
        if not rights:
            continue
        try:
            messages = await _build(ctx, function_class, rights, is_strong)
        except ValueError as error:
            ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.gui_file_invalid',
                                     {'module': module, 'file': f'rights/{name}', 'reason': str(error)})
            continue
        for message in messages:
            if emitter is None:
                getattr(ctx, UNIVERSE_DOOR)(activity_id, message)
            else:
                ctx.kernel_add_message_atomic(activity_id, _signed(message, emitter))
            count += 1
    return count


async def grant_tools(ctx, activity_id, tools, *, strong=True):
    """Права «можно всё» на свои тулы `tools` в ленту активности `activity_id` — для тулов модуля gui, которые сами
    печатают вызовы (`ask_user` → `set_attention`): тот же путь, что у GUI-активности (модуль ролей по обязательной
    процедуре, автор — эмиттер, у активности без эмиттера — `universe`). → сколько сообщений-прав легло (0 — прав нет)."""
    function_class = _build_class(ctx)
    if function_class not in (FUNCTION_ASYNC, FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC):
        return 0
    rights = []
    for name in tools:
        try:
            rights.append(own_right(ctx.kernel_get_tool_info_atomic(name)))
        except ToolNotFoundError:
            continue
    if not rights:
        return 0
    emitter = ctx.kernel_get_activity_info_atomic(activity_id).emitter_id
    if emitter is None and not hasattr(ctx, UNIVERSE_DOOR):
        return 0
    try:
        messages = await _build(ctx, function_class, rights, strong)
    except ValueError as error:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.gui_file_invalid',
                                 {'module': OWN, 'file': 'rights (tools)', 'reason': str(error)})
        return 0
    for message in messages:
        if emitter is None:
            getattr(ctx, UNIVERSE_DOOR)(activity_id, message)
        else:
            ctx.kernel_add_message_atomic(activity_id, _signed(message, emitter))
    return len(messages)
