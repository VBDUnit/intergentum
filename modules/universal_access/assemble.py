# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сборка ответа (арх §7, справблок §4; ТЗ §3.4): один проход с лимитами, порядок секций = порядок источников, штампы
недоверия вокруг каждой секции, меты происхождения. Ответ — ОДНО сообщение.

Счёт (справблок §4, концепт «Принимает на вход»): токены — функцией токенов менеджера `043` (текст и типовые
анализаторы токенов; не посчитать — ноль, держит байтовый лимит); байты — по телам, текст — 4 байта на любой символ.
Лимиты `max_*_each` — на секцию, `max_*_total` — на весь ответ; превышение — секция урезается с плашкой
«[урезано: лимит X]» и INFO `universal_access.limit_cut` (какой лимит; адресов нет — Redaction §14а): текст режется по
месту, бинарный чанк целиком не входит — выпадает с плашкой. Если включены штампы,
в счёт идут также обе границы, заголовок и вся диагностика. Без штампов лимиты относятся к содержимому.

Меты ответа (арх §7, §15; реестр 120): `import` — виды источников через `;` (тип, не адрес: канава утечки через код
проверки аргументов), `source` — адреса и запросы через `;`."""
import dataclasses

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.notifications import SEVERITY_INFO
from modules.universal_access import state, texts
from modules.universal_access.classify import KIND_UNKNOWN
from modules.universal_access.stamps import pair as make_pair

LIMIT_CUT = 'universal_access.limit_cut'
IMPORT_KEY = 'import'
SOURCE_KEY = 'source'
LIST_SEPARATOR = ';'
#: Канон концепта: у текста считается 4 байта на любой символ.
TEXT_BYTES_PER_CHAR = 4
#: Подгонка обрезанного текста под токены: оценщик не линеен по длине, срез уточняется шагами по 10 % — пяти шагов
#: хватает, чтобы сойтись с запасом до половины исходной доли.
FIT_STEPS = 5
FIT_SHRINK = 0.9


@dataclasses.dataclass
class Section:
    """Секция ответа — один источник: номер, вид, адрес; добытое (после извлечения), плашки, причина провала."""
    number: int
    kind: str
    address: str
    chunks: tuple = ()
    planks: list = dataclasses.field(default_factory=list)
    failure: str | None = None


@dataclasses.dataclass(frozen=True)
class Limits:
    tokens_total: int
    bytes_total: int
    tokens_each: int | None = None
    bytes_each: int | None = None


@dataclasses.dataclass
class _Budget:
    """Остаток с именами действующих ограничений. Общие лимиты всегда заданы."""
    tokens: int
    data: int
    tokens_name: str = 'max_tokens_total'
    bytes_name: str = 'max_bytes_total'

    def section(self, limits):
        budget = dataclasses.replace(self)
        if limits.tokens_each is not None and limits.tokens_each <= self.tokens:
            budget.tokens, budget.tokens_name = limits.tokens_each, 'max_tokens_each'
        if limits.bytes_each is not None and limits.bytes_each <= self.data:
            budget.data, budget.bytes_name = limits.bytes_each, 'max_bytes_each'
        return budget

    def over(self, tokens, data):
        if tokens > self.tokens:
            return self.tokens_name
        if data > self.data:
            return self.bytes_name
        return None

    def take(self, tokens, data):
        self.tokens -= tokens
        self.data -= data

    def reserve(self, chunks):
        """Списать только целиком. При нехватке вернуть имя лимита и оставить остаток прежним."""
        tokens = data = 0
        for chunk in chunks:
            count, size = _weight(chunk)
            tokens += count
            data += size
        limit = self.over(tokens, data)
        if limit is None:
            self.take(tokens, data)
        return limit


def _weight(chunk):
    tokens = max(state.CTX.kernel_get_chunk_tokens_non_atomic(chunk), 0)
    size = TEXT_BYTES_PER_CHAR * len(chunk.text) if isinstance(chunk, TextChunk) else chunk.size
    return tokens, size


def _cut_text(chunk, budget, tokens):
    """Начало текста, влезающее во все остатки → чанк-копия (мета и подсказка — исходные) или `None`."""
    chars = min(len(chunk.text), budget.data // TEXT_BYTES_PER_CHAR)
    if tokens > 0:
        chars = min(chars, len(chunk.text) * budget.tokens // tokens)
    for _ in range(FIT_STEPS):
        if chars <= 0:
            return None
        piece = state.CTX.kernel_copy_chunk_atomic(chunk, content=chunk.text[:chars])
        if budget.reserve((piece,)) is None:
            return piece
        chars = int(chars * FIT_SHRINK)
    return None


def _fit(chunks, budget, keep_empty):
    """Подогнать содержимое под остаток. Бинарный чанк неделим, текст режется по месту."""
    kept, notices, cut = [], [], None
    for index, chunk in enumerate(chunks):
        tokens, data = _weight(chunk)
        limit = budget.over(tokens, data)
        if limit is None:
            kept.append(chunk)
            budget.take(tokens, data)
            continue
        cut = cut or limit
        if not isinstance(chunk, TextChunk):
            notices.append(TextChunk(texts.text('dropped', name=chunk.visible_name, limit=limit)))
            continue
        piece = _cut_text(chunk, budget, tokens)
        if piece is not None:
            kept.append(piece)
        notices.append(TextChunk(texts.text('cut', limit=limit)))
        if keep_empty:
            kept.extend(item for item in chunks[index + 1:] if isinstance(item, TextChunk) and not item.text)
        break
    return kept, notices, cut


def _plain(section, header, total, limits, keep_empty):
    """Обычный open сохраняет договор о лимитах на содержимое."""
    if section.failure is not None:
        return [header, TextChunk(texts.text('failed', reason=section.failure))], None
    budget = total.section(limits)
    tokens, data = budget.tokens, budget.data
    kept, notices, cut = _fit(section.chunks, budget, keep_empty)
    total.take(tokens - budget.tokens, data - budget.data)
    return [header, *(kept or [TextChunk(texts.text('empty'))]),
            *(TextChunk(note) for note in section.planks), *notices], cut


def _skipped(number, limit, budget):
    """За границы не выносим адрес, ответ поставщика и прочие внешние данные."""
    for text in (texts.text('skipped', number=number, limit=limit), texts.text('omitted'), '…'):
        notice = TextChunk(text)
        if budget.reserve((notice,)) is None:
            return [notice], limit
    return [], limit


def _framed(section, header, pair, budget, keep_empty):
    """Сначала резерв обеих границ и заголовка. При обрезке гарантируем место и для плашки."""
    start, end = pair
    room = dataclasses.replace(budget)
    limit = room.reserve((start, header, end))
    if limit:
        return _skipped(section.number, limit, budget)
    if section.failure is not None:
        body = [TextChunk(texts.text('failed', reason=section.failure))]
    else:
        body = list(section.chunks) or [TextChunk(texts.text('empty'))]
        body.extend(TextChunk(note) for note in section.planks)

    available = dataclasses.replace(room)
    kept, notices, cut = _fit(body, available, keep_empty)
    if cut and available.reserve(notices):
        # В точности поместившийся ответ ничего не платит за гипотетическую плашку.
        notice = TextChunk(texts.text('cut', limit=cut))
        if room.reserve((notice,)):
            notice = TextChunk('…')
            if room.reserve((notice,)):
                return _skipped(section.number, cut, budget)
        kept, _, _ = _fit(kept, room, keep_empty)
        notices = [notice]
    return [start, header, *kept, *notices, end], cut


def answer(sections, limits, stamps, *, scan=None):
    """Секции по порядку → сообщение ответа. Штампы формируются только здесь, до записи в ленту."""
    total = _Budget(limits.tokens_total, limits.bytes_total)
    chunks = []
    used = set()
    omission = TextChunk(texts.text('omitted')) if stamps and len(sections) > 1 else None
    for index, section in enumerate(sections):
        header = TextChunk(texts.text('header', number=section.number, kind=section.kind, address=section.address))
        if stamps is None:
            part, cut = _plain(section, header, total, limits, scan is not None)
        else:
            room = dataclasses.replace(total)
            # Даже после большой секции должно остаться место сообщить о пропуске хвоста.
            if index + 1 < len(sections):
                room.reserve((omission,))
            pair = make_pair(section, stamps, used)
            part, cut = _framed(section, header, pair, room.section(limits), scan is not None)
            if total.reserve(part):
                raise RuntimeError('universal_access: section exceeded the reserved answer budget')
        if cut:
            state.CTX.kernel_notify_atomic(SEVERITY_INFO, LIMIT_CUT, {'limit': cut, 'source': section.number,
                                                                     'kind': section.kind})
        if scan is not None:
            refused = any(chunk.meta.try_get(AREA_SEMILOCAL, 'source.refusal')[1] is True
                          for chunk in section.chunks)
            part[0].meta.set(AREA_SEMILOCAL, 'universal_access.result', {
                'complete': not (cut or refused or section.planks or section.failure is not None),
                'failed': section.failure is not None, 'unpacked_bytes': scan.used})
        chunks.extend(part)
    known = [section for section in sections if section.kind != KIND_UNKNOWN]
    message = Message(tuple(chunks))
    message.meta.set(AREA_GLOBAL, IMPORT_KEY, LIST_SEPARATOR.join(section.kind for section in known))
    message.meta.set(AREA_GLOBAL, SOURCE_KEY, LIST_SEPARATOR.join(section.address for section in known))
    if scan is not None:
        # Обёртка сжатия сохраняет ответ с полулокальной метой дословно.
        # Состояние, нужное вызывающему тулу, переносится с первым чанком.
        message.meta.set(AREA_SEMILOCAL, 'universal_access.structured', True)
    return message
