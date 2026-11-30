# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждения о документах для движка правил (арх §11): распознавание по байтам, свойства глубже шапки, комбинатор
«для показателя верно вложенное».

Аргумент — чанк (или набор чанков: тогда верно для каждого). Проверяются байты, а не подсказка типа. `document.is_pdf`
— синхронно по сигнатуре. Пакет Office узнаётся по объявлению типов (`[Content_Types].xml`, тип главной части):
`document.is_content`, `document.is_docx` и соседи отвечают синхронно, если объявление целиком в шапке, иначе —
асинхронно по оглавлению zip. Шифрование, число страниц и таблицы требуют открыть документ — асинхронный вид: анализатор модуля
`analyzer_document_info` в пуле воркеров (та же реализация, что у тула `get_metadata`). Причины провала — словами на
языке проверки."""
from kernel.entities.chunks import TextChunk
from kernel.rules import AssertionParameter
from kernel.rules.kit import NOT_READY, fail, fetch
from modules.documents import engine, formats, source_text, state, texts

P = AssertionParameter
LOW, HIGH = 0, 2 ** 31 - 1
MEASURES = ('pages', 'format', 'encrypted', 'has_media', 'has_tables')


def _shown(value):
    return ', '.join(str(item) for item in value) if isinstance(value, (list, tuple, set)) else value


def _prose(ru, en):
    """Прозы — ручные фразы о проверяемом документе (их читает модель в правах ролей)."""
    return {'ru': lambda params: ru.format_map({key: _shown(value) for key, value in params.items()}),
            'en': lambda params: en.format_map({key: _shown(value) for key, value in params.items()})}


def _chunks(argument):
    if hasattr(argument, 'try_read') or isinstance(argument, TextChunk):
        return (argument,)
    if isinstance(argument, (list, tuple)) and argument and all(hasattr(item, 'try_read') or
                                                                isinstance(item, TextChunk) for item in argument):
        return tuple(argument)
    return None


def _not_chunk(argument, ctx):
    return fail(ctx, f'аргумент не чанк: {type(argument).__name__}',
                f'the argument is not a chunk: {type(argument).__name__}')


def _head_format(chunk):
    """Формат по шапке: `Format`, `UNDECIDED` (zip, решает оглавление) или `None`; текстовый чанк — не документ."""
    if isinstance(chunk, TextChunk):
        return None
    head = formats.head_of(chunk)
    if head is None:
        raise ValueError(f'{chunk.diagnostic_name}: the head is not in memory; check it asynchronously')
    return formats.recognize(head)


def _what(fmt):
    if fmt is None:
        return 'не документ', 'not a document'
    return f'документ {fmt.title}', f'a {fmt.title} document'


# --- распознавание: по шапке, если она решает; иначе по оглавлению zip ---

def _decided_by_head(argument, **params):
    """Шапка решает за каждый чанк (не zip без объявления типов в шапке) — можно синхронно."""
    chunks = _chunks(argument)
    if chunks is None:
        return True
    try:
        return all(_head_format(chunk) != formats.UNDECIDED for chunk in chunks)
    except ValueError:
        return False


def _content_verdict(chunk, fmt, ctx):
    if fmt is None:
        return fail(ctx, f'{chunk.visible_name} — не документ', f'{chunk.visible_name} is not a document')
    return True


def is_content(argument, ctx=None):
    chunks = _chunks(argument)
    if chunks is None:
        return _not_chunk(argument, ctx)
    for chunk in chunks:
        result = _content_verdict(chunk, _head_format(chunk), ctx)
        if result is not True:
            return result
    return True


async def is_content_async(argument, ctx=None):
    chunks = _chunks(argument)
    if chunks is None:
        return _not_chunk(argument, ctx)
    for chunk in chunks:
        fmt = None if isinstance(chunk, TextChunk) else await formats.recognize_chunk(chunk)
        result = _content_verdict(chunk, fmt, ctx)
        if result is not True:
            return result
    return True


async def is_text_source_async(argument, ctx=None):
    chunks = _chunks(argument)
    if chunks is None:
        return _not_chunk(argument, ctx)
    for chunk in chunks:
        try:
            await source_text.read_async(chunk)
        except engine.Refusal as refusal:
            messages = texts.TEXTS[refusal.key]
            return fail(ctx, messages['ru'].format(**refusal.values), messages['en'].format(**refusal.values))
    return True


def _pdf_head(chunk):
    if isinstance(chunk, TextChunk):
        return b""
    return chunk.try_read(0, min(chunk.size, formats.PDF_WINDOW))


def _pdf_ready(argument, **params):
    return all(_pdf_head(chunk) is not None for chunk in (_chunks(argument) or ()))


def _pdf_verdict(chunk, head, ctx):
    if formats.is_pdf(bytes(head)):
        return True
    return fail(ctx, f'{chunk.visible_name} — не PDF', f'{chunk.visible_name} is not PDF')


def is_pdf(argument, ctx=None):
    chunks = _chunks(argument)
    if chunks is None:
        return _not_chunk(argument, ctx)
    for chunk in chunks:
        result = _pdf_verdict(chunk, _pdf_head(chunk), ctx)
        if result is not True:
            return result
    return True


async def is_pdf_async(argument, ctx=None):
    chunks = _chunks(argument)
    if chunks is None:
        return _not_chunk(argument, ctx)
    for chunk in chunks:
        head = _pdf_head(chunk)
        if head is None:
            head = await chunk.read_async(0, min(chunk.size, formats.PDF_WINDOW))
        result = _pdf_verdict(chunk, head, ctx)
        if result is not True:
            return result
    return True


# --- формат office: синхронно, если объявление типов в шапке; иначе по оглавлению zip ---

def _office(name):
    target = formats.BY_NAME[name]

    def verdict(chunk, fmt, ctx):
        if fmt is target:
            return True
        ru, en = _what(fmt)
        return fail(ctx, f'{chunk.visible_name} — не {target.title}, а {ru}',
                    f'{chunk.visible_name} is not a {target.title} document but {en}')

    def body(argument, ctx=None):
        chunks = _chunks(argument)
        if chunks is None:
            return _not_chunk(argument, ctx)
        for chunk in chunks:
            result = verdict(chunk, _head_format(chunk), ctx)
            if result is not True:
                return result
        return True

    async def body_async(argument, ctx=None):
        chunks = _chunks(argument)
        if chunks is None:
            return _not_chunk(argument, ctx)
        for chunk in chunks:
            fmt = None if isinstance(chunk, TextChunk) else await formats.recognize_chunk(chunk)
            result = verdict(chunk, fmt, ctx)
            if result is not True:
                return result
        return True
    body.__name__ = f'is_{name}'
    return body, _decided_by_head, body_async


# --- свойства: документ открывает анализатор модуля в пуле ---

async def _info(chunk):
    if isinstance(chunk, TextChunk) or await formats.recognize_chunk(chunk) is None:
        raise ValueError(f'{chunk.visible_name} is not a document')
    return await state.CTX.kernel_get_effector_atomic('analyzer_document_info').invoke_async(chunk)


def _never(argument, **params):
    return False


def _unreachable(argument, ctx=None, **params):
    raise RuntimeError('this assertion runs asynchronously only: the document has to be opened')


async def is_encrypted_async(argument, ctx=None):
    chunks = _chunks(argument)
    if chunks is None:
        return _not_chunk(argument, ctx)
    for chunk in chunks:
        if not (await _info(chunk))['encrypted']:
            return fail(ctx, f'{chunk.visible_name} не зашифрован', f'{chunk.visible_name} is not encrypted')
    return True


async def page_count_in_range_async(argument, min=LOW, max=HIGH, ctx=None):
    chunks = _chunks(argument)
    if chunks is None:
        return _not_chunk(argument, ctx)
    for chunk in chunks:
        count = (await _info(chunk))['pages']
        if count is None:
            return fail(ctx, f'{chunk.visible_name}: число страниц не узнать — документ зашифрован',
                        f'{chunk.visible_name}: the page count is unknown — the document is encrypted')
        if not min <= count <= max:
            return fail(ctx, f'в {chunk.visible_name} {count} страниц, нужно от {min} до {max}',
                        f'{chunk.visible_name} has {count} pages, expected {min}..{max}')
    return True


async def has_tables_async(argument, ctx=None):
    chunks = _chunks(argument)
    if chunks is None:
        return _not_chunk(argument, ctx)
    for chunk in chunks:
        if not (await _info(chunk))['has_tables']:
            return fail(ctx, f'в {chunk.visible_name} нет таблиц', f'{chunk.visible_name} contains no tables')
    return True


def measure_body(argument, measure, inner, ctx=None):
    """Для показателя документа верно вложенное утверждение (тело-генератор: значение — вложенному)."""
    if measure not in MEASURES:
        raise ValueError(f'measure is one of {", ".join(MEASURES)}, got {measure!r}')
    chunks = _chunks(argument)
    if chunks is None:
        return _not_chunk(argument, ctx)
    for chunk in chunks:
        found = yield fetch(lambda: NOT_READY, lambda chunk=chunk: _info(chunk), f'document {measure}')
        result = yield inner(found[measure])
        if result is not True:
            return result
    return True


def _async(name, body_async, schema, ru, en, description):
    return dict(name=name, body=_unreachable, schema=schema, sync_allowed=False, description=description,
                can_run_sync=_never, body_async=body_async, prose=_prose(ru, en))


def assertions():
    """Описания регистраций (порядок канона: распознавание → формат office → свойства → комбинатор)."""
    made = [dict(name='document.is_content', body=is_content, schema=(), sync_allowed=False,
                 description='чанк хранит документ: pdf по сигнатуре или пакет OOXML (docx, pptx, xlsx) по объявлению '
                             'типов [Content_Types].xml',
                 can_run_sync=_decided_by_head, body_async=is_content_async,
                 prose=_prose('это документ', 'is a document')),
            dict(name='document.is_pdf', body=is_pdf, schema=(), sync_allowed=False,
                 description='чанк хранит pdf — по сигнатуре', can_run_sync=_pdf_ready,
                 body_async=is_pdf_async, prose=_prose('это документ PDF', 'is a PDF document'))]
    for fmt in formats.OFFICE:
        body, can_run_sync, body_async = _office(fmt.name)
        made.append(dict(name=f'document.is_{fmt.name}', body=body, schema=(), sync_allowed=False,
                         description=f'чанк хранит документ {fmt.title} — по типу главной части в объявлении типов '
                                     f'пакета [Content_Types].xml',
                         can_run_sync=can_run_sync, body_async=body_async,
                         prose=_prose(f'это документ {fmt.title}', f'is a {fmt.title} document')))
    made += [
        _async('document.is_text_source', is_text_source_async, (), 'источник Markdown, HTML или обычного текста',
               'a Markdown, HTML or plain text source', 'вложение содержит текстовый источник конвертации'),
        _async('document.is_encrypted', is_encrypted_async, (), 'документ зашифрован', 'the document is encrypted',
               'документ зашифрован (открыть его без пароля нельзя)'),
        _async('document.page_count_in_range', page_count_in_range_async, (P('min', 'int', LOW), P('max', 'int', HIGH)),
               'в документе от {min} до {max} страниц', 'the document has {min}–{max} pages',
               'число страниц, листов или слайдов в диапазоне'),
        _async('document.has_tables', has_tables_async, (), 'в документе есть таблицы', 'the document contains tables',
               'в документе есть таблицы'),
        dict(name='document.measure', body=measure_body, sync_allowed=False, awaits=True,
             schema=(P('measure', 'choice', choices=MEASURES), P('inner', 'assertion')),
             description='для показателя документа верно вложенное утверждение',
             prose=_prose('для показателя «{measure}» документа верно: {inner}',
                          'for the document {measure}: {inner}')),
    ]
    return made
