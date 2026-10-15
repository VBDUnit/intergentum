# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ошибки транспорта между процессами (ТЗ 1.11б §2.9). Модуль — лист: ядра не импортирует."""

#: Причины закрытия приёмопередатчика.
CLOSE_EOF = 'eof'
CLOSE_PROTOCOL_ERROR = 'protocol_error'
CLOSE_CLOSED = 'closed'
CLOSE_PEER_DEAD = 'peer_dead'
#: Задача (поток) чтения упала не по протоколу — любое исключение вне разбора единиц (арх 075 §2; ТЗ 1.15ж, пакет 1.4).
CLOSE_READER_FAILED = 'reader_failed'
#: Очередь принятых единиц переполнена: читатель не успевает, рост без края запрещён (ТЗ 1.15ж, пакет 6.23).
CLOSE_OVERFLOW = 'overflow'
CLOSE_REASONS = (CLOSE_EOF, CLOSE_PROTOCOL_ERROR, CLOSE_CLOSED, CLOSE_PEER_DEAD, CLOSE_READER_FAILED, CLOSE_OVERFLOW)


class TransportError(RuntimeError):
    """Корень ошибок транспорта."""


class TransportProtocolError(TransportError):
    """Поток не соответствует протоколу: чужие байты на месте заголовка, усечённая единица, длина сверх потолка,
    битый блок. После неё декодер непригоден, приёмопередатчик закрывается."""

    def __init__(self, message, *, position=None, tail=b''):
        super().__init__(message)
        self.position = position
        self.tail = bytes(tail)

    def again(self):
        """Тот же отказ свежим экземпляром — для очередного вызывающего (свой объект — своя трасса)."""
        return type(self)(self.args[0], position=self.position, tail=self.tail)


class TransportClosedError(TransportError):
    """Операция на закрытом приёмопередатчике или канале; `reason` — одна из `CLOSE_REASONS`."""

    def __init__(self, reason, message=None):
        self.reason = reason
        super().__init__(message or f'транспорт закрыт ({reason})')

    def again(self):
        """Тот же отказ свежим экземпляром — для очередного вызывающего (свой объект — своя трасса)."""
        return type(self)(self.reason, self.args[0])


class TransportCapabilityError(TransportError, TypeError):
    """Протокол не умеет запрошенного: объекты в текстовом протоколе и подобное."""


class TransportChannelError(TransportError):
    """У канала нет запрошенной стороны (не дан талон или дескриптор) либо сторона уже закрыта."""


class ActsRequiredError(TransportError):
    """`DescriptorChannel` в процессе, где стартовал менеджер внешнего взаимодействия: внешний мир только через акты."""
