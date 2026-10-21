# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Клиент HTTP/1.1 для тел актов (ТЗ 2.2 §2.6): открыть запрос, прочитать ответ строками (поток SSE), кусками или
целиком, закрыть. Все функции блокирующие — тело акта зовёт их в пуле потоков слоя (`run_blocking`), а ожидание
держит дедлайн; вечного чтения нет: у сокета срок соединения на подключение и срок чтения на каждую операцию после.

Сроки: подключение — `connect_timeout`; дальше, начиная с отправки запроса, — `read_timeout` на каждое чтение (движку
нужно время на разбор промпта до первых заголовков ответа). Закрытие из другого потока (`abort`, «достаточно»
провайдеру) — `shutdown` сокета: читающий поток просыпается сразу, а не по сроку чтения.

Ответ мира — `OSError`: отказ соединения, сброс, срок; поломки протокола `http.client` (недочитанный кусок,
сервер закрыл соединение без ответа) приводятся к `ConnectionResetError` — для политики ретрая это обрыв сети.

Прокси (вердикт 6 (б) к отчёту второй половины 2.2): адрес — прокси провайдера, иначе окружение процесса
(`HTTPS_PROXY` / `HTTP_PROXY`, исключения `NO_PROXY`). HTTP идёт к прокси с полным адресом в строке запроса, HTTPS —
туннелем `CONNECT` (TLS — до самого поставщика). Авторизации на прокси нет: ей нужен base64 (чужой протокол вне таблицы
линтера). Пул соединений и keep-alive — забота поставщика `net`."""
import http.client
import socket
import ssl
import urllib.parse
import urllib.request

SCHEMES = ('http', 'https')


class ResponseTooLargeError(OSError):
    """Ответ мира больше потолка в память (тело целиком или строка потока): отказ, не усечение (`general-coding`
    §4.2). Для вызывающего — сбой ответа мира, как обрыв."""


class Opened:
    """Открытый ответ: статус, заголовки, чтение строками / кусками / целиком, закрытие из любого потока."""

    __slots__ = ('_connection', '_response', 'status', 'headers')

    def __init__(self, connection, response):
        self._connection = connection
        self._response = response
        self.status = response.status
        self.headers = {name.casefold(): value for name, value in response.getheaders()}

    def read_line(self, limit):
        """Строка потока без перевода строки; `None` — поток кончился; длиннее `limit` байт — отказ."""
        try:
            line = self._response.readline(limit + 1)
        except http.client.HTTPException as error:
            raise ConnectionResetError(f'поток ответа оборван: {type(error).__name__}') from None
        if not line:
            return None
        if len(line) > limit:
            raise ResponseTooLargeError(f'строка потока ответа больше потолка {limit} байт')
        return line.decode('utf-8', errors='replace')

    def read_piece(self, size):
        """Следующий кусок тела; пустые байты — тело кончилось."""
        try:
            return self._response.read1(size)
        except http.client.HTTPException as error:
            raise ConnectionResetError(f'тело ответа оборвано: {type(error).__name__}') from None

    def read_head(self, size):
        """Не больше `size` байт тела — начало ответа с кодом ошибки (не данные: усечение здесь законно)."""
        try:
            return self._response.read(size)
        except http.client.HTTPException:
            return b''

    def read_all(self, limit):
        """Тело целиком; больше потолка `limit` байт — отказ (усечения нет)."""
        try:
            body = self._response.read(limit + 1)
        except http.client.HTTPException as error:
            raise ConnectionResetError(f'тело ответа оборвано: {type(error).__name__}') from None
        if len(body) > limit:
            raise ResponseTooLargeError(f'тело ответа больше потолка {limit} байт')
        return body

    def close(self):
        """Закрыть из любого потока: `shutdown` будит того, кто читает; повтор — без эффекта."""
        sock = self._connection.sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass                                     # уже закрыт или разорван — будить некого
        self._connection.close()


def close_quietly(opened):
    """`release` для `run_blocking_acquire`: ожидание открытия прервали — открытый ответ не ждёт сборщика."""
    opened.close()


def proxy_for(url, explicit):
    """Адрес прокси для запроса: прокси провайдера, иначе окружение по схеме адреса; хост в `NO_PROXY` — без прокси."""
    if explicit:
        return explicit
    parts = urllib.parse.urlsplit(url)
    found = urllib.request.getproxies_environment().get(parts.scheme)
    if not found or urllib.request.proxy_bypass_environment(parts.hostname or ''):
        return None
    return found


def _connection(parts, proxy, connect_timeout):
    """Соединение к поставщику или к прокси; у HTTPS через прокси — туннель до поставщика."""
    context = ssl.create_default_context() if parts.scheme == 'https' else None
    if proxy is None:
        if context is not None:
            return http.client.HTTPSConnection(parts.hostname, parts.port, timeout=connect_timeout, context=context)
        return http.client.HTTPConnection(parts.hostname, parts.port, timeout=connect_timeout)
    gateway = urllib.parse.urlsplit(proxy if '://' in proxy else f'http://{proxy}')
    if not gateway.hostname:
        raise ValueError(f'адрес прокси — http://хост:порт, получено {proxy!r}')
    if context is None:
        return http.client.HTTPConnection(gateway.hostname, gateway.port, timeout=connect_timeout)
    connection = http.client.HTTPSConnection(gateway.hostname, gateway.port, timeout=connect_timeout, context=context)
    connection.set_tunnel(parts.hostname, parts.port or 443)
    return connection


def open_response(method, url, headers, body, connect_timeout, read_timeout, proxy=None):
    """Отправить запрос и получить заголовки ответа → `Opened` (любой статус — решает вызывающий). `proxy` — адрес
    прокси провайдера (`None` — окружение процесса)."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in SCHEMES or not parts.hostname:
        raise ValueError(f'адрес запроса — http(s)://хост/…, получено {url!r}')
    gateway = proxy_for(url, proxy)
    target = (parts.path or '/') + (f'?{parts.query}' if parts.query else '')
    if gateway is not None and parts.scheme == 'http':
        target = urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path or '/', parts.query, ''))
    connection = _connection(parts, gateway, connect_timeout)
    headers = dict(headers or {})
    if gateway is not None and parts.scheme == 'http':
        headers.setdefault('Host', parts.netloc)
    try:
        connection.connect()
        connection.sock.settimeout(read_timeout)
        connection.request(method, target, body=body or None, headers=headers)
        response = connection.getresponse()
    except http.client.HTTPException as error:
        connection.close()
        raise ConnectionResetError(f'{method} {parts.hostname}: ответ не получен ({type(error).__name__})') from None
    except BaseException:
        connection.close()
        raise
    return Opened(connection, response)


def error_body(opened, size):
    """Начало тела ответа с кодом ошибки — не больше `size` байт, текстом (тело провайдера токенов не несёт; печатается
    только начало)."""
    try:
        return opened.read_head(size).decode('utf-8', errors='replace')
    except OSError:
        return ''                                    # сервер оборвал и тело ошибки — код уже сказал главное
