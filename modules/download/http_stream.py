# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""HTTP поверх актов модуля `net` (арх §10; ТЗ §2.4): открыть ответ потоком с переадресациями, читать порциями,
закрыть; узнать сведения об объекте (`HEAD`, сервер не умеет — `GET` с `Range: bytes=0-0`); разобрать заголовки
(длина, тип и кодировка, даты, `Content-Range`, `ETag`, `Content-Disposition`, хеши).

Клиент `net` переадресации не проходит и тело не распаковывает (арх net §10): переадресации — здесь, до
`[http].max_redirects`, только на `http(s)`; распаковку не просим (`Accept-Encoding: identity`); прислал сжатым — тело отдаётся как есть, способ сжатия
— сведение `Head.encodings` (решение владельца 06.11: распаковывает читающий эффектором). Модуль файлов знать не
нужно: это сеть. Имя файла сервера и сведения — чужие данные, они чистятся (`urls.clean_name`)."""
import dataclasses
import email.message
import email.utils

from kernel.acts.errors import TalonError
from modules.download import state, texts, urls
from modules.download.common import Refusal, act

REQUEST = 'net.http_client.request'
STREAM_BEGIN = 'net.http_client.stream.begin'
STREAM_NEXT = 'net.http_client.stream.next'
STREAM_FINISH = 'net.http_client.stream.finish'
#: Коды переадресации (RFC 9110 §15.4): у 303 следующий запрос — `GET`, у прочих — тот же метод.
REDIRECTS = (301, 302, 303, 307, 308)
#: Сервер не умеет `HEAD` (RFC 9110 §15.5.6, §15.6.2) — сведения берутся `GET` с диапазоном в один байт.
HEAD_UNSUPPORTED = (405, 501)
#: «Без сжатия» в `Content-Encoding` (RFC 9110 §8.4.1).
IDENTITY = 'identity'
#: Алгоритмы хешей заголовков (`Digest` RFC 3230, `Repr-Digest` RFC 9530, `Content-MD5` RFC 1864) → имя `hashlib`.
HASH_NAMES = {'md5': 'md5', 'sha': 'sha1', 'sha-1': 'sha1', 'sha-256': 'sha256', 'sha-512': 'sha512',
              'sha256': 'sha256', 'sha512': 'sha512'}


@dataclasses.dataclass(frozen=True)
class ContentRange:
    """`Content-Range: bytes начало-конец/всего` (`всего` — `None` при `*`); `bytes */всего` — `start=None`."""
    start: int | None
    end: int | None
    total: int | None


@dataclasses.dataclass(frozen=True)
class Head:
    """Разобранные заголовки ответа (имена — в нижнем регистре, как отдаёт `net`)."""
    raw: dict

    def get(self, name):
        value = self.raw.get(name)
        return value if isinstance(value, str) else None

    @property
    def length(self):
        return _number(self.get('content-length'))

    @property
    def media_type(self):
        """Тип без параметров в нижнем регистре или `None`, если сервер не назвал."""
        value = self.get('content-type')
        if not value:
            return None
        message = email.message.Message()
        message['content-type'] = value
        return message.get_content_type()

    @property
    def charset(self):
        value = self.get('content-type')
        if not value:
            return None
        message = email.message.Message()
        message['content-type'] = value
        return message.get_content_charset()

    @property
    def modified(self):
        """`Last-Modified` — `datetime` с поясом или `None` (не дата — `None`: сервер не сообщил понятного)."""
        value = self.get('last-modified')
        if not value:
            return None
        try:
            return email.utils.parsedate_to_datetime(value)
        except (TypeError, ValueError, IndexError):
            return None

    @property
    def encodings(self):
        """`Content-Encoding` → способы сжатия при передаче по порядку наложения, без `identity` (пусто — не сжато;
        RFC 9110 §8.4). Тело модуль не распаковывает: отдаёт как прислано, способ сжатия — сведением сервера."""
        value = self.get('content-encoding') or ''
        return tuple(item for item in (part.strip().lower() for part in value.split(','))
                     if item and item != IDENTITY)

    @property
    def etag(self):
        return self.get('etag')

    @property
    def accepts_ranges(self):
        return (self.get('accept-ranges') or '').strip().lower() == 'bytes'

    @property
    def content_range(self):
        value = (self.get('content-range') or '').strip()
        unit, _, spec = value.partition(' ')
        if unit.lower() != 'bytes' or not spec:
            return None
        span, _, total = spec.partition('/')
        total_value = None if total.strip() == '*' else _number(total)
        if span.strip() == '*':
            return ContentRange(None, None, total_value)
        first, _, last = span.partition('-')
        start, end = _number(first), _number(last)
        if start is None or end is None:
            return None
        return ContentRange(start, end, total_value)

    @property
    def filename(self):
        """Имя из `Content-Disposition` (RFC 6266, вид `filename*` RFC 5987 тоже), очищенное, или `None`."""
        value = self.get('content-disposition')
        if not value:
            return None
        message = email.message.Message()
        message['content-disposition'] = value
        try:
            name = message.get_filename()
        except (TypeError, ValueError, LookupError):
            return None
        return urls.clean_name(name) if name else None

    def hashes(self):
        """Хеши тела, которые сервер объявил: `{имя hashlib: hex}`."""
        found = {}
        md5 = self.get('content-md5')
        if md5:
            _put(found, 'md5', md5.strip())
        for header in ('digest', 'repr-digest', 'x-goog-hash'):
            for item in (self.get(header) or '').split(','):
                name, eq, value = item.strip().partition('=')
                if eq and name.strip().lower() in HASH_NAMES:
                    _put(found, HASH_NAMES[name.strip().lower()], value.strip().strip(':'))
        return found


def _put(found, algorithm, encoded):
    """Значение хеша в заголовке — base64 (RFC 3230, 9530, 1864) → hex; битое — пропуск (сервер не сообщил годного)."""
    try:
        digest = state.CTX.kernel_decode_base_non_atomic(encoded, 'base64')
    except ValueError:
        return
    if digest:
        found.setdefault(algorithm, digest.hex())


def _number(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    return int(value) if value.isdigit() else None


def request_headers(extra=None):
    """Заголовки запросов модуля: нейтральное имя клиента и запрет сжатия передачи (распаковывать нечем и незачем)."""
    headers = {'User-Agent': state.SETTINGS.http.user_agent, 'Accept-Encoding': 'identity'}
    headers.update(extra or {})
    return headers


def _timeouts():
    timeouts = state.SETTINGS.timeouts
    return float(timeouts.packet_timeout_s), float(timeouts.connect_s)


@dataclasses.dataclass
class Stream:
    """Открытый ответ: талон потока `net`, код, заголовки, адрес после переадресаций."""
    talon: object
    status: int
    head: Head
    url: str
    closed: bool = False

    async def next(self):
        """Следующая порция → `(байты, конец)`; обрыв и срок — `OSError` акта (ответ мира)."""
        value = (await act(STREAM_NEXT).run_async(self.talon)).value
        return bytes(value['data'] or b''), bool(value['done'])

    async def finish(self):
        """Погасить талон (идемпотентно): ответ уже закрыт или соединение умерло — закрывать нечего."""
        if self.closed:
            return
        self.closed = True
        try:
            await act(STREAM_FINISH).run_async(self.talon)
        except (OSError, TalonError):
            pass        # талон погашен сторожем net или соединение уже мертво — ресурса нет, закрывать нечего


def _check_hop(url, hop):
    if not urls.is_web(url):
        raise Refusal(texts.text('redirect_scheme', url=url[:200]) if hop else texts.text('bad_url', url=url[:200]))


def _next_hop(url, status, head):
    location = head.get('location')
    if not location:
        raise Refusal(texts.text('redirect_without_location', status=status))
    return urls.resolve(url, location)


async def open_stream(url, extra_headers=None):
    """`GET` потоком с переадресациями → `Stream` (код ответа — данные: решает вызывающий). Сеть — ответ мира
    `OSError` из акта, пролетает вызывающему."""
    timeout, connect = _timeouts()
    headers = request_headers(extra_headers)
    limit = state.SETTINGS.http.max_redirects
    for hop in range(limit + 1):
        _check_hop(url, hop)
        value = (await act(STREAM_BEGIN).run_async('GET', url, headers, b'', timeout, connect, None)).value
        stream = Stream(value['talon'], int(value['status']), Head(dict(value['headers'])), url)
        if stream.status not in REDIRECTS:
            return stream
        await stream.finish()
        url = _next_hop(url, stream.status, stream.head)
    raise Refusal(texts.text('too_many_redirects', limit=limit))


async def _head(url):
    """`HEAD` с переадресациями → `(код, заголовки, адрес)`."""
    timeout, connect = _timeouts()
    headers = request_headers()
    limit = state.SETTINGS.http.max_redirects
    for hop in range(limit + 1):
        _check_hop(url, hop)
        value = (await act(REQUEST).run_async('HEAD', url, headers, b'', timeout, connect, None)).value
        status, head = int(value['status']), Head(dict(value['headers']))
        if status not in REDIRECTS:
            return status, head, url
        url = _next_hop(url, status, head)
    raise Refusal(texts.text('too_many_redirects', limit=limit))


@dataclasses.dataclass(frozen=True)
class Info:
    """Сведения об объекте по ссылке: адрес после переадресаций, код, размер, тип, дата изменения, `ETag`, хеши,
    умеет ли сервер докачку, имя файла от сервера. Неизвестное — `None`."""
    url: str
    status: int
    size: int | None
    media_type: str | None
    content_type: str | None
    modified: object
    etag: str | None
    hashes: dict
    ranges: bool | None
    filename: str | None


def _info(url, status, head, ranged):
    size = head.length
    if ranged:
        found = head.content_range
        size = found.total if found is not None else None
    ranges = True if (ranged or head.accepts_ranges) else (False if (head.get('accept-ranges') or '').strip().lower()
                                                           == 'none' else None)
    return Info(url, status, size, head.media_type, head.get('content-type'), head.modified, head.etag, head.hashes(),
                ranges, head.filename)


async def probe(url):
    """Сведения об объекте: `HEAD`; сервер его не умеет — `GET` с `Range: bytes=0-0` (тело не читается). Код ответа —
    в сведениях, не исключение."""
    status, head, final = await _head(url)
    if status not in HEAD_UNSUPPORTED:
        return _info(final, status, head, False)
    stream = await open_stream(url, {'Range': 'bytes=0-0'})
    try:
        return _info(stream.url, stream.status, stream.head, stream.status == 206)
    finally:
        await stream.finish()
