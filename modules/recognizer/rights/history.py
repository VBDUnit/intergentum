# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сведения о тулах и утверждениях для подсказки по зафиксированной позиции."""
from dataclasses import dataclass

from kernel.action_context import KERNEL_IDENTITY, current_identity
from kernel.rules.errors import HistoricalFactsUnavailable
from kernel.snapshots.position import Position
from modules.recognizer import state
from modules.recognizer.launch.common import ONLY_DIRECT_KEY


def capture(ctx):
    kernel_hash, full_render = ctx.kernel_get_rules_history_settings_atomic()
    tools = {
        tool.name: (tool.aliases, dict(tool.meta).get(ONLY_DIRECT_KEY) is True,
                    tuple((arg.name, arg.optional, arg.default) for arg in tool.arguments))
        for tool in ctx.kernel_get_tools_atomic()
    }
    assertions = {rule.name: (rule.owner, rule.is_async) for rule in ctx.kernel_get_assertions_atomic()}
    return dict(kernel_hash=kernel_hash, full_render=full_render, tools=tools, assertions=assertions,
                allow_aliases=state.SETTINGS.detector.allow_aliases, deny_lethal_triad=state.SETTINGS.triad.deny_lethal_triad)


@dataclass(frozen=True, slots=True)
class _Argument:
    name: str
    optional: bool
    default: str | None


@dataclass(frozen=True, slots=True)
class _Tool:
    name: str
    meta: tuple
    arguments: tuple


class HistoricalWorld(Position):
    def __init__(self, ctx, value):
        catalog = value.get('recognizer')
        if catalog is None:
            raise HistoricalFactsUnavailable('нет сведений о правах и реестрах для этой позиции')
        kernel_hash, _ = ctx.kernel_get_rules_history_settings_atomic()
        if catalog['kernel_hash'] != kernel_hash:
            raise HistoricalFactsUnavailable('версия движка правил отличается от записанной')
        super().__init__(value)
        self.now = value['time']
        self.full_render = catalog['full_render']
        self.allow_aliases = catalog['allow_aliases']
        self.deny_lethal_triad = catalog['deny_lethal_triad']
        self._tools = catalog['tools']
        self._aliases = {alias: name for name, (aliases, _direct, _args) in self._tools.items() for alias in aliases}
        self._assertions = catalog['assertions']
        self._module_hashes = value['module_hashes']
        self._current_hashes = ctx.kernel_get_module_hashes_atomic()
        self._feeds = {}

    def _feed(self, activity):
        # Видимость локальной меты сообщения зависит от текущего читателя.
        key = current_identity(), activity.id
        if key not in self._feeds:
            self._feeds[key] = super()._feed(activity)
        return self._feeds[key]

    def find_tool(self, spelling, include_aliases=False):
        name = spelling.casefold() if isinstance(spelling, str) else None
        by_alias = name not in self._tools and include_aliases
        if by_alias:
            name = self._aliases.get(name)
        if name not in self._tools:
            return None
        _aliases, direct, arguments = self._tools[name]
        return _Tool(name, ((ONLY_DIRECT_KEY, direct),), tuple(_Argument(*argument) for argument in arguments)), by_alias

    def check_definition(self, assertion):
        if self._assertions.get(assertion.name) != (assertion.owner, assertion.is_async):
            raise HistoricalFactsUnavailable(f'определение утверждения {assertion.name} отличается от записанного')

    def check_version(self, name):
        definition = self._assertions.get(name)
        if definition is None:
            raise HistoricalFactsUnavailable(f'нет записанного определения утверждения {name}')
        owner, _ = definition
        if owner != KERNEL_IDENTITY:
            recorded = self._module_hashes.get(owner)
            if recorded is None or recorded != self._current_hashes.get(owner):
                raise HistoricalFactsUnavailable(f'не подтверждена версия утверждения {name}')

    def check_assertion(self, assertion):
        self.check_definition(assertion)
        if not assertion.history_safe:
            raise HistoricalFactsUnavailable(f'утверждение {assertion.name} не поддерживает исторический прогон')
        self.check_version(assertion.name)
