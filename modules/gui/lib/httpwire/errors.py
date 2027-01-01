# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ошибки протокола: что не так и каким кодом ответить."""


class ProtocolError(ConnectionError):
    """Собеседник нарушил протокол (битый ответ, оборванное тело): для вызывающего — сбой соединения, ответ мира
    (`ConnectionError` — наследник `OSError`), чтобы политики повтора узнавали его как обрыв."""


class RequestError(Exception):
    """Входящий запрос нельзя принять: `status` — код, которым сервер отвечает сам (400 / 414 / 431 / 501 / 505),
    `detail` — причина словами (в ответ не уходит, только в диагностику)."""

    def __init__(self, status, detail):
        self.status = status
        self.detail = detail
        super().__init__(f'HTTP {status}: {detail}')
