# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Детектор вызовов (ТЗ 2.3 §2.5, справочный блок арх §3–§4): зоны → маркерные локализаторы → ReAct →
самолокализация по остатку → разбор участка подсказанной колеёй → отчёт.

Детектор не знает реестра тулов: `known(имя)` — вопрос «есть ли такой тул» от вызывающего (самолокализация без
известного имени кандидата не даёт — защита от примеров данных). Выбор тула, похожесть и права — дальше по
конвейеру. Неизменяем после сборки, читается из обработчиков без замков; на одном тексте исход всегда один."""
import bisect
import dataclasses
import re

from modules.recognizer.detector import dialects, loose_json, loose_yaml, normalize, pycall
from modules.recognizer.detector.model import (DOUBLE_SERIALIZED, FAIL_NO_NAME, FAIL_SYNTAX, FAIL_TRUNCATED, FENCE,
                                               FOREIGN_MARKER, MISSING_CLOSE_TAG, MISSING_OPEN, TRAILING_TEXT,
                                               ZONE_FENCE, ZONE_FENCE_WRAPPER, ZONE_PLAIN, ZONE_THINKING_CLOSED,
                                               Attempt, DecodedCall, Defect, ParseFailure, Report, StepBudget)
from modules.recognizer.detector.zones import FENCE_MARK, FIELD_THINKING, ZoneMapper, zone_of

HINT_ANY = 'any'
HINT_JSON = 'json'
HINT_JSON_ARGS = 'json_args'
HINT_XML_INVOKE = 'xml_invoke'
HINT_MISTRAL = 'mistral'
HINT_NORMALIZED = 'normalized'                  # участок разбирают только нормализации (Gemma)
HINT_PYTHON = 'python'
HINT_YAML = 'yaml'

#: Колеи, родные для подсказки `any` (`<tool_call>`: Hermes/Qwen — JSON, Qwen3-Coder — XML функций); родные маркеры
#: нормализаций (GLM — пары) названы в их строках настроек.
_NATIVE_ANY = frozenset(('json', 'xml_function'))
_ARGUMENT_KEYS = ('arguments', 'parameters', 'args', 'input', 'params')
#: Постоянный шаблон в коде (плашка п.5): имя с точками перед `(` — кандидат колеи Python.
_PYTHON_CALL = re.compile(r'(?<![\w.])([A-Za-z_][\w]*(?:\.[A-Za-z_][\w]*)*)\(')
_NAME_CHARS = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-')


@dataclasses.dataclass(frozen=True)
class Localizer:
    open: str
    closes: tuple
    hint: str
    templates: tuple
    reliability: str


class Detector:
    def __init__(self, localizers, thinking_pairs, normalizations, *, max_steps_per_region, max_steps_per_message,
                 max_nesting):
        self._localizers = tuple(Localizer(row.open, tuple(row.close), row.format_hint, tuple(row.name_templates),
                                           row.reliability) for row in localizers if row.open)
        self._normalizations = normalize.build(normalizations)
        #: Колея формата пар → маркер открытия значения (склейку расклеивает оценщик по схеме тула).
        self._glue = {rule.format: rule.glue for rule in self._normalizations if rule.glue is not None}
        self._zones = ZoneMapper(thinking_pairs)
        #: Маркеры размышления — не текст после вызова (утёкший `</think>` между вызовами, трасса jungle).
        self._thinking_marks = tuple(mark for pair in thinking_pairs for mark in pair if mark)
        self._region_steps = max_steps_per_region
        self._message_steps = max_steps_per_message
        self._nesting = max_nesting

    # --- вход ---

    def detect(self, segments, known):
        """Сегменты сообщения (`Segment`) → `Report`. Бюджет сообщения исчерпан — остаток не сканируется."""
        calls = []
        attempts = []
        budget = StepBudget(self._message_steps)
        texts = [segment for segment in segments if segment.text]
        for position, segment in enumerate(texts):
            thinking = None
            if segment.field == FIELD_THINKING:
                thinking = not any(later.field != FIELD_THINKING and later.text.strip() for later in texts[position + 1:])
            try:
                self._segment(segment, thinking, known, budget, calls, attempts)
            except ParseFailure:
                break                                 # бюджет сообщения: дальше не сканируем
        calls.sort(key=lambda call: (call.segment, call.span[0]))
        attempts.sort(key=lambda attempt: (attempt.segment, attempt.span[0]))
        return Report(tuple(calls), tuple(attempts))

    def _segment(self, segment, thinking, known, budget, calls, attempts):
        text = segment.text
        zones = self._zones.map(text, thinking)
        taken = TakenSpans()
        found = []
        mine = len(attempts)
        for localizer in self._localizers:
            self._localize(text, localizer, known, budget, taken, found, attempts, segment.index)
        self._react(text, known, budget, taken, found)
        self._self_localize(text, known, budget, taken, found)
        # Потуга в закрытом размышлении — пересказ, не вызов (ТЗ контракта §2.3): ни отказа, ни пометки.
        attempts[mine:] = [attempt for attempt in attempts[mine:]
                           if zone_of(zones, attempt.span[0], attempt.span[1]).kind != ZONE_THINKING_CLOSED]
        starts = sorted([span[0] for span, *_rest in found] + [attempt.span[0] for attempt in attempts[mine:]])
        for span, reliability, items, track, marker in found:
            # Маркер-фенс (```` ```tool_call ````) — сам маркер, а не блок кода вокруг вызова: его зона не в счёт.
            around = tuple(zone for zone in zones if not (zone.kind == ZONE_FENCE and zone.start == span[0]))
            zone = zone_of(around, span[0], span[1])
            kind = zone.kind
            extra = ()
            if kind == ZONE_FENCE and text[zone.inner_start:zone.inner_end].strip() == text[span[0]:span[1]].strip() \
                    and len(items) == 1:
                kind = ZONE_FENCE_WRAPPER
                extra = (Defect(FENCE),)
            unaccounted = ''
            if track == 'yaml' and marker is None and kind in (ZONE_PLAIN, ZONE_FENCE_WRAPPER):
                after = zone.end if kind == ZONE_FENCE_WRAPPER else span[1]
                unaccounted = self._unaccounted(text, after, starts)
            for name, arguments, defects in items:
                calls.append(DecodedCall(name, tuple(arguments), tuple(defects) + extra, segment.index, span, kind,
                                         reliability, segment.call_id, track, marker, self._glue.get(track),
                                         unaccounted))

    def _unaccounted(self, text, after, starts):
        """Текст после вызова колеи без терминатора до следующей находки (вызов или потуга) или конца сегмента: без
        маркеров размышления и пробелов (ТЗ контракта вызова §1). Колея `tool: <имя>` конца не имеет — по строкам
        не отличить продолжение значения без отступа от прозы после вызова; не угадываем: текст есть — вызов не
        исполняется, модель узнаёт, сколько и что осталось вне аргументов."""
        end = next((start for start in starts if start >= after), len(text))
        gap = text[after:end]
        for mark in self._thinking_marks:
            gap = gap.replace(mark, '')
        return gap.strip()

    # --- маркерные локализаторы ---

    def _localize(self, text, localizer, known, budget, taken, found, attempts, index):
        i = 0
        while True:
            budget.charge()
            at = text.find(localizer.open, i)
            if at < 0:
                return
            i = at + len(localizer.open)
            if _inside(taken, at):
                continue
            start = at + len(localizer.open)
            end, close_len, defects = self._region_end(text, start, localizer)
            span = (at, end + close_len)
            taken.add(span)
            region = text[start:end]
            try:
                track, items = self._decode_region(region, localizer, known)
            except ParseFailure as failure:
                attempts.append(Attempt(index, span, failure.reason, localizer.reliability))
                continue
            items = [(name, arguments, tuple(item_defects) + defects) for name, arguments, item_defects in items]
            marker = (localizer.open, localizer.closes[0] if localizer.closes else '')
            found.append((span, localizer.reliability, items, track, marker))
            i = span[1]

    @staticmethod
    def _region_end(text, start, localizer):
        """Конец участка — ПОСЛЕДНИЙ закрывающий до следующего такого же открывающего (или до конца текста):
        закрывающий тег внутри значения аргумента (GLM пишет `</tool_call>` в `content`) участок не обрывает.
        Закрывающих нет — до следующего открывающего или конца текста (у маркеров без закрывающего — штатно,
        иначе дефект)."""
        again = text.find(localizer.open, start)
        limit = len(text) if again < 0 else again
        best = None
        best_len = 0
        for close in localizer.closes:
            at = text.rfind(close, start, limit)
            if at >= 0 and (best is None or at > best):
                best, best_len = at, len(close)
        if best is None:
            defects = (Defect(MISSING_CLOSE_TAG, localizer.closes[0]),) if localizer.closes else ()
            return limit, 0, defects
        return best, best_len, ()

    def _decode_region(self, region, localizer, known):
        budget = StepBudget(self._region_steps)
        name = None
        if localizer.templates:
            name, region = _apply_templates(region, localizer.templates)
        if localizer.hint == HINT_JSON_ARGS:
            if name is None:
                raise ParseFailure(FAIL_NO_NAME)
            body, _ = _strip_fence(region)
            if not body.strip():
                return HINT_JSON_ARGS, [(name, (), ())]
            value, end, defects = loose_json.parse(body, _first_non_space(body), budget, self._nesting)
            if not isinstance(value, dict):
                raise ParseFailure(FAIL_SYNTAX, 'аргументы — не объект')
            if body[end:].strip():
                defects = defects + (Defect(TRAILING_TEXT),)
            return HINT_JSON_ARGS, [(name, _pairs(value), defects)]
        if localizer.hint == HINT_MISTRAL:
            calls = dialects.decode_mistral(region, budget, self._nesting)
            if calls is not None:
                out = []
                for call_name, value, defects in calls:
                    if not isinstance(value, dict):
                        raise ParseFailure(FAIL_SYNTAX, 'аргументы — не объект')
                    out.append((call_name, _pairs(value), defects))
                return HINT_MISTRAL, out
            return HINT_JSON, self._decode_json(region, budget)
        if localizer.hint == HINT_NORMALIZED:
            found = self._normalized(region, localizer.open, budget)
            if found is None:
                raise ParseFailure(FAIL_SYNTAX, 'ни одна нормализация не подошла')
            return found
        if localizer.hint == HINT_XML_INVOKE:
            return HINT_XML_INVOKE, self._decode_invokes(region, budget)
        if localizer.hint == HINT_JSON:
            return HINT_JSON, self._decode_json(region, budget)
        if localizer.hint == HINT_PYTHON:
            return HINT_PYTHON, pycall.decode_many(region, budget, self._nesting)
        if localizer.hint == HINT_YAML:
            return HINT_YAML, loose_yaml.parse_documents(region, budget, self._nesting)
        return self._decode_any(region, localizer.open, known, budget)

    def _decode_any(self, region, marker, known, budget):
        body, fenced = _strip_fence(region)
        extra = (Defect(FENCE),) if fenced else ()
        stripped = body.strip()
        if not stripped:
            raise ParseFailure(FAIL_SYNTAX, 'пусто')
        found = self._normalized(stripped, marker, budget)
        if found is not None:
            track, items = found
        else:
            track, items = self._any_track(stripped, known, budget)
            if track not in _NATIVE_ANY:
                extra = extra + (Defect(FOREIGN_MARKER, track),)
        return track, [(name, arguments, tuple(defects) + extra) for name, arguments, defects in items]

    def _any_track(self, stripped, known, budget):
        if stripped[0] in '{[':
            return 'json', self._decode_json(stripped, budget)
        if '<function=' in stripped:
            return 'xml_function', [dialects.decode_xml_function(stripped, budget, self._nesting)]
        if '<invoke name=' in stripped:
            return 'xml_invoke', self._decode_invokes(stripped, budget)
        if stripped.startswith(loose_yaml.NAME_KEY + ':'):
            return 'yaml', loose_yaml.parse_documents(stripped, budget, self._nesting)
        if stripped.startswith('<'):
            named = dialects.decode_xml_function_name_tag(stripped, known, budget, self._nesting)
            if named is not None:
                return 'xml_function', [named]
            return 'xml', [dialects.decode_xml_generic(stripped, known, budget, self._nesting)]
        if _PYTHON_CALL.match(stripped):
            return 'python', pycall.decode_many(stripped, budget, self._nesting)
        raise ParseFailure(FAIL_SYNTAX, 'формат не узнан')

    def _normalized(self, text, marker, budget):
        """Первая применимая нормализация (арх §5а) → `(формат, вызовы)`; ни одна не подошла — `None`."""
        for rule in self._normalizations:
            calls = rule.apply(text, marker, budget, self._nesting)
            if calls is not None:
                return rule.format, calls
        return None

    def _decode_invokes(self, region, budget):
        out = []
        i = 0
        while True:
            at = region.find('<invoke name=', i)
            if at < 0:
                break
            end = region.find('</invoke>', at)
            stop = len(region) if end < 0 else end + len('</invoke>')
            out.append(dialects.decode_xml_invoke(region[at:stop], budget, self._nesting))
            i = stop
        if not out:
            raise ParseFailure(FAIL_SYNTAX, 'нет <invoke')
        return out

    def _decode_json(self, text, budget):
        """JSON вызова (объект, массив или несколько значений через `;` у Llama) → вызовы."""
        out = []
        i = _first_non_space(text)
        while True:
            value, end, defects = loose_json.parse(text, i, budget, self._nesting)
            out.extend(_calls_of(value, defects, budget, self._nesting))
            rest = text[end:].lstrip()
            if rest.startswith(';'):
                i = end + text[end:].find(';') + 1
                if not text[i:].strip():
                    break
                continue
            if rest:
                out = [(name, arguments, tuple(item_defects) + (Defect(TRAILING_TEXT),))
                       for name, arguments, item_defects in out]
            break
        if not out:
            raise ParseFailure(FAIL_NO_NAME)
        return out

    # --- ReAct ---

    def _react(self, text, known, budget, taken, found):
        i = 0
        while True:
            budget.charge()
            at = text.find('Action:', i)
            if at < 0:
                return
            i = at + len('Action:')
            if (at > 0 and text[at - 1] != '\n') or _inside(taken, at):
                continue
            line_end = text.find('\n', at)
            if line_end < 0:
                continue
            name = text[at + len('Action:'):line_end].strip()
            if text.find('Action Input:', line_end) != line_end + 1 or known(name) is None:
                continue
            body_start = line_end + 1 + len('Action Input:')
            next_line = text.find('\nObservation:', body_start)
            end = len(text) if next_line < 0 else next_line
            body = text[body_start:end].strip()
            try:
                if body.startswith('{'):
                    value, _, defects = loose_json.parse(body, 0, StepBudget(self._region_steps), self._nesting)
                    arguments = _pairs(value) if isinstance(value, dict) else ()
                else:
                    arguments, defects = (('#0', body),) if body else (), ()
            except ParseFailure:
                continue
            span = (at, end)
            taken.add(span)
            found.append((span, None, [(name, arguments, defects)], 'react', None))

    # --- самолокализация ---

    def _self_localize(self, text, known, budget, taken, found):
        self._missing_openers(text, budget, taken, found)
        self._yaml(text, known, budget, taken, found)
        self._json(text, known, budget, taken, found)
        self._python(text, known, budget, taken, found)
        self._xml(text, known, budget, taken, found)

    def _missing_openers(self, text, budget, taken, found):
        for opener, closer, decode, track in (('<function=', '</function>', dialects.decode_xml_function, 'xml_function'),
                                              ('<invoke name=', '</invoke>', dialects.decode_xml_invoke, 'xml_invoke')):
            i = 0
            while True:
                budget.charge()
                at = text.find(opener, i)
                if at < 0:
                    break
                i = at + len(opener)
                if _inside(taken, at):
                    continue
                end = text.find(closer, at)
                stop = len(text) if end < 0 else end + len(closer)
                try:
                    name, arguments, defects = decode(text[at:stop], StepBudget(self._region_steps), self._nesting)
                except ParseFailure:
                    continue
                span = (at, stop)
                taken.add(span)
                found.append((span, None, [(name, arguments, defects + (Defect(MISSING_OPEN),))], track, None))
                i = stop

    def _yaml(self, text, known, budget, taken, found):
        lines = text.split('\n')
        offsets = []
        position = 0
        for line in lines:
            offsets.append(position)
            position += len(line) + 1
        index = 0
        while index < len(lines):
            budget.charge()
            line = lines[index]
            if line.startswith(loose_yaml.NAME_KEY + ':') and not _inside(taken, offsets[index]):
                name = line[len(loose_yaml.NAME_KEY) + 1:].strip().strip('"\'')
                if name and known(name) is not None:
                    end = loose_yaml.block_end(lines, index, known)
                    start = offsets[index]
                    stop = offsets[end - 1] + len(lines[end - 1])
                    try:
                        items = loose_yaml.parse_documents(text[start:stop], StepBudget(self._region_steps), self._nesting)
                    except ParseFailure:
                        index += 1
                        continue
                    span = (start, stop)
                    taken.add(span)
                    found.append((span, None, items, 'yaml', None))
                    index = end
                    continue
            index += 1

    def _json(self, text, known, budget, taken, found):
        i = 0
        while True:
            budget.charge()
            at = text.find('{', i)
            if at < 0:
                return
            i = at + 1
            if _inside(taken, at):
                continue
            end = loose_json.balanced_end(text, at, budget, self._nesting)
            if end is None:
                continue
            try:
                region_budget = StepBudget(self._region_steps)
                value, _, defects = loose_json.parse(text, at, region_budget, self._nesting)
                items = _calls_of(value, defects, region_budget, self._nesting)
            except ParseFailure:
                continue
            items = [item for item in items if known(item[0]) is not None]
            if not items:
                i = end
                continue
            span = (at, end)
            taken.add(span)
            found.append((span, None, items, 'json', None))
            i = end

    def _python(self, text, known, budget, taken, found):
        for match in _PYTHON_CALL.finditer(text):
            budget.charge()
            at = match.start()
            if _inside(taken, at) or known(match.group(1)) is None:
                continue
            end = pycall.call_end(text, match.end() - 1, budget, self._nesting)
            if end is None:
                continue
            try:
                items = [pycall.decode_one(text[at:end], StepBudget(self._region_steps), self._nesting)]
            except ParseFailure:
                continue
            span = (at, end)
            taken.add(span)
            found.append((span, None, items, 'python', None))

    def _xml(self, text, known, budget, taken, found):
        i = 0
        while True:
            budget.charge()
            at = text.find('<', i)
            if at < 0:
                return
            i = at + 1
            if _inside(taken, at):
                continue
            j = at + 1
            while j < len(text) and text[j] in _NAME_CHARS:
                j += 1
            name = text[at + 1:j]
            if not name or j >= len(text) or text[j] != '>' or known(name) is None:
                continue
            close = text.find(f'</{name}>', j)
            if close < 0:
                continue
            stop = close + len(name) + 3
            try:
                items = [dialects.decode_xml_generic(text[at:stop], known, StepBudget(self._region_steps),
                                                       self._nesting)]
            except ParseFailure:
                continue
            span = (at, stop)
            taken.add(span)
            found.append((span, None, items, 'xml', None))
            i = stop


# --- помощники ---

class TakenSpans:
    """Занятые участки сегмента — то, что уже стало вызовом или потугой: объединение полуинтервалов `[начало,
    конец)`, хранимое непересекающимися отрезками по возрастанию. Участки вкладываются и перекрываются (самолокализация
    начинает участок до уже найденного маркера), «внутри занятого» — по объединению. Проверка — двоичный поиск:
    тысячи участков в сообщении не делают детекцию квадратичной. Живёт внутри одного вызова `detect`."""

    __slots__ = ('_starts', '_ends')

    def __init__(self):
        self._starts = []
        self._ends = []

    def covers(self, position):
        at = bisect.bisect_right(self._starts, position) - 1
        return at >= 0 and position < self._ends[at]

    def add(self, span):
        start, end = span
        if end <= start:
            return
        left = bisect.bisect_left(self._ends, start)            # первый отрезок, кончающийся не раньше начала
        right = bisect.bisect_right(self._starts, end)           # первый отрезок, начинающийся позже конца
        if left < right:
            start = min(start, self._starts[left])
            end = max(end, self._ends[right - 1])
        self._starts[left:right] = [start]
        self._ends[left:right] = [end]


def _inside(taken, position):
    return taken.covers(position)


def _first_non_space(text):
    i = 0
    while i < len(text) and text[i] in ' \t\r\n':
        i += 1
    if i >= len(text):
        raise ParseFailure(FAIL_TRUNCATED, 'пусто')
    return i


def _strip_fence(text):
    """Markdown-блок вокруг содержимого маркера → (содержимое, был ли блок)."""
    stripped = text.strip()
    if stripped.startswith(FENCE_MARK):
        line_end = stripped.find('\n')
        if line_end > 0:
            body = stripped[line_end + 1:]
            if body.rstrip().endswith(FENCE_MARK):
                body = body.rstrip()[:-len(FENCE_MARK)]
            return body, True
    return text, False


def _apply_templates(region, templates):
    """Шаблон имени из начала участка: `{name}` — символы имени, `{any}` — до следующего литерала (разбор узора —
    общий с нормализациями)."""
    for template in templates:
        matched = normalize.match_pattern(region, normalize.parse_pattern(template, f'шаблон имени «{template}»'))
        if matched is not None and matched[0] is not None:
            return matched
    raise ParseFailure(FAIL_NO_NAME, 'имя по шаблону не извлечено')


def _pairs(value):
    return tuple((str(key), item) for key, item in value.items())


def _calls_of(value, defects, budget, nesting):
    """Объект или массив JSON вызова → `[(имя, аргументы, дефекты)]` (имя — как написала модель)."""
    if isinstance(value, list):
        out = []
        for item in value:
            out.extend(_calls_of(item, defects, budget, nesting))
        return out
    if not isinstance(value, dict):
        return []
    if isinstance(value.get('tool_calls'), list):
        return _calls_of(value['tool_calls'], defects, budget, nesting)
    if isinstance(value.get('function'), dict):
        return _calls_of(value['function'], defects, budget, nesting)
    name = value.get('name', value.get('tool_name'))
    if isinstance(name, str) and name:
        for key in _ARGUMENT_KEYS:
            if key in value:
                return [_with_arguments(name, value[key], defects, budget, nesting)]
        return [(name, (), defects)]
    tool = value.get('tool')
    if isinstance(tool, str) and tool:
        return [(tool, tuple((key, item) for key, item in value.items() if key != 'tool'), defects)]
    return []


def _with_arguments(name, arguments, defects, budget, nesting):
    """Аргументы вызова; строка с объектом внутри — двойная сериализация (разбор в том же бюджете участка)."""
    if isinstance(arguments, dict):
        return name, _pairs(arguments), defects
    if isinstance(arguments, str):
        stripped = arguments.strip()
        if not stripped:
            return name, (), defects
        if stripped.startswith('{'):
            value, end, inner = loose_json.parse(stripped, 0, budget, nesting)
            if isinstance(value, dict) and not stripped[end:].strip():
                return name, _pairs(value), defects + inner + (Defect(DOUBLE_SERIALIZED),)
        raise ParseFailure(FAIL_SYNTAX, 'аргументы — строка, но не объект')
    if arguments is None:
        return name, (), defects
    raise ParseFailure(FAIL_SYNTAX, 'аргументы — не объект')
