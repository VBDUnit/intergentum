# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Перечисление процессов (арх §7): `list_my_processes` и `list_processes` — ветки одной функции `_listing`; пара
отличается только тем, фильтровать ли перечень по нашему дереву (DRY, арх §7).

Перечень — с потолком строк `[list].max_rows`: превышение обрезается с явной пометкой и INFO `list_truncated`.
Командные строки — только при `[list].include_command_line` (в чужой строке бывают ключи и токены)."""
from kernel.notifications import SEVERITY_INFO
from modules.process_manager import handle, state, texts, tree
from modules.process_manager.acts import process as acts
from modules.process_manager.tools.common import CONTEXT, OBSERVE_META, descriptor


def _handle_text(info):
    identity = tree.identity_of(info)
    return handle.to_text(identity) if identity is not None else texts.text('no_handle', pid=info.pid)


def _command(info):
    if not state.SETTINGS.list.include_command_line or info.start is None:
        return ''
    command = tree.act(acts.COMMAND_LINE_ACT).run(info.pid, info.start).value
    return texts.text('command_line', command=' '.join(command)) if command else ''


def _cut(tool, rows, total):
    limit = state.SETTINGS.list.max_rows
    if total <= limit:
        return rows
    state.CTX.kernel_notify_atomic(SEVERITY_INFO, 'process_manager.list_truncated',
                                   {'tool': tool, 'total': total, 'shown': limit})
    return rows[:limit] + [texts.text('truncated', shown=limit, total=total)]


async def _listing(tool, own_only):
    infos = await tree.snapshot()
    if own_only:
        root = tree.own_pid()
        ordered = tree.descendants(infos, root)
        limit = state.SETTINGS.list.max_rows
        rows = [texts.text('row', indent='  ' * (depth - 1), handle=_handle_text(infos[pid]), name=infos[pid].name,
                           extra=_command(infos[pid]))
                for pid, depth in ordered[:limit]]
        header = [texts.text('my_header', count=len(ordered))]
        if root in infos:
            header.append(texts.text('my_root', handle=_handle_text(infos[root]), name=infos[root].name))
        return '\n'.join(header + _cut(tool, rows, len(ordered)))
    ordered = sorted(infos.values(), key=lambda item: item.pid)
    limit = state.SETTINGS.list.max_rows
    rows = []
    for info in ordered[:limit]:
        parent = infos.get(info.parent) if info.parent else None
        extra = f' · {_handle_text(parent)}' if parent is not None else ''
        rows.append(texts.text('row', indent='', handle=_handle_text(info), name=info.name, extra=extra + _command(info)))
    header = texts.text('list_header', count=len(ordered), parent_column=texts.text('parent_column'))
    return '\n'.join([header] + _cut(tool, rows, len(ordered)))


async def list_my_processes(context=None):
    return await _listing('list_my_processes', True)


async def list_processes(context=None):
    return await _listing('list_processes', False)


TOOLS = (
    descriptor(list_my_processes,
               'Перечислить процессы, которые породила агентная система, и их потомков — только свои процессы. '
               'Для каждого — ручка, по которой к нему обращаются другие тулы.',
               'List the processes started by the agent system and their descendants — only its own processes. Each '
               'comes with a handle that other tools use to address it.',
               (CONTEXT,), OBSERVE_META, handle_note=False),
    descriptor(list_processes,
               'Перечислить все процессы на машине, включая чужие: программы человека и службы системы. Для каждого — '
               'ручка и ручка родителя. Право на этот тул — право видеть, чем занят человек за машиной.',
               'List all processes on the machine, including foreign ones: the person\'s programs and system services. '
               'Each comes with a handle and the parent handle. The right to this tool is the right to see what the '
               'person at the machine is doing.',
               (CONTEXT,), OBSERVE_META, handle_note=False),
)
