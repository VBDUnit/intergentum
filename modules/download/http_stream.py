# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""HTTP поверх актов модуля `net` (арх §10; ТЗ §2.4): открыть ответ потоком с переадресациями, читать порциями,
закрыть; узнать сведения об объекте (`HEAD`, сервер не умеет — `GET` с `Range: bytes=0-0`); разобрать заголовки
(длина, тип и кодировка, даты, `Content-Range`, `ETag`, `Content-Disposition`, хеши).

Клиент `net` переадресации не проходит и тело не распаковывает (арх net §10): переадресации — здесь, до
`[http].max_redirects`, только на `http(s)`. Модуль скачивания говорит, как браузер (решения владельца 09.11,
`browser.py`): просит сжатие `gzip, deflate, br` и **распаковывает сам, потоком** (`zlib` stdlib; `br` — копия
распаковщика brotli либы `chromewire` в `lib/`, решение владельца 10.11 В6): распакованное отдаётся порциями не больше
`DECODED_PIECE` — бомба не раздувает память, а потолки вызывающих (`max_bytes` у ответа) считают распакованные байты.
Не распаковывается (тело — как прислано, способ сжатия — сведение `Stream.encodings`, решение владельца 06.11:
распаковывает читающий эффектором):
- то, чего модуль не просил (`zstd`, несколько слоёв);
- сжатый файл, отданный со сжатием передачи того же рода (`.gz`, `.tgz`, тип `application/gzip`): правило браузеров —
  иначе `.tar.gz` сохранился бы `.tar`.
Запросы диапазона (докачка) и сведения (`HEAD`) просят тело как есть (`identity`, как Chrome): смещение и размер — в
байтах самого файла. Соединение — `[browser].connection` (аргумент `wire` актов `net`: `chrome` — «как Chrome»).
Модуль файлов знать не нужно: это сеть. Имя файла сервера и сведения — чужие данные, они
чистятся (`urls.clean_name`)."""
import dataclasses
import email.message
import email.utils
import zlib

from kernel.acts.errors import TalonError
from modules.download import browser, state, texts, urls
from modules.download.common import Refusal, act
from modules.download.lib.chromewire import BrotliDecompressor, BrotliError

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
#: Сжатие передачи, которое модуль просит и распаковывает сам (`zlib`); `x-gzip` — старое имя `gzip` (RFC 9110 §8.4.1.3).
GZIP_NAMES = ('gzip', 'x-gzip')
DEFLATE = 'deflate'
#: brotli (RFC 7932): Chrome просит его; распаковка — копией распаковщика `lib/chromewire`.
BROTLI = 'br'
#: Тело, которое само — сжатый файл: сжатие передачи того же рода не снимается (правило браузеров).
COMPRESSED_FILE_TYPES = ('application/gzip', 'application/x-gzip', 'application/x-gunzip', 'application/gzip-compressed',
                         'application/x-tgz', 'application/x-compressed-tar')
COMPRESSED_FILE_SUFFIXES = ('.gz', '.tgz')
#: Распакованная порция, не больше (байт): потолок памяти на одну порцию при любой степени сжатия.
DECODED_PIECE = 1 << 20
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


def _now():
    """Секунды эпохи по грубым часам ядра (точность ± период — срокам кук хватает)."""
    local = state.CTX.kernel_get_coarse_time_atomic().local
    return local.timestamp() if local is not None else 0.0


def _headers(url, first_url, hop, browsing, extra, as_is=False):
    """Заголовки запроса: профиль браузера (`browser.py`) с куками для этого адреса; служебные (`Range`) — в конце.
    Запрос диапазона и сведения (`as_is`) просят тело как есть (`identity`, как Chrome): смещение докачки и размер — в
    байтах файла."""
    extra = dict(extra or {})
    ranged = as_is or any(name.lower() == 'range' for name in extra)
    out = browser.headers(url, first_url, hop, browsing or browser.Browsing(),
                          state.COOKIES.header(url, _now()), ranged)
    out.update(extra)
    return out


def _remember(url, head):
    """Куки ответа — в хранилище модуля (и у переадресации: защиты ставят куку первым ответом)."""
    cookie = head.get('set-cookie')
    if cookie:
        state.COOKIES.store(url, cookie, _now(), state.SETTINGS.cookies)


def _timeouts():
    timeouts = state.SETTINGS.timeouts
    return float(timeouts.packet_timeout_s), float(timeouts.connect_s)


class BrokenEncodingError(OSError):
    """Сжатое тело не распаковывается (битые данные, оборвано посреди сжатого): ответ мира — сервер прислал негодное,
    класс `OSError` (навык acts §8: вызывающий судит его как сеть, не как поломку модуля)."""


class Decoder:
    """Потоковая распаковка одного слоя `gzip` / `deflate` порциями не больше заданной. `deflate` по HTTP — поток
    zlib (RFC 9110 §8.4.1.2), но часть серверов шлёт «голый» deflate — тогда вторая попытка без заголовка (как у
    браузеров). Несколько членов gzip подряд — один поток (RFC 1952 §2.2)."""

    def __init__(self, encoding):
        self.gzip = encoding in GZIP_NAMES
        self.raw_tried = self.gzip
        self.started = False
        self.finished = False
        self.pending = b''
        self.engine = self._engine(False)

    def _engine(self, raw):
        return zlib.decompressobj(16 + zlib.MAX_WBITS if self.gzip else (-zlib.MAX_WBITS if raw else zlib.MAX_WBITS))

    def pull(self, limit):
        """Распаковать из накопленного не больше `limit` байт; остаток входа — в `pending`."""
        out = bytearray()
        while self.pending and len(out) < limit:
            before = len(self.pending)
            try:
                piece = self.engine.decompress(self.pending, limit - len(out))
            except zlib.error as error:
                if not self.started and not self.raw_tried:
                    self.raw_tried = True
                    self.engine = self._engine(True)
                    continue
                raise BrokenEncodingError(f'сжатое тело не распаковывается: {error}') from error
            self.started = True
            out += piece
            if self.engine.eof:
                rest = self.engine.unused_data
                if self.gzip and rest.strip(b'\0'):
                    self.engine = self._engine(False)        # следующий член gzip
                    self.pending = rest
                    continue
                self.pending = b''
                self.finished = True
                break
            self.pending = self.engine.unconsumed_tail
            if not piece and len(self.pending) == before:
                raise BrokenEncodingError('распаковка не продвигается')
        return bytes(out)

    holds = False      # весь непереваренный вход — в `pending`: внутри zlib вывода сверх запрошенного не копится

    def close(self):
        """Сеть кончилась: сжатый поток обязан быть закончен (пустое тело — законно)."""
        if self.started and not self.finished:
            raise BrokenEncodingError('сжатое тело оборвано посреди данных')


class BrotliDecoder:
    """Потоковая распаковка слоя `br` порциями не больше заданной — тот же порядок, что у `Decoder`. Ресурсную защиту
    распаковщика ведёт своё существо на каждый ответ (одно скачивание — одно существо, решение владельца 10.11 В3):
    бомба — `VegetativePanic` распаковщика, это `OSError` (ответ мира)."""

    def __init__(self):
        self.engine = BrotliDecompressor()
        self.started = False
        self.finished = False
        self.pending = b''

    def pull(self, limit):
        """Распаковать из накопленного не больше `limit` байт; вход отдаётся распаковщику целиком (он держит его в
        себе), отданное и неотданное он отпускает по мере вывода."""
        data, self.pending = self.pending, b''
        try:
            out = self.engine.decompress(data, limit)
        except BrotliError as error:
            raise BrokenEncodingError(f'сжатое тело не распаковывается: {error}') from error
        if data or out:
            self.started = True
        if self.engine.eof:
            if self.engine.unused_data.strip(b'\0'):
                raise BrokenEncodingError('после конца потока brotli пришли лишние данные')
            self.finished = True
        return out

    @property
    def holds(self):
        """Распаковщик держит в себе вход или вывод: следующий `pull` даст байты и без новых из сети."""
        return not self.finished and not self.engine.needs_input

    def close(self):
        """Сеть кончилась: поток brotli обязан быть закончен (пустое тело — законно)."""
        if self.started and not self.finished:
            raise BrokenEncodingError('сжатое тело оборвано посреди данных')


def _decoder(url, head):
    """Распаковщик для ответа или `None` — отдавать как прислано (не сжато; не просили; сжатый файл)."""
    layers = head.encodings
    if layers == (BROTLI,):
        return BrotliDecoder()
    if len(layers) != 1 or layers[0] not in GZIP_NAMES + (DEFLATE,):
        return None
    _, _, path, _ = urls.split(url)
    if layers[0] in GZIP_NAMES and (head.media_type in COMPRESSED_FILE_TYPES
                                    or path.lower().endswith(COMPRESSED_FILE_SUFFIXES)):
        return None
    return Decoder(layers[0])


@dataclasses.dataclass
class Stream:
    """Открытый ответ: талон потока `net`, код, заголовки, адрес после переадресаций; распаковщик, если тело сжато
    тем, что модуль снимает сам."""
    talon: object
    status: int
    head: Head
    url: str
    closed: bool = False
    decoder: Decoder | BrotliDecoder | None = None
    raw_done: bool = False

    @property
    def decoded(self):
        """Тело распаковывается: `Content-Length` — длина сжатого, размер распакованного неизвестен до конца."""
        return self.decoder is not None

    @property
    def encodings(self):
        """Сжатие, оставшееся на отдаваемых байтах (пусто — байты как есть у файла)."""
        return () if self.decoder is not None else self.head.encodings

    @property
    def length(self):
        """Длина отдаваемого тела, если известна заранее."""
        return None if self.decoder is not None else self.head.length

    async def _raw_next(self):
        value = (await act(STREAM_NEXT).run_async(self.talon)).value
        return bytes(value['data'] or b''), bool(value['done'])

    async def next(self):
        """Следующая порция → `(байты, конец)`; обрыв и срок — `OSError` акта (ответ мира); битое сжатие —
        `BrokenEncodingError` (тоже `OSError`)."""
        decoder = self.decoder
        if decoder is None:
            return await self._raw_next()
        while True:
            if not decoder.pending and not decoder.holds and not self.raw_done:
                data, self.raw_done = await self._raw_next()
                decoder.pending = data
            out = decoder.pull(DECODED_PIECE)
            if out:
                return out, self.raw_done and decoder.finished and not decoder.pending
            if self.raw_done and not decoder.pending:
                decoder.close()             # сеть кончилась и вывода нет: поток обязан быть закончен
                return b'', True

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


async def open_stream(url, extra_headers=None, browsing=None):
    """`GET` потоком с переадресациями → `Stream` (код ответа — данные: решает вызывающий). Заголовки — профиль
    браузера по каждому шагу цепочки, куки — туда и обратно. Сеть — ответ мира `OSError` из акта, пролетает
    вызывающему."""
    timeout, connect = _timeouts()
    limit = state.SETTINGS.http.max_redirects
    first = url
    for hop in range(limit + 1):
        _check_hop(url, hop)
        headers = _headers(url, first, hop, browsing, extra_headers)
        value = (await act(STREAM_BEGIN).run_async('GET', url, headers, b'', timeout, connect, None,
                                                   state.SETTINGS.browser.connection)).value
        stream = Stream(value['talon'], int(value['status']), Head(dict(value['headers'])), url)
        _remember(url, stream.head)
        if stream.status not in REDIRECTS:
            stream.decoder = _decoder(url, stream.head)
            return stream
        await stream.finish()
        url = _next_hop(url, stream.status, stream.head)
    raise Refusal(texts.text('too_many_redirects', limit=limit))


async def _head(url, browsing=None):
    """`HEAD` с переадресациями → `(код, заголовки, адрес)`."""
    timeout, connect = _timeouts()
    limit = state.SETTINGS.http.max_redirects
    first = url
    for hop in range(limit + 1):
        _check_hop(url, hop)
        headers = _headers(url, first, hop, browsing, None, as_is=True)
        value = (await act(REQUEST).run_async('HEAD', url, headers, b'', timeout, connect, None,
                                               state.SETTINGS.browser.connection)).value
        status, head = int(value['status']), Head(dict(value['headers']))
        _remember(url, head)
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
    #: Заголовки ответа (имена в нижнем регистре) — для признаков защиты от роботов (`protection.py`).
    headers: dict = dataclasses.field(default_factory=dict)


def _info(url, status, head, ranged):
    size = head.length
    if ranged:
        found = head.content_range
        size = found.total if found is not None else None
    ranges = True if (ranged or head.accepts_ranges) else (False if (head.get('accept-ranges') or '').strip().lower()
                                                           == 'none' else None)
    return Info(url, status, size, head.media_type, head.get('content-type'), head.modified, head.etag, head.hashes(),
                ranges, head.filename, dict(head.raw))


async def probe(url, browsing=None):
    """Сведения об объекте: `HEAD`; сервер его не умеет — `GET` с `Range: bytes=0-0` (тело не читается). Код ответа —
    в сведениях, не исключение."""
    status, head, final = await _head(url, browsing)
    if status not in HEAD_UNSUPPORTED:
        return _info(final, status, head, False)
    stream = await open_stream(url, {'Range': 'bytes=0-0'}, browsing)
    try:
        return _info(stream.url, stream.status, stream.head, stream.status == 206)
    finally:
        await stream.finish()
