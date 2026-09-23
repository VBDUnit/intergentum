# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Диагностируемые ошибки менеджера событий (`general-coding` §4.6: класс + причина + место + контекст)."""


class EventKindError(ValueError):
    """Регистрация типа события отвергнута гейтом: коллизия, имя, скоуп."""


class SubscriptionError(ValueError):
    """Подписка/отписка отвергнута гейтом: типа нет, повтор обработчика, форма ↔ класс, чужая подписка."""


class SubscriptionRingError(SubscriptionError):
    """Подписка замыкает кольцо `emits` через синхронные рёбра."""

    def __init__(self, ring, text):
        super().__init__(text)
        self.ring = ring


class EventScopeError(RuntimeError):
    """Постфикс имени события не совпал с контекстом эмита (под замком / вне)."""


class EventCascadeError(RuntimeError):
    """Каскад глубже порога или повтор в хвосте цепочки."""

    def __init__(self, text, depth, tail):
        super().__init__(text)
        self.depth = depth
        self.tail = tail


class EventVetoedError(RuntimeError):
    """Событие «перед …» ветировано: эмитирующая операция превращает вето в эту ошибку вызвавшему."""

    def __init__(self, event, vetoes):
        reasons = '; '.join(f'{owner}: {reason}' for owner, reason in vetoes)
        super().__init__(f'событие «{event}» ветировано — {reasons}')
        self.event = event
        self.vetoes = vetoes


class PayloadSubstitutionError(ValueError):
    """Обработчик подменил поле, не объявленное типом нагрузки подменяемым."""
