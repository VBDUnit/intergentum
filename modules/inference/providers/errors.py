# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ответы провайдера, которые не поток (арх инференса §6.3, §8.2): ответ внешнего мира — подклассы `OSError`, как
и сетевые обрывы (навык `modules` §12: ответ мира из акта — штатный исход). Политика ретрая различает их по виду:
код HTTP с первыми символами тела (без секретов — тело провайдера токенов не содержит, а печатается только начало) и
событие ошибки в теле потока после HTTP 200."""

#: Сколько символов тела ответа уходит в оповещение (ТЗ 2.2 §2.5).
BODY_HEAD = 192


class ProviderConfigurationError(OSError):
    """Параметры подключения требуют исправления до отправки запроса."""


class ProviderHTTPError(OSError):
    """Сервер ответил кодом ошибки."""

    def __init__(self, status, body=''):
        self.status = status
        self.body = (body or '')[:BODY_HEAD]
        super().__init__(f'HTTP {status}: {self.body}')


class StreamBodyError(OSError):
    """В теле потока пришло событие ошибки (`data: {"error": …}` после HTTP 200)."""

    def __init__(self, body=''):
        self.body = (body or '')[:BODY_HEAD]
        super().__init__(f'ошибка в теле потока: {self.body}')
