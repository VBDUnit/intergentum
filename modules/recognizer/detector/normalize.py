# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Нормализации «узор → колея» (арх модуля §5а; письмо канонической сессии 21.10): формат, не ложащийся в колею,
приводится к ней перед разбором. Правила — строки настроек `[[detector.normalizations]]`, здесь — только исполнитель:
новый формат вызова — строка настроек, не код.

Поля строки:
- `format` — имя формата: колея разобранного вызова (трасса, образец правильного вызова);
- `pattern` — узор начала участка тем же языком, что `name_templates` локализаторов: `{name}` — имя тула, `{any}` —
  что угодно до следующего литерала; без `{name}` имя даёт колея (`call:` + Python-вызов);
- `to` — колея, к которой приводится остаток: `json` (остаток — объект аргументов), `python` (остаток — вызов),
  `yaml` (остаток — пары `pair`; значения — текст как есть, как в колее YAML);
- `quote` (для `json`) — ограничитель строк формата: между двумя — строка как есть (Gemma `<|"|>`);
- `bare_keys` (для `json`) — ключи без кавычек родные для формата, дефектом не считаются;
- `pair` (для `yaml`) — четыре маркера пары: ключ открыть, ключ закрыть, значение открыть, значение закрыть;
- `markers` — открывающие маркеры локализаторов, для которых формат родной; в чужом маркере — дефект чужого маркера;
- `defect` — вид дефекта, который правило ставит всегда (Python-аргументы в маркере Gemma).

Правило применимо, если узор совпал с началом участка и остаток начинается так, как ждёт колея (`{`, первый маркер
пары, `имя(`); первое применимое разбирает участок, его неудача — неудача участка (дальше по правилам не идёт:
формат узнан). Поиск — буквальный, регулярок от настроек нет."""
import dataclasses

from modules.recognizer.detector import loose_json, pycall
from modules.recognizer.detector.model import (DEFECT_KINDS, FAIL_SYNTAX, FAIL_TRUNCATED, FOREIGN_MARKER,
                                               GLUED_ARGUMENTS, TRAILING_TEXT, Defect, ParseFailure)

TO_JSON = 'json'
TO_PYTHON = 'python'
TO_YAML = 'yaml'
_TARGETS = (TO_JSON, TO_PYTHON, TO_YAML)
_NAME_CHARS = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-')
_KEY_START = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_$')
_KEY_BODY = _KEY_START | frozenset('0123456789-')
_WHITESPACE = ' \t\r\n'


class NormalizationError(ValueError):
    """Строка `[[detector.normalizations]]` не по форме — модуль не грузится."""


@dataclasses.dataclass(frozen=True)
class Normalization:
    format: str
    parts: tuple                                # узор, разобранный на литералы и слоты
    to: str
    quote: str
    bare_keys: bool
    pair: tuple
    markers: frozenset
    defect: str

    @classmethod
    def build(cls, row):
        where = f'[[detector.normalizations]] «{row.format}»'
        if not row.format:
            raise NormalizationError('[[detector.normalizations]]: у правила нет имени формата')
        if not row.pattern:
            raise NormalizationError(f'{where}: пустой узор')
        if row.to not in _TARGETS:
            raise NormalizationError(f'{where}: колея «{row.to}» не из {_TARGETS}')
        if row.to == TO_YAML and (len(row.pair) != 4 or not all(row.pair)):
            raise NormalizationError(f'{where}: колее yaml нужны четыре маркера пары, дано {row.pair}')
        if row.to != TO_YAML and row.pair:
            raise NormalizationError(f'{where}: маркеры пары — только у колеи yaml')
        if row.to != TO_JSON and (row.quote or row.bare_keys):
            raise NormalizationError(f'{where}: quote и bare_keys — только у колеи json')
        if row.defect and row.defect not in DEFECT_KINDS:
            raise NormalizationError(f'{where}: вид дефекта «{row.defect}» неизвестен')
        return cls(row.format, parse_pattern(row.pattern, where), row.to, row.quote, row.bare_keys, tuple(row.pair),
                   frozenset(row.markers), row.defect)

    @property
    def glue(self):
        """Маркер открытия значения формата пар — по нему оценщик расклеивает аргументы по схеме тула (`unglue`)."""
        return self.pair[2] if self.to == TO_YAML else None

    def apply(self, text, marker, budget, max_nesting):
        """Участок → `[(имя, аргументы, дефекты)]`, если правило применимо; иначе `None`."""
        matched = match_pattern(text.strip(), self.parts)
        if matched is None:
            return None
        name, rest = matched
        rest = rest.lstrip(_WHITESPACE)
        if self.to == TO_JSON:
            if name is None or not rest.startswith('{'):
                return None
            calls = [self._json(name, rest, budget, max_nesting)]
        elif self.to == TO_PYTHON:
            if not _python_call_start(rest):
                return None
            calls = [pycall.decode_one(rest, budget, max_nesting)]
        else:
            if name is None or not rest.startswith(self.pair[0]):
                return None
            calls = [(name, self._pairs(rest, budget), ())]
        extra = ()
        if self.defect:
            extra += (Defect(self.defect),)
        if marker not in self.markers:
            extra += (Defect(FOREIGN_MARKER, self.format),)
        return [(call_name, arguments, tuple(defects) + extra) for call_name, arguments, defects in calls]

    def _json(self, name, rest, budget, max_nesting):
        source = self._as_json(rest, budget)
        value, end, defects = loose_json.parse(source, 0, budget, max_nesting)
        if not isinstance(value, dict):
            raise ParseFailure(FAIL_SYNTAX, 'аргументы — не объект')
        if source[end:].strip():
            defects = defects + (Defect(TRAILING_TEXT),)
        return name, tuple((str(key), item) for key, item in value.items()), defects

    def _as_json(self, text, budget):
        """Строки формата (`quote`) — в строки JSON с экраном, родные ключи без кавычек (`bare_keys`) — в кавычки;
        строки JSON, написанные моделью, копируются как есть."""
        out = []
        i = 0
        expect_key = False
        while i < len(text):
            budget.charge()
            if self.quote and text.startswith(self.quote, i):
                end = text.find(self.quote, i + len(self.quote))
                if end < 0:
                    raise ParseFailure(FAIL_TRUNCATED, f'строка {self.format} оборвана')
                out.append(loose_json.dump(text[i + len(self.quote):end]))
                i = end + len(self.quote)
                expect_key = False
                continue
            ch = text[i]
            if ch in '"\'':
                end = _string_end(text, i, budget)
                out.append(text[i:end])
                i = end
                expect_key = False
                continue
            if self.bare_keys and expect_key and ch in _KEY_START:
                j = i
                while j < len(text) and text[j] in _KEY_BODY:
                    j += 1
                k = j
                while k < len(text) and text[k] in _WHITESPACE:
                    k += 1
                if k < len(text) and text[k] == ':':
                    out.append(loose_json.dump(text[i:j]))
                    i = j
                    expect_key = False
                    continue
            if ch in '{,':
                expect_key = True
            elif ch not in _WHITESPACE:
                expect_key = False
            out.append(ch)
            i += 1
        return ''.join(out)

    def _pairs(self, text, budget):
        """Пары `ключ — значение` маркерами `pair`. Закрывающий маркер значения внутри значения — значение, если за
        ним не идёт следующая пара или конец (правило «грамматически допустимого продолжения»)."""
        key_open, key_close, value_open, value_close = self.pair
        arguments = []
        i = 0
        while True:
            budget.charge()
            at = text.find(key_open, i)
            if at < 0:
                break
            key_end = text.find(key_close, at)
            if key_end < 0:
                raise ParseFailure(FAIL_TRUNCATED, 'ключ оборван')
            key = text[at + len(key_open):key_end].strip()
            opened = text.find(value_open, key_end)
            if opened < 0:
                raise ParseFailure(FAIL_TRUNCATED, 'значение без открывающего маркера')
            start = opened + len(value_open)
            close = self._value_close(text, start, budget)
            if close < 0:
                raise ParseFailure(FAIL_TRUNCATED, 'значение оборвано')
            arguments.append((key, text[start:close]))
            i = close + len(value_close)
        return tuple(arguments)

    def _value_close(self, text, start, budget):
        key_open, value_close = self.pair[0], self.pair[3]
        i = start
        while True:
            budget.charge()
            close = text.find(value_close, i)
            if close < 0:
                return -1
            rest = text[close + len(value_close):].lstrip(_WHITESPACE)
            if not rest or rest.startswith(key_open):
                return close
            i = close + 1


def build(rows):
    return tuple(Normalization.build(row) for row in rows)


def unglue(arguments, schema_names, token):
    """Склейка соседних аргументов формата пар — только по схеме (арх §5а «Починки как у серверов»; Tumble-Code #813):
    значение, в хвосте которого приклеен ключ следующего аргумента (`…path<arg_value>src/main.js`), расклеивается,
    если этот ключ — аргумент схемы тула, ещё не названный в вызове; иначе значение остаётся как есть.
    → `(аргументы, дефекты)`."""
    present = {key for key, _ in arguments}
    out = []
    defects = []
    for key, value in arguments:
        if isinstance(value, str) and token in value:
            head, _, tail = value.rpartition(token)
            for candidate in schema_names:
                if candidate not in present and head.endswith(candidate):
                    out.append((key, head[:-len(candidate)].rstrip('\n')))
                    out.append((candidate, tail))
                    present.add(candidate)
                    defects.append(Defect(GLUED_ARGUMENTS, candidate))
                    break
            else:
                out.append((key, value))
            continue
        out.append((key, value))
    return tuple(out), tuple(defects)


def parse_pattern(pattern, where):
    """Узор → кортеж частей `('lit', текст)` / `('slot', 'name'|'any')`."""
    parts = []
    rest = pattern
    while rest:
        at = rest.find('{')
        if at < 0:
            parts.append(('lit', rest))
            break
        if at > 0:
            parts.append(('lit', rest[:at]))
        close = rest.find('}', at)
        slot = rest[at + 1:close] if close > at else ''
        if slot not in ('name', 'any'):
            raise NormalizationError(f'{where}: в узоре «{pattern}» слот «{{{slot}}}» — только {{name}} и {{any}}')
        parts.append(('slot', slot))
        rest = rest[close + 1:]
    return tuple(parts)


def match_pattern(text, parts):
    """Узор с начала текста → `(имя или None, остаток)`; не совпал — `None`."""
    i = 0
    name = None
    for position, (kind, value) in enumerate(parts):
        if kind == 'lit':
            if not text.startswith(value, i):
                return None
            i += len(value)
        elif value == 'name':
            j = i
            while j < len(text) and text[j] in _NAME_CHARS:
                j += 1
            if j == i:
                return None
            name = text[i:j]
            i = j
        else:
            following = parts[position + 1][1] if position + 1 < len(parts) else None
            if following is None:
                i = len(text)
            else:
                at = text.find(following, i)
                if at < 0:
                    return None
                i = at
    return name, text[i:]


def _python_call_start(text):
    j = 0
    while j < len(text) and (text[j] in _NAME_CHARS):
        j += 1
    return j > 0 and j < len(text) and text[j] == '('


def _string_end(text, i, budget):
    quote = text[i]
    j = i + 1
    while j < len(text):
        budget.charge()
        if text[j] == '\\':
            j += 2
            continue
        if text[j] == quote:
            return j + 1
        j += 1
    raise ParseFailure(FAIL_TRUNCATED, 'строка оборвана')

