# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние фикстуры стенда процессной комнаты: контекст, захваченный канал, корневая комната ребёнка."""
import contextvars

CTX = None
HANDLE = None
ROOM_ID = None
ROOT_ID = None
#: Флаг перекачки: сообщение, которое положила сама перекачка из канала, обратно в канал не отправляется.
PUMPING = contextvars.ContextVar('stand_rooms_pumping', default=False)
#: Сообщения на отправку вверх в порядке появления (заполняет синхронный обработчик, вычерпывает задача).
OUTBOX = []
#: Что уже ушло вверх (по id): финальное сообщение корня приходит и событием финала, и может прийти добавлением.
SENT = set()
SHUTTING_DOWN = False
