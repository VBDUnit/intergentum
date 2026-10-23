# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Запрос браузера, как его отдал приём `net`: путь без query, параметры query, заголовки (имена в нижнем регистре),
адрес клиента и тело порциями. Порции приходят тем же приёмом, что и новые запросы, — цикл приёма сервера раскладывает
их по запросам (`feed`), обработчик забирает (`read_body`). Потолок тела — у gui (413): `net` тело не режет."""
from sync.async_floor import AsyncQueue

#: Конец тела в очереди порций.
_END = None
_HEX = '0123456789abcdefABCDEF'


def percent_decode(text, *, plus=False):
    """`%XX` → байты → UTF-8 (битые последовательности — знаком замены); `plus` — `+` значит пробел (query).
    Своё, а не `urllib.parse`: модуль `urllib` — дверь в сеть, линтер внешнего мира его не пускает."""
    out = bytearray()
    index = 0
    while index < len(text):
        char = text[index]
        if char == '%' and index + 2 < len(text) and text[index + 1] in _HEX and text[index + 2] in _HEX:
            out.append(int(text[index + 1:index + 3], 16))
            index += 3
            continue
        out += b' ' if (plus and char == '+') else char.encode('utf-8')
        index += 1
    return out.decode('utf-8', errors='replace')


def split_target(target):
    """Путь запроса как пришёл (`/api/stream?session=…&from=…`) → (путь, параметры; повтор — последний)."""
    path, _, query = target.partition('?')
    path = path.partition('#')[0]
    params = {}
    for pair in query.partition('#')[0].split('&'):
        if pair:
            name, _, value = pair.partition('=')
            params[percent_decode(name, plus=True)] = percent_decode(value, plus=True)
    return percent_decode(path) or '/', params


class BodyTooLarge(Exception):
    """Тело больше потолка — ответить 413, не дочитывая (остаток порций `net` не пришлёт)."""


class Request:
    __slots__ = ('session', 'method', 'path', 'query', 'headers', 'address', 'first', 'more', 'started', '_portions',
                 '_alive')

    def __init__(self, item, alive):
        self.session = item['session']
        self.method = str(item.get('method', '')).upper()
        self.path, self.query = split_target(str(item.get('path') or '/'))
        self.headers = {str(name).lower(): value for name, value in (item.get('headers') or {}).items()}
        client = item.get('client') or {}
        self.address = str(client.get('address', ''))           # канон net §10 (v26.86): `client: {address, port}`
        self.first = bytes(item.get('body') or b'')
        self.more = bool(item.get('more'))
        #: Ответ начат (первая порция ушла) — 500 на поломку уже не послать.
        self.started = False
        self._portions = AsyncQueue(name='gui-request-body') if self.more else None
        self._alive = alive

    def feed(self, item):
        """Порция тела от цикла приёма."""
        self._portions.enqueue(bytes(item.get('body') or b''))
        if not item.get('more'):
            self._portions.enqueue(_END)

    def stop(self):
        """Сервер гаснет — разбудить ждущего тела."""
        if self._portions is not None:
            self._portions.enqueue(_END)

    async def read_body(self, limit):
        """Тело целиком не больше `limit` байт; больше — `BodyTooLarge` (дальше не читаем)."""
        body = bytearray(self.first)
        if len(body) > limit:
            raise BodyTooLarge(len(body))
        if not self.more:
            return bytes(body)
        while True:
            portion = await self._portions.dequeue(self._alive)
            if portion is _END:
                return bytes(body)
            body += portion
            if len(body) > limit:
                raise BodyTooLarge(len(body))

    def token(self):
        """Токен запроса: заголовок `X-Token` либо параметр `?token=`."""
        return self.headers.get('x-token') or self.query.get('token') or ''
