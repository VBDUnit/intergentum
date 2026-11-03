# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Поддельный модуль `compress` стенда скачивания: публичная функция `compress_chunks` (асинхронная, сигнатура
настоящей: `chunks, policy=None, meta=None, model_selector=None` → `(чанки, отчёт)`) запоминает вызовы в `CALLS` и
отвечает текстом «COMPRESSED <n> bytes»; `SUCCESS[0] = False` — отчёт неуспеха (чанки как были); `drop()` снимает
функцию — «модуль сжатия исчез».

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.modules import FUNCTION_ASYNC

CALLS = []
SUCCESS = [True]
CTX = []
NAME = 'compress_chunks'


async def compress_chunks(chunks, policy=None, meta=None, model_selector=None):
    chunks = tuple(chunks)
    size = sum(chunk.size if isinstance(chunk, BinaryChunk) else len(chunk.text.encode('utf-8')) for chunk in chunks)
    CALLS.append({'chunks': chunks, 'policy': policy, 'meta': dict(meta or {}), 'selector': model_selector,
                  'size': size})
    if not SUCCESS[0]:
        return chunks, {'success': False}
    return (TextChunk(f'COMPRESSED {size} bytes'),), {'success': True}


def drop():
    CTX[0].kernel_unregister_public_function_atomic(NAME)
    CTX[:] = []


def init(ctx):
    CALLS.clear()
    SUCCESS[:] = [True]
    CTX[:] = [ctx]
    ctx.kernel_register_public_function_atomic(NAME, compress_chunks, 'сжать чанки (подделка)', FUNCTION_ASYNC)
    return None


def unload(ctx):
    if CTX:
        ctx.kernel_unregister_public_function_atomic(NAME)
    return None


def get_i_state(ctx, capture, tool_activities):
    return None


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    return None
