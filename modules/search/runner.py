# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`search_web` — путь запроса (арх search §8, справблок §3; ТЗ §1.5): дождаться перечня → выбрать провайдера →
проверить запрос → сверить типы чанков с `accepts` (не принят — цепочка маршрутизатором 043; не строится — отказ с
перечнем принимаемого) → `search(ctx, query)` под сроком `[search].provider_timeout_s` → нормализация (обрезка до
`min(max_results, max_results_cap)`, миниатюры сверх `preview_max_bytes` — пометкой).

Срок провайдера — секундомер ядра (пауза мира его замораживает). Провайдер исполняется В ЗАДАЧЕ ВЫЗЫВАЮЩЕГО: так его
акты несут контекст действия вызвавшего (тул `web_search`, модуль-клиент) — надзор актов видит, кто ищет. Срок
стережёт сторож — задача модуля на один вызов: вышел срок, а вызов ещё идёт, — сторож отменяет задачу вызывающего с
пометкой; здесь отмена по пометке снимается и превращается в `ProviderTimeoutError`. Сторож и вызывающий — в одном
цикле событий ядра, состояние срока меняют только они (`_Deadline`).

Ошибка или срок провайдера — WARNING `search.provider_error` (имя провайдера и краткая причина, без текста запроса —
Redaction §14а) и исключение вызывающему (`ProviderFailedError`), не пустой список: пустой список — «искал и не
нашёл»."""
import asyncio

from kernel.clock import ClockWaitAbandonedError
from kernel.entities.chunks import BinaryChunk, Chunk, TextChunk
from kernel.multimodal import EffectorRouteError
from kernel.notifications import SEVERITY_WARNING
from sync.async_floor import AsyncManualResetEvent
from modules.search import registry, state, texts
from modules.search.provider_ctx import ProviderContext
from modules.search.types import (PARAM_FETCH_PREVIEWS, PARAM_MAX_RESULTS, TEXT_KIND, ProviderFailedError,
                                  ProviderRefusedError, ProviderTimeoutError, QueryRejectedError, SearchQuery,
                                  SearchResultItem, query_of)

#: Тип бинарного чанка, не узнанного ни по байтам, ни по подсказке (общий тип «байты» в мире MIME).
OCTET_STREAM = 'application/octet-stream'


class _Deadline:
    """Срок одного вызова провайдера: задача вызывающего, событие «вызов кончился», состояние. Состояние меняют
    только сторож и сама задача — оба в цикле событий ядра."""

    WAITING = 'waiting'
    FIRED = 'fired'
    SETTLED = 'settled'

    __slots__ = ('task', 'done', 'state')

    def __init__(self, task):
        self.task = task
        self.done = AsyncManualResetEvent('search.provider_call_done')
        self.state = self.WAITING

    def settle(self):
        """Вызов кончился → отменил ли его сторож по сроку."""
        if self.state == self.WAITING:
            self.state = self.SETTLED
        self.done.set()
        return self.state == self.FIRED


async def _guard(deadline, stopwatch):
    """Сторож срока: дождаться конца вызова или срока; срок вышел раньше — отменить задачу вызывающего."""
    try:
        if await stopwatch.wait_async(deadline.done, sanity=state.alive):
            return None
    except ClockWaitAbandonedError:
        return None                 # модуль выгружается или ядро завершено — стеречь нечего
    if deadline.state == _Deadline.WAITING:
        deadline.state = _Deadline.FIRED
        deadline.task.cancel()
    return None


def _failed(entry, key, message, *, notice=None, **values):
    """Оповещение оператору и исключение вызывающему. В оповещение — имя провайдера и причина `notice` (по умолчанию
    `message`), но не текст запроса (Redaction §14а): у чужого исключения текст может нести адрес со строкой запроса,
    поэтому туда идёт только его класс."""
    state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'search.provider_error',
                                   {'provider': entry.address, 'reason': message if notice is None else notice})
    error_class = ProviderTimeoutError if key == 'provider_timeout' else ProviderFailedError
    return error_class(key, f'search provider {entry.address!r}: {message}', provider=entry.address, **values)


async def _call(entry, query):
    """`entry.search(ctx, query)` под сроком; результат — как вернул провайдер."""
    seconds = state.SETTINGS.search.provider_timeout_s
    task = asyncio.current_task()
    deadline = _Deadline(task)
    state.CTX.kernel_spawn_task_non_atomic(_guard, deadline, state.CTX.kernel_create_stopwatch_atomic(seconds),
                                           name=f'срок провайдера {entry.address}')
    try:
        items = await entry.search(ProviderContext(entry.name), query)
    except asyncio.CancelledError:
        if deadline.settle():
            raise _timed_out(entry, task, seconds) from None
        raise
    except ProviderRefusedError as error:
        if deadline.settle():
            raise _timed_out(entry, task, seconds) from error
        raise _failed(entry, 'provider_failed', str(error), reason=str(error)) from error
    except Exception as error:      # noqa: BLE001 — провайдер — чужой код за конвенцией: его падение и ответ мира
        # (`OSError` акта) — «провайдер не справился» с докладом оператору и исключением вызывающему (арх §8), не
        # проглатывается.
        if deadline.settle():
            raise _timed_out(entry, task, seconds) from error
        reason = f'{type(error).__name__}: {error}'
        raise _failed(entry, 'provider_failed', reason, notice=type(error).__name__, reason=reason) from error
    if deadline.settle():
        # Срок вышел, а провайдер проглотил отмену и всё же вернул выдачу — срок вышел всё равно.
        raise _timed_out(entry, task, seconds)
    return items


def _timed_out(entry, task, seconds):
    """Отмена сторожа по сроку снимается и становится `ProviderTimeoutError`. Если задачу вызывающего отменяли ещё и
    извне (таймаут тула, выгрузка), снятие одной нашей отмены не гасит чужую — она уходит дальше `CancelledError`."""
    if task.uncancel() > 0:
        return asyncio.CancelledError()
    return _failed(entry, 'provider_timeout', f'no answer within {seconds} s', seconds=seconds)


async def _kind_of(chunk):
    """Тип чанка запроса для сверки с `accepts`: текстовый — `text`; бинарный — по байтам (подсказка — не тип,
    pitfalls «Подсказка типа — не тип»), не распознан — подсказка, нет и её — байты."""
    if isinstance(chunk, TextChunk):
        return TEXT_KIND
    detection = await state.CTX.kernel_detect_content_type_or_ambiguity_async(chunk, chunk.extension)
    return (detection.content_type or (chunk.type_hint or '').casefold() or OCTET_STREAM).casefold()


async def _converted(chunk, kind, accepts):
    """Чанк, который провайдер не принимает, — цепочкой маршрутизатора 043 в первый принимаемый тип, до которого есть
    маршрут; маршрута нет ни в один — `None`."""
    ctx = state.CTX
    for target in accepts:
        try:
            chain = ctx.kernel_find_route_non_atomic(kind, target)
        except EffectorRouteError:
            continue
        typed = chunk if (chunk.type_hint or '').casefold() == kind else ctx.kernel_copy_chunk_atomic(chunk,
                                                                                                       type_hint=kind)
        made = await chain.run_async(typed)
        return tuple(made) if isinstance(made, (tuple, list)) else (made,)
    return None


async def _fit_accepts(entry, query):
    """Сверка чанков запроса с `accepts` провайдера; модуль про типы не знает — сравнивает строки (арх §4)."""
    chunks, refused = [], []
    for chunk in query.chunks:
        kind = await _kind_of(chunk)
        if kind in entry.accepts:
            chunks.append(chunk)
            continue
        made = await _converted(chunk, kind, entry.accepts)
        if made is None:
            refused.append(kind)
        else:
            chunks.extend(made)
    if refused:
        kinds, accepts = ', '.join(dict.fromkeys(refused)), ', '.join(entry.accepts)
        raise QueryRejectedError('not_accepted', f'search provider {entry.address!r} does not accept {kinds}; it '
                                                 f'accepts: {accepts}', provider=entry.address, kinds=kinds,
                                 accepts=accepts)
    return SearchQuery(tuple(chunks), query.params)


def _check_query(query):
    """Запрос не пуст, текст не длиннее потолка (отказ, не обрезка — `general-coding` §4.2), `max_results` — целое."""
    if not query.chunks or (not query.text() and not query.binary_chunks()):
        raise QueryRejectedError('empty_query', 'the search query is empty')
    limit = state.SETTINGS.limits.query_max_chars
    length = len(query.text())
    if length > limit:
        raise QueryRejectedError('query_too_long', f'the search query is {length} characters, the limit is {limit}',
                                 limit=limit, length=length)
    wanted = query.params.get(PARAM_MAX_RESULTS)
    if wanted is not None and (isinstance(wanted, bool) or not isinstance(wanted, int) or wanted < 1):
        raise QueryRejectedError('bad_param', f'max_results must be an integer >= 1, got {wanted!r}',
                                 name=PARAM_MAX_RESULTS, reason=repr(wanted))
    previews = query.params.get(PARAM_FETCH_PREVIEWS)
    if previews is not None and not isinstance(previews, bool):
        raise QueryRejectedError('bad_param', f'fetch_previews must be bool, got {previews!r}',
                                 name=PARAM_FETCH_PREVIEWS, reason=repr(previews))


def _normalize(entry, items, query):
    """Выдача провайдера → список пунктов: форма проверена, число — до потолка, миниатюры — в потолке размера."""
    if not isinstance(items, (list, tuple)):
        raise _bad_answer(entry, f'search() must return a list of items, got {type(items).__name__}')
    cap = state.SETTINGS.search.max_results_cap
    wanted = query.params.get(PARAM_MAX_RESULTS)
    limit = min(wanted, cap) if wanted is not None else cap
    preview_limit = state.SETTINGS.limits.preview_max_bytes
    out = []
    for item in items[:limit]:
        if not isinstance(item, SearchResultItem):
            raise _bad_answer(entry, f'an item must be made by ctx.item(), got {type(item).__name__}')
        if not isinstance(item.url, str) or not item.url.strip():
            raise _bad_answer(entry, 'an item without an address')
        if not all(isinstance(chunk, Chunk) for chunk in item.chunks):
            raise _bad_answer(entry, 'item chunks must be chunks (ctx.text_chunk, ctx.binary_chunk)')
        chunks = tuple(TextChunk(texts.text('preview_too_big', limit=preview_limit))
                       if isinstance(chunk, BinaryChunk) and chunk.size > preview_limit else chunk
                       for chunk in item.chunks)
        out.append(SearchResultItem(item.url.strip(), chunks, item.rank, dict(item.extra)))
    return out


def _bad_answer(entry, reason):
    return _failed(entry, 'provider_bad_answer', reason, reason=reason)


async def resolve_async(provider):
    """Запись провайдера: имя (или умолчание из настроек) после того, как перечень собран."""
    seconds = state.SETTINGS.search.provider_timeout_s
    if not state.READY.is_set():
        ready = await state.CTX.kernel_create_stopwatch_atomic(seconds).wait_async(state.READY, sanity=state.alive)
        if not ready:
            raise QueryRejectedError('not_ready', 'the list of search providers is not collected yet')
    name = provider if provider is not None and provider.strip() else state.SETTINGS.search.default_provider
    return registry.find(name)


async def search_web(query, provider=None):
    """Путь запроса публичной функции: запрос (`SearchQuery`, строка или `{chunks, params}`) → список
    `SearchResultItem` (наружу их превращает в словари `public/api.py`). Отказы: `ProviderNotFoundError` (LookupError), `QueryRejectedError` (ValueError),
    `ProviderFailedError` / `ProviderTimeoutError` (RuntimeError)."""
    query = query_of(query)
    entry = await resolve_async(provider)
    return await search_with(entry, query)


async def search_with(entry, query):
    """Поиск выбранным провайдером: проверка → сверка типов → вызов → нормализация."""
    _check_query(query)
    query = await _fit_accepts(entry, query)
    items = await _call(entry, query)
    return _normalize(entry, items, query)
