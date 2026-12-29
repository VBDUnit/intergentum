# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Проход по разобранному шаблону — один рекурсивный, слева направо (арх 040 §6.4; записка §2, §5).

Написан один раз — генератором: встретив `{{#iif}}`, он отдаёт наружу запрос вердикта и продолжает с ответом.
Драйвер попытки синхронного рендера отвечает синхронной проверкой дерева, драйвер асинхронного — `await`; так у
прохода нет двух копий. Значения инертны: подставленный текст не разбирается как шаблон.
"""
import dataclasses
from kernel.render import lod

from kernel.render import parser as ast
from kernel.render.converters import to_text
from kernel.render.errors import RenderMissingKeyError, RenderValueTypeError
from kernel.render.serotonin import Serotonin

MISSING = ast.MISSING
_NOW_FIELDS = frozenset(('date', 'time', 'datetime', 'iso', 'weekday', 'unix', 'zone'))
_WEEKDAYS = {'ru': ('понедельник', 'вторник', 'среда', 'четверг', 'пятница', 'суббота', 'воскресенье'),
             'en': ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')}


@dataclasses.dataclass(frozen=True, slots=True)
class VerdictRequest:
    """Запрос драйверу: вердикт дерева `node.tree` для значения `value` (`NOT_PROVIDED`, если значения нет)."""

    node: object
    value: object


@dataclasses.dataclass(slots=True)
class _Frame:
    value: object
    index: object = None
    key: object = None


class RenderState:
    """Состояние одного прохода: опции, бюджет, вывод, генератор случайности, снимки внешних значений."""

    __slots__ = ('template', 'options', 'serotonin', 'out', 'random', 'globals', 'now', 'language', 'offset',
                 'not_provided')

    def __init__(self, template, options, random, globals_, now, language, not_provided):
        self.template = template
        self.options = options
        # Бюджет знает позицию текущей операции через само состояние — оно уже есть (R-04: раньше бюджет рождался
        # раньше состояния с замыканием на имя, которому значение присваивалось строкой ниже).
        self.serotonin = Serotonin(options.serotonin, self._where)
        self.out = []
        self.random = random
        self.globals = globals_
        self.now = now
        self.language = language
        self.offset = 0
        self.not_provided = not_provided

    def _where(self):
        """`(строка, столбец)` текущей операции — для ошибки исчерпанного бюджета."""
        return self.template.position(self.offset)


def _descend(value, segments):
    for segment in segments:
        if isinstance(value, dict):
            if segment not in value:
                return MISSING
            value = value[segment]
        elif isinstance(value, (list, tuple)) and segment.isdigit() and int(segment) < len(value):
            value = value[int(segment)]
        else:
            return MISSING
    return value


def _now_field(now, field, language):
    if field == 'date':
        return now.strftime('%Y-%m-%d')
    if field == 'time':
        return now.strftime('%H:%M:%S')
    if field == 'datetime':
        return now.strftime('%Y-%m-%d %H:%M:%S')
    if field == 'iso':
        return now.isoformat()
    if field == 'zone':
        offset = now.strftime('%z')                      # «+0300» → «+03:00»: смещение пояса от UTC
        return f'{offset[:3]}:{offset[3:]}' if offset else ''
    if field == 'weekday':
        return _WEEKDAYS[language if language in _WEEKDAYS else 'en'][now.weekday()]
    return int(now.timestamp())


def resolve(state, path, scopes):
    known = state.options.known_values
    if known is not None and path.text in known:
        return known[path.text]
    kind = path.kind
    if kind == 'global':
        if not state.options.substitute_globals:
            return MISSING
        exists, value = state.globals.get(path.segments[0], (False, None))
        return _descend(value, path.segments[1:]) if exists else MISSING
    if kind == 'now':
        if not state.options.substitute_now or state.now is None or len(path.segments) != 1 \
                or path.segments[0] not in _NOW_FIELDS:
            return MISSING
        return _now_field(state.now, path.segments[0], state.language)
    if path.up >= len(scopes):
        return MISSING
    frame = scopes[-1 - path.up]
    if kind == 'index':
        return MISSING if frame.index is None else frame.index
    if kind == 'key':
        return MISSING if frame.key is None else frame.key
    return _descend(frame.value, path.segments)          # `this`, `root` и имя — один спуск от значения кадра


def _emit(state, text, level, value=None):
    state.serotonin.text(len(text), level, value)
    state.out.append(text)


def _items(value, state, node):
    if value is MISSING or value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [(item, index, None) for index, item in enumerate(value)]
    if isinstance(value, dict):
        return [(item, index, key) for index, (key, item) in enumerate(value.items())]
    if isinstance(value, (set, frozenset)):
        try:
            ordered = sorted(value)
        except TypeError:
            ordered = sorted(value, key=str)
        return [(item, index, None) for index, item in enumerate(ordered)]
    line, column = state.template.position(node.offset)
    raise RenderValueTypeError(f'{{{{#each {node.path.text}}}}}: значение типа {type(value).__name__} не обходится '
                               f'(допустимы список, кортеж, словарь, множество)', line, column)


def _choose(state, options):
    total = sum(weight for weight, _ in options)
    if total <= 0:
        return options[state.random.next_below(len(options))][1]
    point = state.random.next_u64() / 2 ** 64 * total
    for weight, nodes in options:
        if point < weight:
            return nodes
        point -= weight
    return next(nodes for weight, nodes in reversed(options) if weight > 0)


def render_nodes(state, nodes, level, scopes):
    """Генератор прохода: отдаёт `VerdictRequest`, получает вердикт (bool); вывод копится в `state.out`."""
    serotonin = state.serotonin
    for node in nodes:
        state.offset = node.offset
        if isinstance(node, ast.Text):
            _emit(state, node.text, level)
        elif isinstance(node, ast.Var):
            value = resolve(state, node.path, scopes)
            if value is MISSING:
                if node.default is not MISSING:
                    _emit(state, node.default, level)
                elif state.options.missing_policy == 'keep':
                    _emit(state, node.raw, level)
                elif state.options.missing_policy == 'empty':
                    _emit(state, '', level)
                else:
                    line, column = state.template.position(node.offset)
                    raise RenderMissingKeyError(f'значения «{node.path.text}» нет', line, column)
            else:
                text = to_text(value, state.options.converters, state.options.fallback_converter, state.language)
                _emit(state, text, level, value)
        elif isinstance(node, ast.If):
            serotonin.enter(level)
            value = resolve(state, node.path, scopes)
            if value is not MISSING and value:
                yield from render_nodes(state, node.body, level + 1, scopes)
            elif node.otherwise:
                serotonin.enter(level)
                yield from render_nodes(state, node.otherwise, level + 1, scopes)
        elif isinstance(node, ast.Each):
            serotonin.enter(level)
            serotonin.charge(1000 * level)
            items = _items(resolve(state, node.path, scopes), state, node)
            for item, index, key in items:
                serotonin.charge(20 * level)
                scopes.append(_Frame(item, index, key))
                try:
                    yield from render_nodes(state, node.body, level + 1, scopes)
                finally:
                    scopes.pop()
            if not items and node.otherwise:
                serotonin.enter(level)
                yield from render_nodes(state, node.otherwise, level + 1, scopes)
        elif isinstance(node, ast.Iif):
            serotonin.enter(level)
            for _ in range(node.tree.node_count if level else 0):
                serotonin.charge(10 * level)
            value = resolve(state, node.path, scopes)
            verdict = yield VerdictRequest(node, state.not_provided if value is MISSING else value)
            state.offset = node.offset
            if verdict:
                yield from render_nodes(state, node.body, level + 1, scopes)
            elif node.otherwise:
                serotonin.enter(level)
                yield from render_nodes(state, node.otherwise, level + 1, scopes)
        elif isinstance(node, ast.Lod):
            serotonin.enter(level)
            branches = node.branches
            chosen = branches[lod.index(state.options.lod, len(branches))]
            yield from render_nodes(state, chosen, level + 1, scopes)
        elif isinstance(node, ast.Variants):
            serotonin.enter(level)
            yield from render_nodes(state, _choose(state, node.options), level + 1, scopes)
        else:
            raise TypeError(f'неизвестный узел шаблона {type(node).__name__}')
