# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов каскада сквозных контекстов (ТЗ 1.15 §2.7, §3 «1.15д»; записка §9.2).

Второго ядра в процессе быть не может, поэтому стороны проверяются порознь на канале в памяти: у **родителя**
дочерние миры изображает `Peer` на каналах вниз (видит команды каскада единицами, шлёт кадры ребёнка руками); у
**ребёнка** родителя изображает `Peer` на канале вверх (шлёт команды, ловит кадры). Настоящее дерево процессов —
стенд `tests/stand/snapshots/`.
"""
from kernel.channels.kinds import CaptureCommand, ChildFrame
from kernel.transport import KIND_OBJECT
from tests.contract.kernel.process_rooms._support import _ChannelsMixin
from tests.contract.kernel.snapshots._support import _SnapshotsMixin
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase, ToolsContractCase

__all__ = ('CascadeContractCase', 'CascadeAsyncContractCase', 'is_command', 'is_child_frame')


def is_command(action=None, context_id=None):
    def predicate(unit):
        value = unit.value
        return (unit.kind == KIND_OBJECT and isinstance(value, CaptureCommand)
                and (action is None or value.action == action)
                and (context_id is None or value.context_id == context_id))
    return predicate


def is_child_frame(kind=None, context_id=None):
    def predicate(unit):
        value = unit.value
        return (unit.kind == KIND_OBJECT and isinstance(value, ChildFrame)
                and (kind is None or value.kind == kind)
                and (context_id is None or value.context_id == context_id))
    return predicate


class _CascadeMixin(_SnapshotsMixin, _ChannelsMixin):
    def make_cascade_kernel(self, uplink=None, launch=None, **overrides):
        """Ядро с подсистемой снимков и каналами; `uplink` — протокол канала вверх (сторона ребёнка)."""
        from tests.contract.kernel.snapshots._support import WARNING_THRESHOLD, WATCHDOG_THRESHOLD
        overrides.setdefault('snapshot_module_state_warning', WARNING_THRESHOLD)
        overrides.setdefault('atomic_act_threshold', WATCHDOG_THRESHOLD)
        overrides.setdefault('tools_timeout_tick', 0.05)
        return self.make_channels_kernel(uplink=uplink, launch=launch, **overrides)

    @staticmethod
    def commands(peer, seconds=0.3):
        """Все команды каскада, пришедшие собеседнику за `seconds`, по порядку."""
        return [unit.value for unit in peer.units(seconds) if is_command()(unit)]

    @staticmethod
    async def commands_async(peer, seconds=0.3):
        return [unit.value for unit in await peer.units_async(seconds) if is_command()(unit)]


class CascadeContractCase(_CascadeMixin, ToolsContractCase):
    pass


class CascadeAsyncContractCase(_CascadeMixin, ToolsAsyncContractCase):
    pass
