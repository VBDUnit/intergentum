# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Брошенные потоки записи лентовых точек (`feed_stream`): лента удалена — её потоки снимаются.

Подписка асинхронная: ни вето, ни подмены не нужно, порядок не важен (поток удалённой ленты дописать уже нельзя —
`activity_of` её не найдёт). Цепочка: обработчик только убирает записи из словаря модуля — событий не рождает,
колец нет (`emits` пуст)."""
from modules.files import feed_stream


async def on_activity_deleted(payload):
    feed_stream.drop_activity(payload.activity_id)
    return None
