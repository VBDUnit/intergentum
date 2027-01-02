# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Разрешение аргументов-вложений перед созданием активности тула.

Полный ID выбирает текстовый или бинарный чанк. Короткое имя даёт только подсказки.
Явные пути готовит read_binary_file при включённой настройке совместимости.
"""
import dataclasses
import re

from kernel.entities.chunks import Chunk, TextChunk, attachment_reference_value
from kernel.entities.predicates import MessagePredicate, SearchOptions
from kernel.tools import SECRET_PLACEHOLDER_MARKER
from modules.recognizer import state, texts
from modules.recognizer.detector import loose_json
from modules.recognizer.detector.model import FAIL_BUDGET, FAIL_NESTING, ParseFailure, StepBudget

PATH_SEPARATORS = ('/', '\\')
PENDING_PREFIX = f'<{SECRET_PLACEHOLDER_MARKER}: ATTACHMENT PENDING #'
# Дополнительные поиски для неявного списка под замком. Явные списки этого бюджета не расходуют.
_DELIMITED_LOOKUPS = 64
_DELIMITED_PARTS = 16


def pending_placeholder(number):
    """Служебный текст ожидания; не значение, которое прислала модель."""
    return texts.text('paths.pending', prefix=PENDING_PREFIX, number=number)


def placeholder_argument(tool, arguments):
    """Отказать до автозамены и проверки пути, в том числе для заглушек из старой истории."""
    if tool is None:
        return None
    names = {argument.name for argument in tool.arguments if argument.kind == 'chunks'}
    if tool.name == 'read_binary_file':
        names.add('path')
    for name, value in arguments:
        if name not in names:
            continue
        text = _text(value)
        if PENDING_PREFIX in text or re.search(r'<pending attachment [0-9]+>', text):
            return name
    return None


class AttachmentRefused(LookupError):
    """Аргумент-вложение не разрешился; `name` — строка, как написала модель."""

    def __init__(self, name):
        super().__init__(name)
        self.name = name
        self.position = None


class AttachmentNotFound(AttachmentRefused):
    """Вложение с таким именем не найдено в ленте и родословной внутри комнаты."""


class MissingAttachmentId(AttachmentRefused):
    """Указанный бинарный ID недоступен в области вызывающего."""


class AmbiguousAttachmentId(AttachmentRefused):
    """Разные канонические ID совпали без учёта регистра."""


class AttachmentIsFile(AttachmentRefused):
    """Строка — путь файловой системы, а не вложение."""


class AttachmentBadList(AttachmentRefused):
    """Список вложений записан с ошибкой: не разбирается, вложен или содержит не строки."""


class AttachmentListNeedsBoundaries(AttachmentRefused):
    """Границы неявного списка вложений нельзя определить однозначно в бюджете поиска."""


class AmbiguousAttachment(AttachmentRefused):
    """Форма аргумента допускает несколько намерений."""


@dataclasses.dataclass(frozen=True, slots=True)
class Element:
    """Исходное значение элемента и результат разрешения. Для пути результат появится после чтения."""
    source: str
    chunk: Chunk | None = None
    literal: bool = False


def empty(value):
    """Только синтаксически пустой набор, включая пустую скалярную запись."""
    if isinstance(value, str):
        return not value.strip() or re.fullmatch(r'\s*\[\s*\]\s*', value) is not None
    return isinstance(value, (tuple, list)) and not value


def _items(value):
    if isinstance(value, (list, tuple)):
        items = value
    elif isinstance(value, str):
        text = value.strip()
        if text.startswith(('[', '{', '(')):
            # Допускаем перечисление в других скобках только с полностью заданными границами.
            if (text[0], text[-1]) in (('(', ')'), ('{', '}')) and text[1:-1].lstrip().startswith(('"', "'")):
                text = '[' + text[1:-1] + ']'
            try:
                items, end, _ = loose_json.parse(text, 0, StepBudget(2 * len(text) + 1),
                                                 state.SETTINGS.detector.max_nesting)
            except ParseFailure as error:
                if error.reason in (FAIL_BUDGET, FAIL_NESTING):
                    raise AttachmentBadList(value) from None
                # Свободная запись [ID; ID] проверяется только как перечисление полных ссылок.
                if value.strip().startswith('[') and text.endswith(']'):
                    return (value,), True
                if '"' in text or text.startswith('[') and ']' not in text:
                    raise AttachmentBadList(value) from None
                return (value,), True           # например, настоящее имя [draft].pdf
            if text[end:].strip():
                if '"' in text:
                    raise AttachmentBadList(value)
                return (value,), True
            if not isinstance(items, list):
                raise AttachmentBadList(value)
        else:
            return (value,), True
    else:
        raise AttachmentBadList(_text(value))
    if not all(isinstance(item, str) for item in items):
        raise AttachmentBadList(_text(value))
    return items, False


def _text(value):
    return value if isinstance(value, str) else loose_json.dump(value)


def find_by_name(ctx, activity_id, name):
    """Только проверка упоминания в тексте права, без подстановки объекта в вызов."""
    predicate = MessagePredicate(chunk_name=name)
    found = ctx.kernel_find_message_ascending_atomic(activity_id, predicate, SearchOptions())
    return predicate.matching_chunk(found[1]) if found is not None else None


def find_reference(ctx, activity_id, name, reference):
    result = ctx.kernel_resolve_chunk_atomic(activity_id, reference)
    if result.ambiguous:
        raise AmbiguousAttachmentId(reference)
    return result.chunk


def _is_path(name):
    return any(separator in name for separator in PATH_SEPARATORS)


def _delimited(name, lookup):
    """Вернуть все ссылки или отказ. Только None допускает дальнейший разбор как пути или прозы."""
    bracketed = name.startswith('[') and name.endswith(']')
    if not bracketed:
        if ',' not in name and ';' not in name:
            return None
        # Признак попытки проверяем по всей строке до ограничения числа частей.
        # Даже последняя ссылка в ошибочном списке исключает чтение строки как пути.
        candidates = re.finditer(r"""(?:^|[,;])\s*(?:\[\s*)?(?:["']\s*)?((?:attach_|chunk_|attachment id=)[^,;]*)""",
                                 name, re.IGNORECASE)
        if not any(attachment_reference_value(m[1].strip()) is not None for m in candidates):
            return None
    text = name[1:-1].strip() if bracketed else name
    # У скаляра YAML "A", "B" внешняя пара уже снята колеёй. Восстанавливаем её
    # только для проверки полных ссылок в этом аргументе, не меняя исходное значение.
    if not bracketed and (quoted := re.match(r"""[^"',;]+(["'])\s*[,;]\s*\1""", text)):
        text = quoted[1] + text + quoted[1]

    cuts = [-1]
    for separator in re.finditer('[,;]', text):
        cuts.append(separator.start())
        if len(cuts) > _DELIMITED_PARTS:
            raise AttachmentListNeedsBoundaries(name)
    cuts.append(len(text))
    count = len(cuts) - 1

    # Для каждой достижимой границы храним единственного предшественника либо
    # None, если к ней ведут разные разбиения. Учитываются лишь пути до конца.
    previous = {0: ()}
    for start in range(count):
        if start not in previous:
            continue
        first = text[cuts[start] + 1:cuts[start + 1]].strip()
        head = attachment_reference_value(first.strip('"\'').strip())
        if head is None:
            continue
        # В attach_ оба знака закодированы ядром. У прежних ID они возможны
        # в расширении, поэтому пробуем исходные отрезки до следующих границ.
        last = start + 1 if head.casefold().startswith('attach_') else count
        for end in range(start + 1, last + 1):
            part = text[cuts[start] + 1:cuts[end]].strip()
            if part.startswith(('"', "'")):
                if part[-1] != part[0]:
                    continue
                part = part[1:-1].strip()
            if '\n' in part or '\r' in part:
                break
            if end > start + 1 and part.count('.') > 1:
                break  # У прежнего ID ровно одна точка перед расширением.
            chunk = lookup(part, extra=True)
            if chunk is not None:
                previous[end] = None if end in previous or previous[start] is None else (start, Element(part, chunk))
    if count not in previous:
        raise AttachmentBadList(name)
    if previous[count] is None:
        raise AttachmentListNeedsBoundaries(name)
    parts = []
    while count:
        count, part = previous[count]
        parts.append(part)
    return tuple(reversed(parts))


def _path_form(name):
    if not _is_path(name) or '://' in name or '\n' in name:
        return False
    return (name.startswith(('/', './', '../', '\\', '.\\', '..\\')) or
            bool(re.match(r'^[A-Za-z]:[/\\]', name)) or not any(ch.isspace() for ch in name))


def _filename_like(name):
    """Имя с расширением или отдельный адрес с неясными границами."""
    return bool(re.search(r'\.[\w-]+$', name)) or _is_path(name) and not any(ch.isspace() for ch in name)


def _prose(line):
    # Конец предложения плюс слова. Точка внутри имени файла этого признака не даёт.
    return (line.endswith(('.', '!', '?', '…', '。', '！', '？')) and
            (len(line.split()) >= 2 or line.endswith(('。', '！', '？'))))


def prepare(ctx, activity_id, value, *, selected=None):
    """До любых чтений определить все элементы одного аргумента."""
    items, scalar = _items(value)
    resolved = {}
    budget = StepBudget(_DELIMITED_LOOKUPS)

    def lookup(name, *, extra=False):
        reference = attachment_reference_value(name)
        if reference is None:
            return None
        key = reference.casefold()
        if key.startswith('attach_') and (',' in reference or ';' in reference):
            return None  # Заведомо не одна полная ссылка, обход лент не нужен.
        if key not in resolved:
            if extra:
                budget.charge()
            resolved[key] = find_reference(ctx, activity_id, name, reference)
        return resolved[key]

    def element(raw, explicit):
        name = raw.strip()
        if not name:
            raise AmbiguousAttachment(raw)
        if explicit and ('\n' in raw or '\r' in raw) and attachment_reference_value(name) is None:
            return Element(raw, TextChunk(raw), True)
        chunk = lookup(name)
        if chunk is None:
            # Подсказки по короткому имени имеют смысл только для целого элемента.
            if attachment_reference_value(name) is not None or (
                    '.' in name and not _is_path(name) and ctx.kernel_suggest_attachments_atomic(activity_id, name)):
                raise MissingAttachmentId(name)
        if chunk is not None or _path_form(name):
            return Element(name, chunk)
        if _prose(name) or explicit and not re.search(r'[./\\]', name):
            return Element(raw, TextChunk(raw), True)
        raise AmbiguousAttachment(name)

    if selected is not None:
        # После ожидания чтений видимые имена могут затениться. Перепроверяем
        # доступность выбранного объекта в той же области по его исходному id.
        if scalar or tuple(items) != tuple(source for source, _ in selected):
            raise AttachmentBadList(_text(value))
        parts = []
        for number, (source, identifier) in enumerate(selected, 1):
            if identifier is None:
                parts.append(Element(source, TextChunk(source), True))
            else:
                try:
                    chunk = lookup(source)
                    if chunk is None or chunk.id.value != identifier:
                        if attachment_reference_value(source) is not None:
                            raise MissingAttachmentId(source)
                        raise AttachmentNotFound(source)
                except AttachmentRefused as error:
                    error.position = number
                    raise
                parts.append(Element(source, chunk))
        return tuple(parts)
    if not scalar:
        parts = []
        for number, item in enumerate(items, 1):
            try:
                parts.append(element(item, True))
            except AttachmentRefused as error:
                error.position = number
                raise
        return tuple(parts)
    if not value.strip():
        return ()
    lines = value.splitlines()
    names = [line.strip() for line in lines if line.strip()]
    direct = []
    for name in names:
        try:
            chunk = lookup(name)
        except AttachmentRefused as error:
            error.position = len(direct) + 1 if len(names) > 1 else None
            raise
        if chunk is None:
            break
        direct.append(Element(name, chunk))
    else:
        return tuple(direct)
    if len(lines) > 1 and (len(lines) > 8 or any(
            not line.strip() or line.startswith('#') or '  ' in line for line in lines)):
        raise AmbiguousAttachment(value)
    # Перенос рядом с разделителем относится к тому же перечислению. Остальные
    # строки самостоятельны (в частности, отдельный путь после списка ссылок).
    if names[0].startswith('[') and names[-1].endswith(']'):
        names = [value.strip()]  # Ошибочный список нельзя разбирать по строкам как пути.
    elif len(names) > 1:
        names = re.split(r'(?<![,;])\n(?![,;])', '\n'.join(names))
    parts = []
    try:
        for name in names:
            group = None if lookup(name) is not None else _delimited(name, lookup)
            if group is not None:
                parts.extend(group)
            else:
                parts.extend(element(line, False) for line in name.splitlines())
    except (MissingAttachmentId, AmbiguousAttachmentId) as error:
        error.position = len(parts) + 1 if len(names) > 1 else None
        raise
    except ParseFailure:
        raise AttachmentListNeedsBoundaries(value) from None
    if all(part.literal for part in parts):
        return (Element(value, TextChunk(value), True),)
    if any(part.literal for part in parts):
        raise AmbiguousAttachment(value)
    return tuple(parts)
