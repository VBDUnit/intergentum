# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Подтверждённые циклы с обязательными целями и альтернативами."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Dependency:
    targets: tuple
    require_all: bool = True

    def blocked_with(self, nodes):
        if self.require_all:
            return any(target in nodes for target in self.targets)
        return bool(self.targets) and all(target in nodes for target in self.targets)


def _components(edges):
    """Компоненты сильной связности итеративным алгоритмом Косарайю."""
    reverse = {vertex: [] for vertex in edges}
    for vertex, targets in edges.items():
        for target in targets:
            reverse[target].append(vertex)
    visited = set()
    order = []
    for vertex in edges:
        stack = [(vertex, False)]
        while stack:
            current, leaving = stack.pop()
            if leaving:
                order.append(current)
            elif current not in visited:
                visited.add(current)
                stack.append((current, True))
                stack.extend((target, False) for target in edges[current])
    visited.clear()
    for vertex in reversed(order):
        if vertex in visited:
            continue
        component = set()
        stack = [vertex]
        while stack:
            current = stack.pop()
            if current not in visited:
                visited.add(current)
                component.add(current)
                stack.extend(reverse[current])
        yield component


def cycles(dependencies):
    """Группа остаётся циклом, если каждый участник заблокирован даже при выполнении внешних целей."""
    pending = [set(dependencies)]
    while pending:
        nodes = pending.pop()
        if not nodes:
            continue
        edges = {source: tuple(target for target in dependencies[source].targets if target in nodes)
                 for source in nodes}
        for group in _components(edges):
            if len(group) == 1:
                source = next(iter(group))
                if source not in edges[source]:
                    continue
            blocked = {source for source in group if dependencies[source].blocked_with(group)}
            if blocked == group:
                yield frozenset(group)
            elif blocked:
                pending.append(blocked)
