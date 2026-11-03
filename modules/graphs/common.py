# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общее тулов модуля: своя активность, разбор id, вызовы Grant-API модуля ролей по обязательной процедуре (060 §9:
загружен? функция есть и класс тот? — на месте каждого вызова; по функции на каждую чужую функцию)."""
from kernel.entities.activity import RoomActivity
from kernel.entities.identifiers import AgentActivityId, Identifier, IdentifierError, ToolActivityId
from kernel.modules import FUNCTION_ASYNC, FUNCTION_NON_ATOMIC
from kernel.tools import ToolArgument
from modules.graphs import state, texts

MODULE = 'graphs'
ROLES = 'roles'
RECOGNIZER = 'recognizer'
CHECK_CALL = 'recognizer_check_tool_call'
TARGETS = 'recognizer_tool_targets'
EXTEND = 'roles_extend_tool_argument_limit'
RETRACT = 'roles_retract_tool_argument_limit'
ACTIVITY_KINDS = (AgentActivityId, ToolActivityId)
NOOP_KEY = 'tool_noop'


class RolesMissing(LookupError):
    """Модуля ролей или его функции нет — права раздавать некому (честная деградация: отказ текстом)."""


def argument(name, ru, en, *, kind='text', optional=False, default=None):
    return ToolArgument(name, kind, {'ru': ru, 'en': en}, optional=optional, default=default)


def me():
    """Своя инструментальная активность (тело тула, навык `tools` §8)."""
    return state.CTX.kernel_get_current_activity_atomic()


def parse_id(value):
    """Текст → id агента или тула: `(id, None)` либо `(None, текст отказа)`."""
    text = value if isinstance(value, str) else str(value)
    try:
        return Identifier.parse(text.strip(), expected=ACTIVITY_KINDS), None
    except IdentifierError as error:
        return None, texts.refusal('bad_id', text=value, error=error)


def alive(activity_id):
    """Живая активность по id → `(активность, None)` либо `(None, отказ)`; комната — отказ."""
    found = state.CTX.kernel_find_activity_atomic(activity_id)
    if found is None:
        return None, texts.refusal('not_alive', id=activity_id.value)
    if isinstance(found, RoomActivity):
        return None, texts.refusal('is_room', id=activity_id.value)
    return found, None


def _roles_function(name, expected):
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic(ROLES):
        raise RolesMissing(name)
    if not any(info.name == name and info.function_class == expected
               for info in ctx.kernel_get_module_public_functions_atomic(ROLES)):
        raise RolesMissing(name)


async def roles_extend_async(activity_id, tool, argument_name, value, others):
    """Разрешить активности ещё адресата (режим значения); отказ ролей — `ValueError` с причиной."""
    _roles_function(EXTEND, FUNCTION_ASYNC)
    return await state.CTX.kernel_call_module_function_async(ROLES, EXTEND, activity_id, tool, argument_name, value,
                                                             others)


def roles_retract(activity_id, tool, argument_name, value):
    """Отозвать раздачу расширения → `RetractOutcome` ролей (`status`, `reason`)."""
    _roles_function(RETRACT, FUNCTION_NON_ATOMIC)
    return state.CTX.kernel_call_module_function_non_atomic(ROLES, RETRACT, activity_id, tool, argument_name, value)


def recognizer_allows(activity_id, tool, arguments):
    """Пропустил бы распознаватель такой вызов сейчас → `True` / `False`; распознавателя нет или проверить нельзя
    (асинхронные узлы) — `None`: ответ неизвестен, а не «нельзя»."""
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic(RECOGNIZER):
        return None
    if not any(info.name == CHECK_CALL and info.function_class == FUNCTION_NON_ATOMIC
               for info in ctx.kernel_get_module_public_functions_atomic(RECOGNIZER)):
        return None
    verdict = ctx.kernel_call_module_function_non_atomic(RECOGNIZER, CHECK_CALL, activity_id, tool, arguments)
    return verdict['allowed'] if verdict['checked'] else None


def recognizer_targets(activity_id, tool, argument_name, candidates):
    """Кого из кандидатов активность вправе указать аргументом тула (по её правам) → кортеж значений id; распознавателя
    нет — пусто (честно: «никого»)."""
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic(RECOGNIZER):
        return ()
    if not any(info.name == TARGETS and info.function_class == FUNCTION_NON_ATOMIC
               for info in ctx.kernel_get_module_public_functions_atomic(RECOGNIZER)):
        return ()
    found = ctx.kernel_call_module_function_non_atomic(RECOGNIZER, TARGETS, activity_id, tool, argument_name,
                                                      tuple(candidates))
    return tuple(item.value if hasattr(item, 'value') else str(item) for item in found)


def other_arguments(tool):
    """Ограничения прочим аргументам тула отправки при создании права: право выдаёт код модуля (самовыдача по воле
    вызвавшего тула), его смысл — только адресат; остальное — любое значение."""
    found = state.CTX.kernel_find_tool_atomic(tool, False)
    if found is None:
        return None
    info = found[0]
    return {item.name: {'assert': 'const.true'} for item in info.arguments if item.name != TARGET_ARGUMENT}


TARGET_ARGUMENT = 'target_activity_id'
