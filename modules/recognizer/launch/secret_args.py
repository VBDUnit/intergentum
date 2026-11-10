# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Секреты в ленте (ТЗ 2.3 §2.8; концепт «Секретные аргументы тулов»; вердикт 21.10, вопрос 2 (а)) — в том же синхронном
обработчике, до выхода из него: секрет обработчик не переживает ни при запуске, ни при отказе.

Секретные аргументы — по регистрации тула, которым вызов исполняется или которому отказано. У вызова без ошибок в его
участке заменяется только литерал значения, той же записью (сырой, экранированный по-JSON или по-XML), — модель видит
свою колею. Литерала нет или он неоднозначен (то же значение встречается в участке не только у секретов), у кривого
вызова — весь участок заменяется эталонным вызовом ядра с заглушками. Вне участка вызова текст не трогается: это слова
модели. Чанк меняется копией ядра (мета чанка — как была, с владельцами) и «сравнить и заменить» ядра."""
from kernel.activities import ContentComparison
from modules.recognizer import texts
from modules.recognizer.detector import loose_json

#: Сверка «содержимое не менялось» — тот же объект чанка: под замком обработчика она проходит с первого раза.
SAME_CHUNKS = ContentComparison(identity=True)
#: Экранирование XML для литерала значения внутри тегов.
XML_ESCAPES = (('&', '&amp;'), ('<', '&lt;'), ('>', '&gt;'), ('"', '&quot;'))
#: Между эталонными вызовами одного участка — пустая строка (как два вызова подряд в тексте модели).
CALLS_SEPARATOR = '\n\n'


class Hidden:
    """Что спрятать у одного вызова: сам вызов, имя тула, аргументы по схеме (пары) и имена секретных из них. `whole` —
    участок вызова заменяется эталоном целиком, без поиска литералов: вызов, на котором распознаватель споткнулся
    (аргументы не разобрать — где литерал секрета, не узнать)."""

    __slots__ = ('call', 'tool', 'arguments', 'secrets', 'whole')

    def __init__(self, call, tool, arguments, secrets, whole=False):
        self.call = call
        self.tool = tool
        self.arguments = tuple(arguments)
        self.secrets = frozenset(secrets)
        self.whole = whole

    def secret_values(self):
        return tuple(_text(value) for name, value in self.arguments if name in self.secrets)


def collect(call, tool_info, arguments):
    """Запись для `hide`, если у тула есть секретные аргументы и они переданы непустыми; иначе `None`."""
    if tool_info is None:
        return None
    secret_names = {argument.name.casefold() for argument in tool_info.arguments if argument.secret}
    if not secret_names:
        return None
    pairs = tuple(arguments)
    present = {name for name, value in pairs if name.casefold() in secret_names and _text(value)}
    if not present:
        return None
    return Hidden(call, tool_info.name, pairs, present)


def whole_call(call, tool_info):
    """Запись для `hide` у вызова, на котором распознаватель споткнулся: у тула есть секретные аргументы — участок
    вызова заменяется эталоном без аргументов (секрет не остаётся в ленте, даже если аргументы не разобраны); у тула
    секретов нет или тул неизвестен — `None` (секретность — свойство аргумента тула)."""
    if tool_info is None or not any(argument.secret for argument in tool_info.arguments):
        return None
    return Hidden(call, tool_info.name, (), (), whole=True)


def masked_pairs(hidden, arguments):
    """Аргументы для меты ответа (`recognizer.args`): секретные — заглушкой."""
    if hidden is None:
        return arguments
    stub = texts.text(texts.SECRET_STUB)
    return tuple((name, stub if name in hidden.secrets else value) for name, value in arguments)


def hide(ctx, activity_id, message, records):
    """Спрятать секреты всех вызовов сообщения: новые тексты чанков — по участкам с конца; замена — циклом
    «сравнить и заменить» по тем же объектам чанков. Вернуть записи вызовов, заменённых эталоном целиком: модели о них —
    замечание «твой текст заменён правильным вызовом» (концепт «Кривой вызов с секретом»)."""
    if not records:
        return ()
    while True:
        current = message.chunks_non_atomic()
        new = list(current)
        replaced = []
        for index, edits in _edits_by_chunk(ctx, records, current, replaced).items():
            text = current[index].text
            for start, end, replacement in sorted(edits, reverse=True):
                text = text[:start] + replacement + text[end:]
            new[index] = ctx.kernel_copy_chunk_atomic(current[index], content=text)
        exchanged, _ = ctx.kernel_compare_exchange_message_content_atomic(activity_id, message.id, tuple(new), current,
                                                                         comparison=SAME_CHUNKS)
        if exchanged:
            return tuple(replaced)


def _edits_by_chunk(ctx, records, chunks, replaced):
    """Правки `(начало, конец, текст)` по номерам чанков. Вызовы одного участка (несколько вызовов под одним маркером)
    решаются вместе: хоть одному нужен эталон — эталоном заменяется участок целиком."""
    by_span = {}
    for record in records:
        by_span.setdefault((record.call.segment, record.call.span), []).append(record)
    stub = texts.text(texts.SECRET_STUB)
    out = {}
    for (segment, span), group in by_span.items():
        region = chunks[segment].text[span[0]:span[1]]
        edits = None if any(record.call.defects or record.whole for record in group) else _literal_edits(group, region, span[0], stub)
        if edits is None:
            edits = [(span[0], span[1], CALLS_SEPARATOR.join(_reference(ctx, record, stub) for record in group))]
            replaced.extend(group)
        out.setdefault(segment, []).extend(edits)
    return out


def _literal_edits(group, region, offset, stub):
    """Замена литералов секретных значений в участке той же записью; неоднозначно или не найдено — `None`. Однозначно —
    это когда каждое значение встречается в участке ровно столько раз, сколько секретных аргументов его несут, и ни
    одна запись значения не пересекается с другой."""
    wanted = {}
    for record in group:
        for value in record.secret_values():
            wanted[value] = wanted.get(value, 0) + 1
    others = [_text(value) for record in group for name, value in record.arguments if name not in record.secrets]
    edits = []
    for value, count in wanted.items():
        if any(value in other for other in others):
            return None
        found = []
        for encode in (_raw, _json, _xml):
            literal, replacement = encode(value), encode(stub)
            if literal and literal not in [item[2] for item in found]:
                found.extend((at, at + len(literal), literal, replacement) for at in _occurrences(region, literal))
        found = _without_nested(found)
        if len(found) != count:
            return None
        edits.extend((offset + start, offset + end, replacement) for start, end, _, replacement in found)
    edits.sort()
    if any(edits[i][1] > edits[i + 1][0] for i in range(len(edits) - 1)):
        return None
    return edits


def _without_nested(found):
    """Запись значения, лежащая внутри другой найденной (сырая внутри JSON-экранированной), — одна находка."""
    out = []
    for item in sorted(found, key=lambda item: (item[0], -item[1])):
        if out and item[0] >= out[-1][0] and item[1] <= out[-1][1]:
            continue
        out.append(item)
    return out


def _occurrences(text, literal):
    out, at = [], text.find(literal)
    while at >= 0:
        out.append(at)
        at = text.find(literal, at + 1)
    return out


def _reference(ctx, record, stub):
    """Эталонный вызов ядра с заглушками вместо секретов; значение секрета, повторённое внутри обычного аргумента, —
    тоже заглушкой (секрет не остаётся в ленте ни под каким именем)."""
    values = sorted(record.secret_values(), key=len, reverse=True)
    arguments = []
    for name, value in record.arguments:
        text = _text(value)
        if name in record.secrets:
            text = stub
        else:
            for secret in values:
                text = text.replace(secret, stub)
        arguments.append((name, text))
    return ctx.kernel_generate_tool_call_text_atomic(record.tool, tuple(arguments))


def _text(value):
    return value if isinstance(value, str) else loose_json.dump(value)


def _raw(value):
    return value


def _json(value):
    return loose_json.dump(value)[1:-1]


def _xml(value):
    for char, entity in XML_ESCAPES:
        value = value.replace(char, entity)
    return value
