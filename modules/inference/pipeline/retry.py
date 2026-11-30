# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Классы сбоев генерации для политики ретрая (арх инференса §3.5, §6.3, §8.2; ТЗ 2.2 §2.5): по виду ответа мира.

Не ретраятся: ошибка рендера шаблона там, где диалект её так понимает (`template_error_is_client`: 500 с телом ошибки
шаблона), событие ошибки в теле потока с признаком плохого запроса из диалекта (`body_error_final_signs`), 4xx кроме 408
и 429 — запрос не станет лучше от повтора. Ретраятся: 429 (устойчивые — провайдер «остывает»), отказ соединения (сервер
не запущен), прочие сетевые обрывы и 5xx, событие ошибки в теле без такого признака — сбой движка (`terminated`,
`fetch failed`, выгрузка модели: решение владельца 10.11, трасса `stable`). Зря повторить плохой запрос — несколько
лишних попыток в пределах `retry_max`; зря не повторить сбой движка — агент (узел графа) стоит молча."""
from modules.inference.providers.errors import ProviderConfigurationError, ProviderHTTPError, StreamBodyError

KIND_CONFIGURATION = 'configuration'
KIND_REJECTED = 'rejected'
KIND_TEMPLATE = 'template'
KIND_BODY = 'body'
KIND_THROTTLED = 'throttled'
KIND_UNREACHABLE = 'unreachable'
KIND_NETWORK = 'network'
FINAL = (KIND_CONFIGURATION, KIND_REJECTED, KIND_TEMPLATE, KIND_BODY)
#: Признаки ошибки рендера шаблона в теле 500 (арх §8.2).
TEMPLATE_SIGNS = ('Jinja Exception', 'must be at the beginning', 'roles must alternate', 'jinja template')
RETRIABLE_4XX = (408, 429)


def classify(error, quirks):
    if isinstance(error, ProviderConfigurationError):
        return KIND_CONFIGURATION
    if isinstance(error, StreamBodyError):
        body = error.body.casefold()
        final = quirks.stream_error_in_body and any(sign.casefold() in body for sign in quirks.body_error_final_signs)
        return KIND_BODY if final else KIND_NETWORK
    if isinstance(error, ProviderHTTPError):
        if error.status == 429:
            return KIND_THROTTLED
        if 400 <= error.status < 500 and error.status not in RETRIABLE_4XX:
            return KIND_REJECTED
        if error.status == 500 and quirks.template_error_is_client and \
                any(sign.casefold() in error.body.casefold() for sign in TEMPLATE_SIGNS):
            return KIND_TEMPLATE
        return KIND_NETWORK
    if isinstance(error, ConnectionRefusedError):
        return KIND_UNREACHABLE
    return KIND_NETWORK
