# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции модуля сжатия (арх §8, справки §5): семейство над набором сообщений «в вакууме». Все —
асинхронные (LLM-фазы идут минутами). Политика — имя файла в папке политик, структура (словарь политики) или `None` —
политика по умолчанию; исключения разбора и «политики нет» пролетают вызывающему. Отчёт — словарь
(`CompressionReport.as_value`).

Вне ленты меты в новые сообщения не переносится никогда (решение архитектора 27.10): сообщение, которое осталось как
было, возвращается тем же объектом; сообщение с новыми чанками и результат слияния — новыми сообщениями без меты.
`compress_feed` — ленточная обёртка с атомарным вливанием (`feed.py`)."""
import asyncio

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
from modules.compress import catalog, feed, jobs, runner, state
from modules.compress.window import context_window


async def _machine(ctx, effective, messages, context_meta, model_selector):
    return await runner.CompressionRun(ctx, effective, messages, context_meta=context_meta,
                                       model_selector=model_selector).run_async()


async def _run(messages, policy, context_meta, model_selector):
    """Машина — задачей раздатчика модуля (`jobs.py`): вызов из тела тула (обёртка сжатия ответа) иначе не завёл бы
    служебную комнату LLM-шага. Отменили вызывающего — отменяется и машина."""
    ctx = state.CTX
    resolved = await catalog.resolve_async(ctx, policy)
    effective = await catalog.build_effective_policy_async(ctx, resolved)
    handle = await jobs.spawn_async(_machine, ctx, effective, messages, context_meta, model_selector,
                                    name='compress.messages.machine')
    try:
        return await handle.result_async(lambda: ctx.is_alive)
    except asyncio.CancelledError:
        handle.cancel()
        raise


def _messages(entries):
    out = []
    for entry in entries:
        if entry.is_new:
            out.append(Message(tuple(entry.chunks)))
        elif entry.changed:
            out.append(Message(tuple(entry.chunks), author=entry.author))
        else:
            out.append(entry.origin)
    return tuple(out)


async def compress_messages(messages, policy=None, model_selector=None):
    """Набор сообщений (живые или свободные) → (сообщения результата, отчёт).
    Провал политики — исходный набор как был и отчёт с причиной."""
    messages = tuple(messages)
    result = await _run(messages, policy, None, model_selector)
    if not result.report.success:
        return messages, result.report.as_value()
    return _messages(result.entries), result.report.as_value()


async def compress_chunks(chunks, policy=None, meta=None, model_selector=None):
    """Набор чанков одним сообщением → (чанки результата, отчёт): совместное сжатие — слияние может свести их в один.
    `meta` — контекст вызова (что хотели узнать): шаблоны политики видят его как `{{chunk.meta.*}}`."""
    chunks = tuple(chunks)
    result = await _run((Message(chunks),), policy, meta, model_selector)
    if not result.report.success:
        return chunks, result.report.as_value()
    return tuple(chunk for entry in result.entries for chunk in entry.chunks), result.report.as_value()


async def compress_chunk(chunk, policy=None, meta=None, model_selector=None):
    """Один чанк → (чанки результата, отчёт)."""
    return await compress_chunks((chunk,), policy, meta, model_selector)


async def compress_text(text, policy=None, context_meta=None, model_selector=None):
    """Текст → (текст результата, отчёт): текстовые чанки результата подряд, через пустую строку."""
    if not isinstance(text, str):
        raise TypeError(f'текст — str, получено {type(text).__name__}')
    chunks, report = await compress_chunks((TextChunk(text),), policy, context_meta, model_selector)
    return '\n\n'.join(chunk.text for chunk in chunks if isinstance(chunk, TextChunk)), report


def compress_get_context_window(activity_id):
    """`(окно, известно_ли)`: окно модели агента от инференса либо условное `[limits].default_context_window`."""
    return context_window(state.CTX, activity_id)


FUNCTIONS = (
    ('compress_update_running', feed.update_running_atomic, FUNCTION_ATOMIC,
     'Изменить счётчик сжатия живого экземпляра активности и сверить метку.'),
    ('compress_apply_if_current', feed.apply_if_current_atomic, FUNCTION_ATOMIC,
     'Применить подготовленную раскладку к тому же экземпляру активности и поколению ленты.'),
    ('compress_feed', feed.compress_feed, FUNCTION_ASYNC,
     'Сжать кусок ленты активности (по умолчанию всю) и атомарно влить результат → отчёт; несжимаемые не трогаются.'),
    ('compress_messages', compress_messages, FUNCTION_ASYNC,
     'Сжать набор сообщений политикой (имя, структура или по умолчанию) → (сообщения, отчёт); вне ленты.'),
    ('compress_chunks', compress_chunks, FUNCTION_ASYNC,
     'Сжать набор чанков совместно одним сообщением → (чанки, отчёт); meta — контекст вызова для шаблонов.'),
    ('compress_chunk', compress_chunk, FUNCTION_ASYNC, 'Сжать один чанк → (чанки, отчёт).'),
    ('compress_text', compress_text, FUNCTION_ASYNC,
     'Сжать текст → (текст, отчёт); context_meta — контекст вызова для шаблонов политики.'),
    ('compress_get_context_window', compress_get_context_window, FUNCTION_NON_ATOMIC,
     'Окно контекста агента → (окно, известно ли): окно модели от инференса либо условное окно настроек сжатия.'),
)
