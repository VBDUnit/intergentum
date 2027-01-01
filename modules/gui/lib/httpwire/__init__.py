# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""httpwire — протокол HTTP/1.1 без ввода-вывода: на вход байты, на выход байты и разобранные структуры.

Сокетов, потоков, времени и системы либа не знает: кто читает и пишет сокет — решает вызывающий (тела сетевых актов).
Поэтому одна и та же либа служит серверу и клиенту модуля `net` и собственным сетевым актам других модулей (копия
либы у них, оригинал — в модуле `net`). Стандарт — RFC 9110 (семантика) и RFC 9112 (синтаксис HTTP/1.1).

Состав: `errors` — классы ошибок; `head` — общее для голов (конец головы, поля заголовков, keep-alive); `request` —
запрос (разбор входящего, сборка исходящего); `response` — ответ (сборка, разбор входящего, способ передачи тела);
`body` — тело по длине и `chunked` (порционный разбор и сборка); `lines` — нарезка тела на строки с потолком
(построчные протоколы вроде SSE); `proxy` — выбор прокси по окружению, `CONNECT`, Basic; `pool` — правила пула
соединений; `ws` — веб-сокеты (рукопожатие, кадры, сообщения); `status` — тексты кодов ответа.
"""
from . import pool, proxy, ws
from .body import ChunkedDecoder, LengthDecoder, encode_chunk, last_chunk
from .errors import ProtocolError, RequestError
from .head import find_head_end, keep_alive, merge_fields
from .lines import LineSplitter, LineTooLongError
from .request import Request, build_request_head, parse_request_head, request_body_framing
from .response import Response, build_response_head, parse_response_head, response_body_framing
from .status import reason

__version__ = '0.4.1'

__all__ = ('pool', 'proxy', 'ws', 'ChunkedDecoder', 'LengthDecoder', 'encode_chunk', 'last_chunk', 'ProtocolError',
           'RequestError', 'find_head_end', 'keep_alive', 'merge_fields', 'LineSplitter', 'LineTooLongError',
           'Request', 'build_request_head', 'parse_request_head', 'request_body_framing', 'Response', 'build_response_head',
           'parse_response_head', 'response_body_framing', 'reason')
