# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Исключения библиотеки.

Всё, что значит «внешний мир повёл себя плохо», — наследники OSError (§7 ТЗ).
Ошибки вызывающего — ValueError / TypeError.
"""

__all__ = [
    'ChromewireError', 'TLSAlertError', 'CertificateError', 'ProtocolError',
    'StreamResetError', 'ConnectionClosedError', 'UnsupportedError', 'ALERT_NAMES',
    'VegetativePanic', 'SerotoninExhausted', 'CortisolCeiling',
]

# Названия алертов TLS (RFC 8446 §6) — для понятных сообщений.
from ._const import FrozenMap

ALERT_NAMES = FrozenMap({
    0: 'close_notify', 10: 'unexpected_message', 20: 'bad_record_mac', 22: 'record_overflow',
    40: 'handshake_failure', 42: 'bad_certificate', 43: 'unsupported_certificate',
    44: 'certificate_revoked', 45: 'certificate_expired', 46: 'certificate_unknown',
    47: 'illegal_parameter', 48: 'unknown_ca', 49: 'access_denied', 50: 'decode_error',
    51: 'decrypt_error', 70: 'protocol_version', 71: 'insufficient_security', 80: 'internal_error',
    86: 'inappropriate_fallback', 90: 'user_canceled', 109: 'missing_extension',
    110: 'unsupported_extension', 112: 'unrecognized_name', 113: 'bad_certificate_status_response',
    115: 'unknown_psk_identity', 116: 'certificate_required', 120: 'no_application_protocol',
})


class ChromewireError(OSError):
    """Общий предок: сеть или сервер повели себя не так."""


class TLSAlertError(ChromewireError):
    """Сервер прислал алерт TLS."""

    def __init__(self, description: int, message: str = ''):
        self.description = description
        name = ALERT_NAMES.get(description, 'неизвестный')
        text = f'сервер прислал алерт TLS {description} ({name})'
        if message:
            text += f': {message}'
        super().__init__(text)


class CertificateError(ChromewireError):
    """Сертификат сервера не прошёл проверку."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(f'сертификат не принят: {reason}')


class ProtocolError(ChromewireError):
    """Сервер нарушил протокол TLS или HTTP."""

    def __init__(self, message: str, alert: int | None = None):
        # alert — код алерта TLS, который библиотека отправила (или отправила бы) серверу.
        self.alert = alert
        super().__init__(message)


class UnsupportedError(ChromewireError):
    """Сервер требует того, чего библиотека не умеет (алгоритм, кривая, тип ключа, шифр, версия…).

    Не отказ проверки: сертификат не «плохой», сервер не «нарушил протокол» — просто это вне умений
    библиотеки. Повтор другим TLS-стеком здесь законен: он проверит всё сам. Отказы по существу —
    CertificateError, ProtocolError, TLSAlertError, VegetativePanic — повторять нельзя.

    what — что именно, коротко по-английски (для оповещения оператору): 'ML-DSA-65 signature',
    'certificate key P-521', 'TLS 1.0', …; alert — алерт, который библиотека отправила серверу (или None).
    """

    def __init__(self, what: str, message: str = '', alert: int | None = None):
        self.what = what
        self.alert = alert
        super().__init__(f'не поддержано: {what}' + (f' — {message}' if message else ''))


class StreamResetError(ChromewireError):
    """Сервер сбросил поток HTTP/2 (RST_STREAM)."""

    def __init__(self, code: int, message: str = ''):
        self.code = code
        super().__init__(message or f'сервер сбросил поток HTTP/2, код {code}')


class ConnectionClosedError(ChromewireError):
    """Соединение закрыто раньше конца ответа."""


# ---- вегетативная защита: организм испугался --------------------------------------------------
# Отдельная ветка: «стало страшно продолжать» ≠ «сервер прислал мусор». Наследники OSError, потому
# что причина — поведение внешнего мира (§7 ТЗ), но тип свой: вызывающий отличит бомбу от битого ответа.

class VegetativePanic(ChromewireError):
    """Организм отказался продолжать из-за ресурсной тревоги.

    operation — на какой операции испугался; hormone — 'serotonin' или 'cortisol'.
    """

    hormone = None

    def __init__(self, operation, detail=''):
        self.operation = operation
        self.detail = detail
        what = {'serotonin': 'кончился серотонин', 'cortisol': 'кортизол упёрся в потолок'}.get(self.hormone, 'паника')
        msg = f'{what} на операции «{operation}»'
        if detail:
            msg += f' ({detail})'
        super().__init__(msg)


class SerotoninExhausted(VegetativePanic):
    """Кончился запас работы и терпимости: флуд, перемол, упорство, затянутое ожидание."""

    hormone = 'serotonin'


class CortisolCeiling(VegetativePanic):
    """Пик одновременно живой памяти упёрся в потолок (отказ до выделения, не после)."""

    hormone = 'cortisol'
