# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Соединение «как Chrome» для HTTP-клиента: обмен на либе `microbrowsing` (TLS 1.3/1.2, h2 и HTTP/1.1 с отпечатком
Chrome) в теле акта `net.http_client.*` с аргументом `wire = "chrome"` (ТЗ встройки microbrowsing 10.11 §2.2–2.4).

Библиотека синхронная и в мир сама не ходит: всё внешнее — через двери (`ChromeDoors`), и двери — код тела акта:
сокет и туннель прокси — общие с обычным клиентом (`core.open_socket`), случайность — `os.urandom`, часы — ОС,
доверенные корни — ОС, докачка недостающего сертификата цепочки (AIA) — обычным клиентом `net` (решение владельца
10.11 В4).

Существо и билеты (решение владельца 10.11 В3; поставка microbrowsing 1.3.0): одно скачивание — одна сессия
`microbrowsing` и своё новое существо вегетативной защиты; билеты возобновления TLS 1.3 — общее хранилище модуля на всю
жизнь процесса, поэтому повторный заход на сайт идёт по билету, как у Chrome. Соединение «как Chrome» не кладётся в
пул простаивающих: соединение из пула несло бы существо прошлого скачивания; повторный заход дёшев и так — по
билету.

Потоки: соединение `microbrowsing` — «один поток за раз» (замков в либе нет). Работает с ним только поток, держащий
обмен (`perform`, затем `read_piece` по одному — второй `next` отвергнут, как у обычного обмена). Закрыть из другого
потока (сторож утечек, `finish` при висящем `next`) — только сокеты дверей (`shutdown` будит читающего); саму сессию
либы чужой поток не трогает."""
import os
import re
import ssl
import time

import modules.net.lib.microbrowsing as microbrowsing
from modules.net.acts.client.core import Exchange, open_socket
from modules.net.lib import httpwire
from sync.base import holders_alive_sanity
from sync.locks import Lock

#: Ключи карантина `net`: билеты TLS 1.3 (одно хранилище на модуль) и доверенные корни ОС (читаются один раз).
TICKETS_KEY = 'net.chrome.tickets'
ROOTS_KEY = 'net.chrome.roots'
#: Потолок ответа докачки AIA, байт: сертификат или связка PKCS#7 — килобайты; больше — не сертификат.
AIA_MAX = 512 * 1024
#: Кусок чтения тела ответа, байт (как у обычного клиента — порция `stream.next` ≤ 64 КБ).
PIECE = 0x10000

_PEM = re.compile(rb'-----BEGIN CERTIFICATE-----\s+[A-Za-z0-9+/=\s]+?-----END CERTIFICATE-----')


def os_roots():
    """Доверенные корни ОС (DER): те же, что у обычного клиента (`ssl.create_default_context`). Если хранилище ОС
    отдано только папкой (`capath` — OpenSSL читает её лениво и `get_ca_certs` её не видит) — PEM из файлов папки."""
    ders = ssl.create_default_context().get_ca_certs(binary_form=True)
    if ders:
        return tuple(ders)
    capath = ssl.get_default_verify_paths().capath
    found = []
    if capath and os.path.isdir(capath):
        for name in sorted(os.listdir(capath)):
            path = os.path.join(capath, name)
            if not os.path.isfile(path):
                continue
            with open(path, 'rb') as handle:
                data = handle.read(1 << 20)
            for block in _PEM.findall(data):
                found.append(ssl.PEM_cert_to_DER_cert(block.decode('ascii')))
    return tuple(dict.fromkeys(found))


class _StoreLock:
    """Замок хранилища билетов из слоя примитивов (либа принимает любой объект `with`; голый `threading` в системе
    запрещён). Состояния захвата в объекте нет — годится для многих потоков сразу."""

    __slots__ = ('_lock',)

    def __init__(self):
        self._lock = Lock('net.chrome.tickets', floor_check=False)

    def __enter__(self):
        self._lock.acquire(holders_alive_sanity(self._lock))
        return self

    def __exit__(self, *exc):
        self._lock.release()
        return False


def tickets(quarantine):
    """Хранилище билетов TLS 1.3 модуля (одно на процесс; живёт до выгрузки модуля)."""
    return quarantine.get_or_add(TICKETS_KEY, lambda: microbrowsing.TicketStore(lock=_StoreLock()))


def roots(quarantine):
    """Доверенные корни ОС, прочитанные один раз на процесс (новые корни ОС — после перезапуска модуля)."""
    found, value = quarantine.try_get(ROOTS_KEY)
    if found:
        return value
    loaded = os_roots()
    return quarantine.get_or_add(ROOTS_KEY, lambda: loaded)


class ChromeDoors:
    """Двери `microbrowsing` в теле акта. Всё открытое — в `_open` под замком: `abort()` из любого потока закрывает его
    разом (будит читающего), открыть новое после `abort()` нельзя."""

    def __init__(self, hub, target, numbers, trusted, aia_target):
        self._hub = hub
        self._target = target
        self._numbers = numbers
        self._trusted = trusted
        self._aia_target = aia_target
        self._open = []
        self._aborted = False
        self._lock = Lock('net.chrome.doors', floor_check=False)

    def _held(self):
        return self._lock.held(holders_alive_sanity(self._lock))

    def _keep(self, closable):
        with self._held():
            aborted = self._aborted
            if not aborted:
                self._open.append(closable)
        if aborted:
            closable.close()
            raise ConnectionAbortedError('обмен закрыт, пока шло подключение')
        return closable

    def _forget(self, closable):
        with self._held():
            if closable in self._open:
                self._open.remove(closable)

    def abort(self):
        """Закрыть всё открытое (из любого потока); повтор — без эффекта."""
        with self._held():
            self._aborted = True
            items, self._open = self._open, []
        for item in items:
            item.close()

    # --- двери microbrowsing ---

    def connect(self, host, port, timeout):
        """TCP до поставщика (напрямую или туннелем `CONNECT` через прокси) — тот же путь, что у обычного клиента."""
        return self._keep(open_socket(self._target, self._numbers))

    def send(self, handle, data, timeout):
        handle.sock.settimeout(timeout)
        handle.sock.sendall(data)

    def recv(self, handle, max_bytes, timeout):
        handle.sock.settimeout(timeout)
        return handle.sock.recv(max_bytes)

    def close(self, handle):
        handle.close()
        self._forget(handle)

    def random_bytes(self, n):
        return os.urandom(n)

    def now(self):
        return time.time()

    def trusted_roots(self):
        return self._trusted

    def fetch_intermediate(self, url, timeout):
        """Недостающий сертификат цепочки по ссылке издателя (AIA, обычно `http://`) — обычным клиентом `net`, как
        Chrome докачивает его своей сетью. Ответ не 200 или больше `AIA_MAX` — `ConnectionError` (ответ мира: либа
        скажет «цепочка не построена»)."""
        target = self._aia_target(url)
        numbers = dict(self._numbers, timeout=min(float(timeout), self._numbers['timeout']))
        pairs = [('Host', target.authority), ('Accept', '*/*')]
        if target.proxy is not None and target.proxy[2] and target.scheme == 'http':
            pairs.append(('Proxy-Authorization', target.proxy[2]))
        head = httpwire.build_request_head('GET', target.target, pairs)
        exchange = self._keep(Exchange(self._hub, 'GET', target, numbers))
        try:
            response = exchange.perform(head, b'', self._hub.pool)
            if response.status != 200:
                raise ConnectionError(f'докачка сертификата {url}: сервер ответил {response.status}')
            data = b''
            while not exchange.done:
                piece, _done = exchange.read_piece()
                data += piece
                if len(data) > AIA_MAX:
                    raise ConnectionError(f'докачка сертификата {url}: ответ больше {AIA_MAX} байт')
        except BaseException:
            exchange.close()
            raise
        finally:
            self._forget(exchange)
        exchange.finish(self._hub.pool)
        return data


class ChromeExchange(Exchange):
    """Обмен «запрос → ответ» соединением «как Chrome»: тот же интерфейс, что у обычного (`perform`, `read_piece`,
    `finish`, `close`, `response`, `done`, `numbers`), — тела актов и `stream.*` не различают их иначе как классом.

    `response` — голова ответа в виде `httpwire.Response` (заголовки — словарь в нижнем регистре, повторы склеены по
    правилу `httpwire`); тело — как пришло (сжатое — сжатым: распаковка — дело потребителя).

    Запасной путь (решение владельца 10.11 В7): рукопожатие упёрлось в пробел либы (`UnsupportedError` — ключ или
    подпись сертификата, которых она не умеет, …) — тот же запрос обычным соединением (`Exchange` целиком, с пулом);
    `fallback` — что именно не поддержано (для оповещения оператору). Отказ по существу (сертификат не прошёл, алерт
    сервера, обрыв, вегетативная паника) не повторяется: повтор другим TLS был бы обходом проверки."""

    def __init__(self, hub, method, target, numbers, pairs, doors, store, owner_module=None, owner_execution=None):
        super().__init__(hub, method, target, numbers, owner_module, owner_execution)
        self.pairs = pairs
        self.doors = doors
        self.store = store
        self.session = None
        self.chrome_response = None
        self.fallback = None

    def perform(self, head, body, pool):
        """Подключиться (рукопожатие «как Chrome», по билету — если есть), отправить запрос, получить голову ответа.
        `head` и `pool` обычного обмена здесь не нужны: голову собирает либа, соединение в пул не идёт."""
        numbers = self.numbers
        with self._held():
            if self.closed:
                raise ConnectionAbortedError('обмен закрыт до отправки запроса')
            self.session = microbrowsing.Session(self.doors, tickets=self.store)
        try:
            try:
                connection = self.session.connect(self.target.host, self.target.port,
                                                  timeout=numbers['connect_timeout'])
            except microbrowsing.UnsupportedError as error:
                if self.closed:
                    raise
                self.fallback = error.what
                self.session.close()                 # сокет рукопожатия либа уже закрыла
                return Exchange.perform(self, head, body, pool)
            response = connection.request(self.method, self.target.target, self.pairs, body,
                                          timeout=numbers['timeout'])
        except OSError:
            if self.closed:
                raise ConnectionAbortedError('обмен закрыт, пока шёл запрос') from None
            raise
        raw = tuple(response.headers)
        headers = httpwire.merge_fields(raw)
        self.chrome_response = response
        self.response = httpwire.Response(response.http_version, response.status, httpwire.reason(response.status),
                                          headers, raw)
        if self.method == 'HEAD' or response.status in (204, 304):
            self.done = True
        return self.response

    def _read_piece(self):
        if self.fallback is not None:
            return Exchange._read_piece(self)
        if self.done:
            return b'', True
        data = self.chrome_response.read(PIECE)
        if not data:
            self.done = True
            return b'', True
        return data, False

    def finish(self, pool):
        """Конец обмена: сокеты закрываются, сессия либы — тоже (билеты остаются в хранилище модуля). → `False`:
        в пул соединение «как Chrome» не возвращается (на запасном пути — как у обычного обмена)."""
        if self.fallback is not None:
            return Exchange.finish(self, pool)
        with self._held():
            if self.closed:
                return False
            self.closed = True
            reading = self.reading
        self.doors.abort()
        if not reading and self.session is not None:
            self.session.close()                     # сокеты уже закрыты: вежливое закрытие не ждёт сети
        return False

    def close(self):
        """Закрыть из любого потока: только сокеты (дверей и запасного пути; будит читающего); сессию либы чужой
        поток не трогает."""
        Exchange.close(self)
        self.doors.abort()

    force_close = close

