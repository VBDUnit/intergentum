# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля сетевых протоколов — только то, чего в сущностях ядра нет: контекст, настройки, имена
зарегистрированного (для снятия) и подписки. Живые ресурсы (слушатели, сессии) — в карантине актов модуля: их видят
только тела актов (навык `acts` §8)."""
from sync.collections_concurrent import ConcurrentDict

CTX = None
SETTINGS = None
ACTS = ()
TOOLS = ()
SUBSCRIPTIONS = ()
#: Когда последний раз оповещали о давлении на потолок слушателя: (адрес, порт) → грубые монотонные секунды.
LIMIT_NOTICES = ConcurrentDict('net.limit_notices')
#: Когда последний раз оповещали о запасном пути «как Chrome» → обычное: (хост, что не поддержано) → грубые секунды.
FALLBACK_NOTICES = ConcurrentDict('net.fallback_notices')


def reset():
    global CTX, SETTINGS, ACTS, TOOLS, SUBSCRIPTIONS, LIMIT_NOTICES, FALLBACK_NOTICES
    CTX = None
    SETTINGS = None
    ACTS = ()
    TOOLS = ()
    SUBSCRIPTIONS = ()
    LIMIT_NOTICES = ConcurrentDict('net.limit_notices')
    FALLBACK_NOTICES = ConcurrentDict('net.fallback_notices')
