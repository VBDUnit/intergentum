# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""httpwire — протокол HTTP/1.1 без ввода-вывода: на вход байты, на выход байты и разобранные структуры.

Сокетов, потоков, времени и системы либа не знает: кто читает и пишет сокет — решает вызывающий (тела сетевых актов).
Поэтому одна и та же либа служит серверу и клиенту модуля `net` и собственным сетевым актам других модулей (копия
либы у них, оригинал — в модуле `net`). Стандарт — RFC 9110 (семантика) и RFC 9112 (синтаксис HTTP/1.1).

Состав: `errors` — классы ошибок; `head` — стартовая строка и заголовки (разбор и сборка); `body` — тело по длине и
`chunked` (порционный разбор и сборка); `status` — тексты кодов ответа.
"""
from .body import ChunkedDecoder, LengthDecoder, encode_chunk, last_chunk
from .errors import ProtocolError, RequestError
from .head import (Request, build_response_head, find_head_end, keep_alive, parse_request_head, request_body_framing)
from .status import reason

__version__ = '0.1.0'

__all__ = ('ChunkedDecoder', 'LengthDecoder', 'encode_chunk', 'last_chunk', 'ProtocolError', 'RequestError', 'Request',
           'build_response_head', 'find_head_end', 'keep_alive', 'parse_request_head', 'request_body_framing',
           'reason')
