# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обработчик «перед удалением активности» (арх §16) — единственная подписка модуля.

Цепочка событий (навык event-handlers §7): рефлекс заменяет слот или добавляет сообщение → пары событий
`kernel_replace_or_add_message_atomic` / `kernel_add_message_atomic` → синхронные подписчики лент (инференс будит
генерацию задачей — асинхронное ребро). Обратно к «перед удалением» цепочка приходит только через смерть другой
активности (каждая умирает один раз) — кольцо затухает по построению. Своих удалений рефлекс не делает."""
from modules.forwarding import reflex, state, stub


def on_activity_deleting(payload):
    # Гейт — один: корневая комнаты (её лента — лента комнаты у эмиттера; наружу доставит смерть самой комнаты).
    if payload.is_root:
        return None
    reflex.deliver(state.CTX, payload.activity_id, state.SETTINGS, stub.next_text)
    return None
