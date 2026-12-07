# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Подсказка при выключенной автозагрузке: проба имеющихся прав, без чтения файла."""

from kernel.entities.activity import ToolLaunchParams
from kernel.tools import ToolArgumentsError, ToolDisabledError, ToolNotFoundError
from modules.recognizer.launch import check
from modules.recognizer.rights import body, machine


def _can_read(turn, tool_name, arguments):
    """True/False — результат проверки, None — ограничения требуют обычного запуска."""
    ctx = turn.ctx
    found = ctx.kernel_find_tool_atomic(tool_name, False)
    if found is None:
        return False
    tool = found[0]
    verdict = machine.decide(ctx, tool, turn.rights, turn.aliases)
    if not verdict.allowed:
        return False
    try:
        given = ctx.kernel_validate_tool_call_atomic(ToolLaunchParams(tool.name, arguments))
    except (ToolArgumentsError, ToolDisabledError, ToolNotFoundError):
        return False
    rights = check.refs_of(verdict.rights)
    link = check.CheckLink(tool.name, given, rights, check.defaults_of(ctx, tool.name, given))
    checked, allowed, _ = check.check_sync(ctx, turn.activity_id, (link,), cached_only=True, prospective=True)
    if checked:
        return allowed
    # Даже при холодном кеше право должно задавать ограничения на переданные аргументы.
    missing = {name for name, _ in given}
    for right in rights:
        missing.difference_update(body.constrained_names(ctx, right, missing))
        if not missing:
            return None
    return False


def for_disabled(turn, path):
    readers = (('read_binary_file', (('path', path),), 'read_binary_file'),
               ('read_file', (('mode', 'attachment'), ('path', path)), 'read_file(mode=attachment)'))
    possible = []
    for tool, arguments, label in readers:
        allowed = _can_read(turn, tool, arguments)
        if allowed is True:
            return 'refused.paths_use_reader', {'reader': label}
        if allowed is None:
            possible.append(label)
    if possible:
        return 'refused.paths_try_reader', {'readers': ' or '.join(possible)}
    return 'refused.paths_disabled', {}
