# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Токен-утверждения (каталог 042_builtin, асинхронный вид v26.53-z; ТЗ 1.11г §1 п.29, §2.8):
`str.token_count_in_range`, `chunk.token_count_in_range`, `msg.total_token_count_in_range`.

Считает менеджер мультимодального контента (`ctx.multimodal`): строка — оценщиком текста, чанк — функцией токенов
(текст — оценщиком, бинарный — анализатором типа). Мгновенный синхронный ответ — только из готового кеша токенов
чанка; у строки кеша нет — только асинхронно. «Не посчитано» (нет подсказки или анализатора) — провал с причиной,
а не ошибка. Движок не меняется: только тела и крючки готовности.
"""
from kernel.rules import reasons
from kernel.rules.builtin._base import BuiltinSpec, P, Why, expect, in_range, is_chunk, is_msg, is_text_chunk, proses

_KIND = P('kind', 'choice', 'any', ('text', 'binary', 'any'))
_RANGE = (P('min', 'int'), P('max', 'int'))
_STR_PROSE = ('примерно от {min} до {max} токенов', 'approximately {min} to {max} tokens')
_SET_PROSE = ('примерно от {min} до {max} токенов ({kind})', 'approximately {min} to {max} tokens ({kind})')


def _kind_ok(chunk, kind):
    return kind == 'any' or (kind == 'text') == is_text_chunk(chunk)


def _verdict(result, argument, ctx, params, prose):
    """Возврат тела → результат узла (как у обёртки листа): `True`, иначе причина по запросу."""
    if result is True:
        return True
    if not ctx.wants_reason:
        return False
    if isinstance(result, Why):
        return ctx.text(result.ru, result.en)
    return reasons.unmet(ctx, argument, prose.get(ctx.language, prose['en'])(params))


def _uncounted(chunks):
    names = ', '.join(f'{chunk.visible_name} ({chunk.type_hint or "без подсказки"})' for chunk in chunks)
    return Why(f'токены не посчитаны: нет анализатора токенов для {names}',
               f'tokens are not counted: no token analyzer for {names}')


def _chunks_of(argument, kind):
    return [chunk for chunk in argument.chunks_non_atomic() if _kind_ok(chunk, kind)]


# --- строка ---

def _str_ready(argument, **params):
    return False                               # у строки кеша нет: мгновенного ответа не бывает


def _str_sync(argument, ctx, **params):
    return False


async def _str_async(argument, ctx, min, max):
    if not isinstance(argument, str):
        return _verdict(expect('str', argument), argument, ctx, {'min': min, 'max': max}, _STR_SPEC_PROSE)
    count = ctx.multimodal.estimate_text_tokens(argument)
    return _verdict(in_range(count, min, max), argument, ctx, {'min': min, 'max': max}, _STR_SPEC_PROSE)


# --- чанк ---

def _chunk_count(ctx, argument, kind, compute):
    if not is_chunk(argument):
        return expect('chunk', argument)
    if not _kind_ok(argument, kind):
        return Why(f'чанк не того вида (нужен: {kind})', f'the chunk is not of the kind {kind}')
    manager = ctx.multimodal
    count = manager.kernel_get_chunk_tokens_non_atomic(argument) if compute else manager.cached_chunk_tokens(argument)
    return count


def _chunk_ready(argument, ctx, min, max, kind):
    return is_chunk(argument) and ctx.multimodal.cached_chunk_tokens(argument) is not None


def _chunk_answer(argument, ctx, min, max, kind, compute):
    params = {'min': min, 'max': max, 'kind': kind}
    count = _chunk_count(ctx, argument, kind, compute)
    if isinstance(count, Why):
        return _verdict(count, argument, ctx, params, _SET_SPEC_PROSE)
    if count is None or count < 0:
        return _verdict(_uncounted((argument,)), argument, ctx, params, _SET_SPEC_PROSE)
    return _verdict(in_range(count, min, max), argument, ctx, params, _SET_SPEC_PROSE)


def _chunk_sync(argument, ctx, min, max, kind):
    return _chunk_answer(argument, ctx, min, max, kind, compute=False)


async def _chunk_async(argument, ctx, min, max, kind):
    return _chunk_answer(argument, ctx, min, max, kind, compute=True)


# --- сообщение ---

def _msg_ready(argument, ctx, min, max, kind):
    if not is_msg(argument):
        return False
    manager = ctx.multimodal
    return all(manager.cached_chunk_tokens(chunk) is not None for chunk in _chunks_of(argument, kind))


def _msg_answer(argument, ctx, min, max, kind, compute):
    params = {'min': min, 'max': max, 'kind': kind}
    if not is_msg(argument):
        return _verdict(expect('msg', argument), argument, ctx, params, _SET_SPEC_PROSE)
    chunks = _chunks_of(argument, kind)
    manager = ctx.multimodal
    if compute:
        total, uncounted = manager.kernel_get_chunks_tokens_non_atomic(chunks)
    else:
        counts = [manager.cached_chunk_tokens(chunk) for chunk in chunks]
        uncounted = tuple(chunk for chunk, count in zip(chunks, counts) if count is None or count < 0)
        total = sum(count for count in counts if count is not None and count >= 0)
    if uncounted:
        return _verdict(_uncounted(uncounted), argument, ctx, params, _SET_SPEC_PROSE)
    return _verdict(in_range(total, min, max), argument, ctx, params, _SET_SPEC_PROSE)


def _msg_sync(argument, ctx, min, max, kind):
    return _msg_answer(argument, ctx, min, max, kind, compute=False)


async def _msg_async(argument, ctx, min, max, kind):
    return _msg_answer(argument, ctx, min, max, kind, compute=True)


_STR_SPEC_PROSE = proses(*_STR_PROSE)
_SET_SPEC_PROSE = proses(*_SET_PROSE)

str_token_count_in_range = BuiltinSpec('str.token_count_in_range', _str_sync, _RANGE, True, _STR_PROSE[0],
                                       _STR_SPEC_PROSE, can_run_sync=_str_ready, body_async=_str_async)
chunk_token_count_in_range = BuiltinSpec('chunk.token_count_in_range', _chunk_sync, _RANGE + (_KIND,), True,
                                         _SET_PROSE[0], _SET_SPEC_PROSE, can_run_sync=_chunk_ready,
                                         body_async=_chunk_async)
msg_total_token_count_in_range = BuiltinSpec('msg.total_token_count_in_range', _msg_sync, _RANGE + (_KIND,), True,
                                             _SET_PROSE[0], _SET_SPEC_PROSE, can_run_sync=_msg_ready,
                                             body_async=_msg_async)
