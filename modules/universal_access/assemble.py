# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сборка ответа (арх §7, справблок §4; ТЗ §3.4): один проход с лимитами, порядок секций = порядок источников, штампы
недоверия вокруг каждой секции, меты происхождения. Ответ — ОДНО сообщение.

Счёт (справблок §4, концепт «Принимает на вход»): токены — функцией токенов менеджера `043` (текст и типовые
анализаторы токенов; не посчитать — ноль, держит байтовый лимит); байты — по телам, текст — 4 байта на любой символ.
Лимиты `max_*_each` — на секцию, `max_*_total` — на весь ответ; превышение — секция урезается с плашкой
«[урезано: лимит X]» и INFO `universal_access.limit_cut` (какой лимит; адресов нет — Redaction §14а): текст режется по
месту, бинарный чанк целиком не входит — выпадает с плашкой. Заголовки секций, плашки и штампы в счёт не идут: это
обвязка, которую ответ обязан нести целиком.

Меты ответа (арх §7, §15; реестр 120): `import` — виды источников через `;` (тип, не адрес: канава утечки через код
проверки аргументов), `source` — адреса и запросы через `;`."""
import dataclasses

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.notifications import SEVERITY_INFO
from modules.universal_access import state, texts
from modules.universal_access.classify import KIND_UNKNOWN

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


class _Budget:
    """Остаток лимита: имя лимита, токены и байты (`None` — не ограничено)."""

    def __init__(self, tokens, data, tokens_name, bytes_name):
        self.tokens, self.bytes = tokens, data
        self.tokens_name, self.bytes_name = tokens_name, bytes_name

    def over(self, tokens, data):
        if self.tokens is not None and tokens > self.tokens:
            return self.tokens_name
        if self.bytes is not None and data > self.bytes:
            return self.bytes_name
        return None

    def take(self, tokens, data):
        if self.tokens is not None:
            self.tokens -= tokens
        if self.bytes is not None:
            self.bytes -= data


def _tokens(chunk):
    return max(state.CTX.kernel_get_chunk_tokens_non_atomic(chunk), 0)


def _weight(chunk):
    if isinstance(chunk, TextChunk):
        return _tokens(chunk), TEXT_BYTES_PER_CHAR * len(chunk.text)
    return _tokens(chunk), chunk.size


def _room(budgets, tokens, data):
    """Сколько символов текста влезает во все остатки: по байтам — точно, по токенам — долей."""
    text_chars = data // TEXT_BYTES_PER_CHAR
    chars = text_chars
    for budget in budgets:
        if budget.bytes is not None:
            chars = min(chars, max(budget.bytes, 0) // TEXT_BYTES_PER_CHAR)
        if budget.tokens is not None and tokens > 0:
            chars = min(chars, text_chars * max(budget.tokens, 0) // tokens)
    return chars


def _cut_text(chunk, budgets, tokens, data):
    """Начало текста, влезающее во все остатки → чанк-копия (мета и подсказка — исходные) или `None`."""
    ctx = state.CTX
    chars = _room(budgets, tokens, data)
    for _ in range(FIT_STEPS):
        if chars <= 0:
            return None
        piece = ctx.kernel_copy_chunk_atomic(chunk, content=chunk.text[:chars])
        weight = _weight(piece)
        if all(budget.over(*weight) is None for budget in budgets):
            return piece
        chars = int(chars * FIT_SHRINK)
    return None


def _fit(section, total, limits, *, keep_empty=False):
    """Чанки секции в остатки лимитов секции и всего ответа → `(чанки, плашки)`; обрезка — с оповещением."""
    each = _Budget(limits.tokens_each, limits.bytes_each, 'max_tokens_each', 'max_bytes_each')
    budgets = (each, total)
    kept, planks, cut = [], [], None
    for index, chunk in enumerate(section.chunks):
        tokens, data = _weight(chunk)
        limit = next((name for name in (budget.over(tokens, data) for budget in budgets) if name), None)
        if limit is None:
            kept.append(chunk)
            for budget in budgets:
                budget.take(tokens, data)
            continue
        cut = cut or limit
        if not isinstance(chunk, TextChunk):
            planks.append(texts.text('dropped', name=chunk.visible_name, limit=limit))
            continue
        piece = _cut_text(chunk, budgets, tokens, data)
        if piece is not None:
            kept.append(piece)
            for budget in budgets:
                budget.take(*_weight(piece))
        planks.append(texts.text('cut', limit=limit))
        if keep_empty:
            kept.extend(item for item in section.chunks[index + 1:] if isinstance(item, TextChunk) and not item.text)
        break
    if cut is not None:
        state.CTX.kernel_notify_atomic(SEVERITY_INFO, LIMIT_CUT, {'limit': cut, 'source': section.number,
                                                                 'kind': section.kind})
    return kept, planks, cut is not None


def answer(sections, limits, stamps, *, scan=None):
    """Секции по порядку → сообщение ответа; `stamps` — `(начало, конец)` или `None` (штампов нет)."""
    total = _Budget(limits.tokens_total, limits.bytes_total, 'max_tokens_total', 'max_bytes_total')
    chunks = []
    for section in sections:
        header = TextChunk(texts.text('header', number=section.number, kind=section.kind, address=section.address))
        part = [header]
        cut = False
        if section.failure is not None:
            part.append(TextChunk(texts.text('failed', reason=section.failure)))
        else:
            kept, planks, cut = _fit(section, total, limits, keep_empty=scan is not None)
            part.extend(kept or [TextChunk(texts.text('empty'))])
            part.extend(TextChunk(plank) for plank in (*section.planks, *planks))
        if scan is not None:
            refused = any(chunk.meta.try_get(AREA_SEMILOCAL, 'source.refusal')[1] is True
                          for chunk in section.chunks)
            header.meta.set(AREA_SEMILOCAL, 'universal_access.result', {
                'complete': not (cut or refused or section.planks or section.failure is not None),
                'failed': section.failure is not None, 'unpacked_bytes': scan.used})
        if stamps is not None:
            part = [TextChunk(stamps[0]), *part, TextChunk(stamps[1])]
        chunks.extend(part)
    known = [section for section in sections if section.kind != KIND_UNKNOWN]
    message = Message(tuple(chunks))
    message.meta.set(AREA_GLOBAL, IMPORT_KEY, LIST_SEPARATOR.join(section.kind for section in known))
    message.meta.set(AREA_GLOBAL, SOURCE_KEY, LIST_SEPARATOR.join(section.address for section in known))
    if scan is not None:
        # Обёртка сжатия сохраняет ответ с полулокальной метой дословно.
        # Состояние, нужное вызывающему тулу, переносится с чанком заголовка.
        message.meta.set(AREA_SEMILOCAL, 'universal_access.structured', True)
    return message
