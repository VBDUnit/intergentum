# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обработчики ленты (ТЗ 2.3 §2.3): добавление сообщения и переход флага стрима `inference.token_receiving`
true→false — оба ведут в один синхронный конвейер под замком ядра (`launch.pipeline.handle`).

Цепочка событий (навык `event-handlers` §7): конвейер ставит ответы (вставка сообщения), заменяет содержимое
(секреты), создаёт инструментальные активности, дописывает чанк в первое сообщение, правит мету сообщения
(`recognizer.scanned`) и активности (накопитель замечаний), добавляет замечания и вопросы в конец ленты. Обратно
в этот обработчик: свои добавления в каскаде не доставляются (анти-эхо), вне каскада их отсекают гейты автора,
`answer` и `recognizer.scanned`; своя правка меты — не переход флага стрима. Прерывание тула чужим сообщением
(`launch/interrupt.py`) кладёт сигнал задачей — синхронно событий не рождает. Кольцо через модель (замечание →
инференс → новое сообщение) затухает смыслом."""
from kernel.activities import MESSAGE_CHANGED_EVENTS, added_messages
from modules.recognizer.handlers import paths
from modules.recognizer import state
from modules.recognizer.launch import interrupt, pipeline

TOKEN_RECEIVING_KEY = 'inference.token_receiving'


def on_message_added(payload):
    if payload.event in MESSAGE_CHANGED_EVENTS:
        paths.on_feed_changed(payload)
    for activity_id, message in added_messages(payload):
        interrupt.on_added(state.CTX, activity_id, message)
        pipeline.handle(state.CTX, activity_id, message)
    return None


def on_message_meta_changed(payload):
    """Только переход флага стрима true→false: сообщение дописано — его время разбора (арх §15)."""
    paths.on_feed_changed(payload)
    if not any(change.name == TOKEN_RECEIVING_KEY and change.old is True and change.new is not True
               for change in payload.meta_changes):
        return None
    pipeline.handle(state.CTX, payload.activity_id, payload.message)
    return None
