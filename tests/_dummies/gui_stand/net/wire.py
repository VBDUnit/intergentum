# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""«Провод» подставного `net`: сетевой стек ОС в памяти процесса. Для актов стенда это внешний мир (порты, соединения,
браузеры), для теста — руки браузера: `connect` шлёт запрос на порт, `Exchange` читает ответ.

Поведение — по канону `net` §10 (v26.77–78) и ответам сессии `net` 23.10: сессия — один запрос; тело запроса —
порциями тем же `accept.next`, следующую порцию «сеть» отдаёт, только когда предыдущая забрана; ответ до конца тела
закрывает соединение, остаток не приходит; клиент ушёл — `ConnectionError`; закрытие слушателя будит ждущий `next`
элементом `{'done': True}`.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import errno

from sync.async_floor import AsyncManualResetEvent, AsyncQueue

#: Слушатели по порту — «занятые порты» машины.
LISTENERS = {}
#: Порты, занятые «чужими программами» (тест занимает порт заранее).
BUSY = set()
#: Ответ `net.local.addresses` — тест ставит свой.
ADDRESSES = []
#: Конец очереди слушателя.
DONE = {'done': True}


def reset():
    for listener in tuple(LISTENERS.values()):
        listener.close()
    LISTENERS.clear()
    BUSY.clear()
    ADDRESSES.clear()


def _always():
    return True


class Exchange:
    """Один HTTP-запрос со стороны браузера и ответ на него."""

    def __init__(self, listener, method, path, headers, parts, client):
        self.listener = listener
        self.method = method
        self.path = path
        self.headers = {str(name).lower(): str(value) for name, value in (headers or {}).items()}
        self.parts = list(parts)
        self.client = client
        self.status = None
        self.response_headers = None
        self.body = bytearray()
        self.portions = 0
        self.finished = AsyncManualResetEvent(name='exchange-finished')
        self.started = AsyncManualResetEvent(name='exchange-started')
        self.gone = False             # браузер закрыл соединение
        self.closed_by_server = False
        #: Сколько байт «ждёт отправки» — тест ставит, чтобы изобразить медленного клиента.
        self.pending = 0
        #: Медленный клиент: следующий `send` упрётся в срок записи (`TimeoutError`, сессия закрыта).
        self.stall = False

    # --- сторона браузера ---

    def disconnect(self):
        """Браузер ушёл: следующий `send` — `ConnectionError`."""
        self.gone = True
        self.started.set()
        self.finished.set()

    async def response(self):
        """Дождаться конца ответа → (статус, заголовки, тело)."""
        await self.finished.wait(_always)
        return self.status, dict(self.response_headers or {}), bytes(self.body)

    async def first_portion(self):
        """Дождаться начала ответа (потоковые ответы не кончаются)."""
        await self.started.wait(_always)
        return self.status, dict(self.response_headers or {}), bytes(self.body)

    # --- сторона сервера (зовут тела актов) ---

    def write(self, status, headers, body, more):
        if self.gone:
            raise ConnectionResetError(errno.ECONNRESET, 'клиент закрыл соединение')
        if self.finished.is_set():
            raise ConnectionError('сессия закрыта')
        if self.status is None:
            if status is None:
                raise ValueError('первый send сессии несёт статус')
            self.status = int(status)
            self.response_headers = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
        self.body += bytes(body or b'')
        self.portions += 1
        self.started.set()
        if not more:
            self.finished.set()
        return self.pending

    def close(self):
        self.closed_by_server = True
        self.started.set()
        self.finished.set()


class Listener:
    def __init__(self, port, bind, options):
        self.port = port
        self.bind = bind
        self.options = options
        self.open = True
        self.incoming = AsyncQueue(name=f'listener-{port}')
        self.exchanges = []

    def close(self):
        if self.open:
            self.open = False
            self.incoming.enqueue(DONE)
            for exchange in self.exchanges:
                if not exchange.finished.is_set():
                    exchange.close()
            LISTENERS.pop(self.port, None)


def listen(port, bind, options):
    if port in LISTENERS or port in BUSY:
        raise OSError(errno.EADDRINUSE, f'порт {port} занят')
    listener = Listener(port, bind, options)
    LISTENERS[port] = listener
    return listener


def connect(port, method, path, headers=None, body=b'', *, parts=None, client=('127.0.0.1', 50000)):
    """Браузер шлёт запрос на порт → `Exchange`. `parts` — тело порциями (иначе одной порцией `body`)."""
    listener = LISTENERS.get(port)
    if listener is None or not listener.open:
        raise ConnectionRefusedError(errno.ECONNREFUSED, f'на порту {port} никто не слушает')
    exchange = Exchange(listener, method, path, headers, parts if parts is not None else [body], client)
    listener.exchanges.append(exchange)
    listener.incoming.enqueue(exchange)
    return exchange
