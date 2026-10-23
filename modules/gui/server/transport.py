# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Транспорт интерфейса — серверные акты модуля `net` (канон `net` §10, v26.77–78; ответы сессии `net` 23.10). Одно
место, где gui знает имена и порядок аргументов этих актов: расхождение с настоящим `net` правится здесь.

Все четыре акта асинхронные. Сессия — один запрос: каждый запрос — новый элемент приёма с новым талоном; после
последней порции ответа талон погашен. Длину и кодирование передачи ставит `net`; gui не ставит `Content-Length`,
`Transfer-Encoding`, `Connection`. Клиент ушёл — `ConnectionError` (штатно); срок записи вышел — `TimeoutError`,
сессия закрыта. Пределы протокола (414, 431, 400, 501, 505, 503) режет `net` сам."""

LISTEN = 'net.http_server.listen'
ACCEPT_BEGIN = 'net.http_server.accept.begin'
ACCEPT_NEXT = 'net.http_server.accept.next'
ACCEPT_FINISH = 'net.http_server.accept.finish'
SEND = 'net.http_server.send'
CLOSE = 'net.http_server.close'
LOCAL_ADDRESSES = 'net.local.addresses'


class Transport:
    """Вызовы серверных актов от имени исполнения `launch_gui` (кадр тула и скоуп актов — из контекста вызова)."""

    def __init__(self, ctx):
        self._ctx = ctx

    async def _run(self, name, *args):
        return (await self._ctx.kernel_get_act_atomic(name).run_async(*args)).value

    async def listen(self, config, write_timeout):
        return await self._run(LISTEN, config.port, config.bind, config.tls_cert or None, config.tls_key or None,
                               None, None, None, float(write_timeout))

    async def accept_begin(self, listener):
        return await self._run(ACCEPT_BEGIN, listener)

    async def accept_next(self, iterator):
        """Новый запрос (`session`, `method`, `path`, `headers`, `body`, `more`, `client`), порция тела (`session`,
        `body`, `more`) или конец `{'done': True}` — слушатель закрыт."""
        return await self._run(ACCEPT_NEXT, iterator)

    async def accept_finish(self, iterator):
        return await self._run(ACCEPT_FINISH, iterator)

    async def send(self, session, status=None, headers=None, body=b'', more=False, timeout=None):
        """Порция ответа → сколько байт ждёт в буфере соединения."""
        return await self._run(SEND, session, status, headers, body, more, timeout)

    async def close(self, talon):
        return await self._run(CLOSE, talon)

    async def local_addresses(self):
        return await self._run(LOCAL_ADDRESSES)
