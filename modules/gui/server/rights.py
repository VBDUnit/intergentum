# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Права GUI-активности (арх gui §5, справочный блок «Папка `.gui`», §13 — канон v26.82–v26.84).

Права человека — права GUI-активности: то, что приходит ей по родословной от поднявшего, плюс права, которые gui при
первом старте `launch_gui` выдаёт себе сам **через модуль ролей** — его публичной функцией `roles_set_tool_grant` по
обязательной процедуре (модуля ролей или функции нет — прав нет):
- на свои тулы `[rights].tools` (только зарегистрированные: механики нет — нет и права) — «можно всё» по каждому
  аргументу схемы (`const.true`);
- на тулы модулей из их `.gui/rights/` — готовые права, только на тулы самого модуля (проверено при скане); текст
  проверяет распознаватель (`recognizer_parse_right`; распознавателя или функции нет — прав нет).

Сила — `[rights].strength`: `strong` / `weak` (`extended_tool`) / `room_root` (по умолчанию: GUI-активность — корень
своей комнаты получает сильные, иначе — слабые; права проверяются в пределах комнаты). Сила передаётся только
аргументом `extended` функции ролей, никогда текстом."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.modules import FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
from kernel.notifications import SEVERITY_WARNING
from kernel.tools import ToolNotFoundError

from modules.gui import state

ROLES = 'roles'
RECOGNIZER = 'recognizer'
SET_GRANT = 'roles_set_tool_grant'
PARSE_RIGHT = 'recognizer_parse_right'
MODE = 'upsert'
TABOOS = ('untrusted', 'confidential', 'external')
STRONG, WEAK, ROOM_ROOT = 'strong', 'weak', 'room_root'


def own_grant(info):
    """Право «можно всё» на тул — структурой права (ключи — как в тексте права приложения распознавателя)."""
    return {'tool': info.name, 'taboo_kept': list(TABOOS),
            'arguments': {argument.name: {'constraint': 'assert: const.true\n'} for argument in info.arguments}}


def extended(ctx, activity_id):
    """Слабое ли право по `[rights].strength`."""
    strength = state.SETTINGS.rights.strength
    if strength == STRONG:
        return False
    if strength == WEAK:
        return True
    return not ctx.kernel_get_activity_info_atomic(activity_id).is_root


def _function_class(ctx, module, name):
    """Шаги 1–2 процедуры: модуль загружен и функция есть → её класс; иначе `None`."""
    if not ctx.kernel_module_exists_atomic(module):
        return None
    for info in ctx.kernel_get_module_public_functions_atomic(module):
        if info.name == name:
            return info.function_class
    return None


def _call(ctx, module, name, function_class, *args, **kwargs):
    if function_class == FUNCTION_ATOMIC:
        return ctx.kernel_call_module_function_atomic(module, name, *args, **kwargs)
    return ctx.kernel_call_module_function_non_atomic(module, name, *args, **kwargs)


def _checked(ctx, module, text):
    """Право модуля проверено распознавателем → структура права (документ строгого YAML) или `None`."""
    parse_class = _function_class(ctx, RECOGNIZER, PARSE_RIGHT)
    if parse_class not in (FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC):
        return None                                               # распознавателя нет — прав нет (канон)
    message = Message((TextChunk(text),))
    message.meta.set(AREA_GLOBAL, 'type', 'tool')
    if _call(ctx, RECOGNIZER, PARSE_RIGHT, parse_class, message) is None:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.gui_file_invalid',
                                 {'module': module, 'file': 'rights', 'reason': 'распознаватель: не право'})
        return None
    documents = ctx.kernel_parse_strict_yaml_non_atomic(text)
    return documents[0]


def grant(ctx, activity_id):
    """Выдать себе права через модуль ролей → сколько прав выдано (нет модуля ролей — 0)."""
    set_class = _function_class(ctx, ROLES, SET_GRANT)
    if set_class not in (FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC):
        return 0                                                  # модуля ролей нет — прав нет (канон v26.83)
    weak = extended(ctx, activity_id)
    count = 0
    for name in state.SETTINGS.rights.tools:
        try:
            info = ctx.kernel_get_tool_info_atomic(name)
        except ToolNotFoundError:
            continue                                              # механики нет — права нет
        _call(ctx, ROLES, SET_GRANT, set_class, activity_id, info.name, own_grant(info), MODE, extended=weak)
        count += 1
    contributions = state.CONTRIBUTIONS
    for module, tool, text in (contributions.rights if contributions is not None else ()):
        spec = _checked(ctx, module, text)
        if spec is None:
            continue
        _call(ctx, ROLES, SET_GRANT, set_class, activity_id, tool, spec, MODE, extended=weak)
        count += 1
    return count
