# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.codec.baseN_stream — потоковые кодеки base16/32/32hex/64/85/Ascii85.

Зачем поток, если однострочники уже есть. Не ради скорости (питоновский цикл
быстрее не станет) и даже не ради памяти в первую очередь, а ради **раннего
выхода**: кто хочет прочитать шапку в первых килобайтах и бросить — не обязан
разворачивать весь блоб. Это работает в ОБЕ стороны: и когда декодируем чужое,
и когда кодируем своё.

    dec = B64Decoder(creature=cr)
    head = dec.feed(blob[:4096])        # развернули 3 КБ, узнали формат
    if not head.startswith(b"\\x1f\\x8b"):
        return                          # и бросили — остальное не тронуто

Интерфейс — `Filter` из конвейера (`feed`/`finish`), поэтому цепочка
`base64 → gzip` собирается штатным `Pipeline`, без промежуточной материализации.

Байт-в-байт с однострочниками (а через них — со stdlib): полные группы
кодируются/декодируются теми же функциями, что и разовый вызов, а поток лишь
режет вход по границам групп и держит хвост. Совпадение не «по замыслу», а
структурно.

Защита: заряд идёт на каждую порцию — стресс по
длине куска, кортизол по размеру его результата с немедленным release. Поэтому
пик кортизола равен порции, а не всему выходу: честный крупный блоб перестаёт
упираться в потолок, а враждебный по-прежнему выжигает серотонин по ходу.
"""

from .pipeline import Filter
from .baseN import (
    DecodeError, _as_bytes, _rev, _charge, _release,
    _B64_STD, _B64_URL, _B32_STD, _B32_HEX,
    _R_B64_STD, _R_B64_URL, _R_B32_STD, _R_B32_HEX, _PAD,
    _b64_encode_raw, _b64_decode_raw, _b32_encode_raw, _b32_decode_raw,
    b16encode, b16decode, b85encode, b85decode, a85encode, a85decode,
)


# 'z' в Ascii85 — сокращение нулевой группы, 'y' — четырёх пробелов. Чтобы поток
# работал однородными пятёрками, разворачиваем сокращения в их полную запись.
_A85_ZERO_GROUP = a85encode(b"\x00\x00\x00\x00").replace(b"z", b"")
if not _A85_ZERO_GROUP:
    _A85_ZERO_GROUP = b"!!!!!"
_A85_SPACE_GROUP = a85encode(b"    ")


class _BaseStreamFilter(Filter):
    """Общее: буфер хвоста + порционный заряд организма."""

    group_in = 1        # байт во входной группе (для кодирования)
    group_out = 1       # символов в выходной группе

    def __init__(self, creature=None):
        super().__init__(creature)
        self._buf = bytearray()
        self._done = False
        self._consumed = 0      # позиция во входном потоке (для ошибок)

    def _charge_chunk(self, in_len, out_len, op):
        """Платим за каждую порцию. Кортизол под результат порции берётся и
        сразу отпускается — он транзитный, пик равен порции, а не потоку."""
        _charge(self._creature, in_len, out_len, op)
        _release(self._creature, out_len, op)

    # ── живая память буфера ────────────────────────────────────────────
    # Хвостовой буфер — это ЖИВАЯ память между порциями, и она обязана быть под
    # кортизолом. Иначе: показать набивку '=' в первой порции (дальше поток «не
    # жуём») и лить мегабайты — они молча копятся в буфере, кортизол их не видит.
    # Проверено: так наливалось 200 МБ при нулевом пике. Держим кортизол равным
    # фактическому размеру буфера: заняли — зарядили, съели — отпустили.

    def _buf_charge(self, n):
        if n > 0:
            self._creature.charge(n, self.op + "-buf-live")

    def _buf_release(self, n):
        if n > 0:
            self._creature.release(n)


# ── кодирование ──────────────────────────────────────────────────────────────

class _EncoderBase(_BaseStreamFilter):
    """Копит байты, отдаёт полные группы; хвост добивается в finish()."""

    op = "stream-encode"

    def _encode_full(self, data):
        raise NotImplementedError

    def _encode_tail(self, data):
        raise NotImplementedError

    def feed(self, chunk):
        if self._done:
            raise DecodeError("stream already closed by finish()", kind="state")
        chunk = _as_bytes(chunk)
        if not chunk:
            self._charge_chunk(0, 0, self.op)
            return b""
        self._buf_charge(len(chunk))          # буфер — живая память
        self._buf += chunk
        n = len(self._buf)
        aligned = n - (n % self.group_in)
        if aligned <= 0:
            self._charge_chunk(len(chunk), 0, self.op)
            return b""
        piece = bytes(self._buf[:aligned])
        del self._buf[:aligned]
        self._buf_release(aligned)
        out_len = (aligned // self.group_in) * self.group_out
        self._charge_chunk(len(chunk), out_len, self.op)
        return self._encode_full(piece)

    def finish(self):
        if self._done:
            return b""
        self._done = True
        tail = bytes(self._buf)
        self._buf = bytearray()
        self._buf_release(len(tail))
        out_len = self.group_out if tail else 0
        self._charge_chunk(len(tail), out_len, self.op)
        return self._encode_tail(tail) if tail else b""


class B64Encoder(_EncoderBase):
    """base64 потоком. altchars — замена для '+/', urlsafe=True — алфавит '-_'."""

    name = "b64encode"
    op = "b64encode-stream"
    group_in, group_out = 3, 4

    def __init__(self, creature=None, altchars=None, urlsafe=False):
        super().__init__(creature)
        if urlsafe:
            self._alphabet = _B64_URL
        elif altchars is not None:
            altchars = _as_bytes(altchars, "altchars")
            if len(altchars) != 2:
                raise ValueError("altchars: exactly 2 characters expected")
            self._alphabet = _B64_STD[:62] + altchars
        else:
            self._alphabet = _B64_STD

    def _encode_full(self, data):
        return _b64_encode_raw(data, self._alphabet, None, self.op)

    _encode_tail = _encode_full


class B32Encoder(_EncoderBase):
    """base32 потоком. hexvariant=True — алфавит RFC 4648, разд. 7 (это другой код)."""

    name = "b32encode"
    op = "b32encode-stream"
    group_in, group_out = 5, 8

    def __init__(self, creature=None, hexvariant=False):
        super().__init__(creature)
        self._alphabet = _B32_HEX if hexvariant else _B32_STD

    def _encode_full(self, data):
        return _b32_encode_raw(data, self._alphabet, None, self.op)

    _encode_tail = _encode_full


class B16Encoder(_EncoderBase):
    name = "b16encode"
    op = "b16encode-stream"
    group_in, group_out = 1, 2

    def _encode_full(self, data):
        return b16encode(data)

    _encode_tail = _encode_full


class B85Encoder(_EncoderBase):
    """base85 (RFC 1924) потоком. pad=True добивает хвост нулями до четвёрки."""

    name = "b85encode"
    op = "b85encode-stream"
    group_in, group_out = 4, 5

    def __init__(self, creature=None, pad=False):
        super().__init__(creature)
        self._pad = pad

    def _encode_full(self, data):
        return b85encode(data)

    def _encode_tail(self, data):
        return b85encode(data, pad=self._pad)


class A85Encoder(_EncoderBase):
    """Ascii85 потоком: foldspaces, pad, adobe-обрамление и wrapcol.

    wrapcol и adobe требуют состояния между порциями (колонка, префикс/суффикс),
    поэтому они держатся здесь, а не в разовом кодировщике."""

    name = "a85encode"
    op = "a85encode-stream"
    group_in, group_out = 4, 5

    def __init__(self, creature=None, foldspaces=False, wrapcol=0, pad=False,
                 adobe=False):
        super().__init__(creature)
        self._foldspaces = foldspaces
        self._pad = pad
        self._adobe = adobe
        self._wrap = max(int(wrapcol), 2 if (wrapcol and adobe) else 1) \
            if wrapcol else 0
        self._col = 0
        self._started = False

    def _wrap_out(self, body):
        """Наложить обрамление и перенос строк с учётом колонки между порциями."""
        out = bytearray()
        if not self._started:
            self._started = True
            if self._adobe:
                out += b"<~"
                self._col += 2
        if not self._wrap:
            out += body
            return bytes(out)
        for ch in body:
            if self._col >= self._wrap:
                out.append(0x0A)
                self._col = 0
            out.append(ch)
            self._col += 1
        return bytes(out)

    def _raw(self, data, pad=False):
        return a85encode(data, foldspaces=self._foldspaces, wrapcol=0,
                         pad=pad, adobe=False)

    def _encode_full(self, data):
        return self._wrap_out(self._raw(data))

    def _encode_tail(self, data):
        return self._wrap_out(self._raw(data, pad=self._pad))

    def finish(self):
        body = super().finish()
        if not self._started:
            self._started = True
            if self._adobe:
                body = b"<~" + body
                self._col += 2
        if self._adobe:
            tail = bytearray(body)
            if self._wrap and self._col + 2 > self._wrap:
                tail.append(0x0A)
                self._col = 0
            tail += b"~>"
            return bytes(tail)
        return body


# ── декодирование ────────────────────────────────────────────────────────────

class _DecoderBase(_BaseStreamFilter):
    """Копит символы, отдаёт декод полных групп; хвост с набивкой — в finish()."""

    op = "stream-decode"
    symbols_per_group = 4
    bytes_per_group = 3

    def __init__(self, creature=None):
        super().__init__(creature)
        self._tail_seen = False     # встретили набивку/терминатор — дальше не жуём

    def _prepare(self, chunk):
        """Пред-обработка порции (casefold/map01/фильтрация). По умолчанию — как есть."""
        return chunk

    def _decode(self, data):
        raise NotImplementedError

    def feed(self, chunk):
        if self._done:
            raise DecodeError("stream already closed by finish()", kind="state")
        chunk = self._prepare(_as_bytes(chunk))
        self._buf_charge(len(chunk))          # буфер — живая память
        self._buf += chunk
        n = len(self._buf)
        # символы набивки обязаны попасть в хвост целиком
        if self._tail_seen or _PAD in self._buf:
            self._tail_seen = True
            self._charge_chunk(len(chunk), 0, self.op)
            return b""
        aligned = n - (n % self.symbols_per_group)
        if aligned <= 0:
            self._charge_chunk(len(chunk), 0, self.op)
            return b""
        piece = bytes(self._buf[:aligned])
        del self._buf[:aligned]
        self._buf_release(aligned)
        out_len = (aligned // self.symbols_per_group) * self.bytes_per_group
        self._charge_chunk(len(chunk), out_len, self.op)
        try:
            return self._decode(piece)
        except DecodeError as e:
            raise self._reposition(e, self._consumed) from None
        finally:
            self._consumed += aligned

    def finish(self):
        if self._done:
            return b""
        self._done = True
        tail = bytes(self._buf)
        self._buf = bytearray()
        self._buf_release(len(tail))
        out_len = self.bytes_per_group
        self._charge_chunk(len(tail), out_len, self.op)
        if not tail:
            return b""
        try:
            return self._decode(tail)
        except DecodeError as e:
            raise self._reposition(e, self._consumed) from None

    @staticmethod
    def _reposition(err, offset):
        """Переложить позицию ошибки из координат порции в координаты потока."""
        pos = None if err.position is None else err.position + offset
        return DecodeError(str(err).split(" (position")[0], position=pos,
                           kind=err.kind)


class B64Decoder(_DecoderBase):
    """base64 потоком. validate=True — символ вне алфавита даёт ошибку с позицией
    в координатах ПОТОКА, а не порции."""

    name = "b64decode"
    op = "b64decode-stream"
    symbols_per_group, bytes_per_group = 4, 3

    def __init__(self, creature=None, altchars=None, validate=False,
                 urlsafe=False):
        super().__init__(creature)
        self._validate = validate
        if urlsafe:
            self._table = _R_B64_URL
        elif altchars is not None:
            altchars = _as_bytes(altchars, "altchars")
            if len(altchars) != 2:
                raise ValueError("altchars: exactly 2 characters expected")
            self._table = _rev(_B64_STD[:62] + altchars)
        else:
            self._table = _R_B64_STD

    def _prepare(self, chunk):
        if self._validate:
            return chunk
        # при validate=False чужие символы отбрасываются — фильтруем сразу,
        # иначе они сбили бы выравнивание по группам. Заряд уже взят по длине
        # ВХОДА (включая мусор), а не по остатку.
        table = self._table
        return bytes(c for c in chunk if c == _PAD or table[c] >= 0)

    def _decode(self, data):
        return _b64_decode_raw(data, self._table, self._validate, None, self.op)


class B32Decoder(_DecoderBase):
    name = "b32decode"
    op = "b32decode-stream"
    symbols_per_group, bytes_per_group = 8, 5

    def __init__(self, creature=None, casefold=False, map01=None,
                 hexvariant=False):
        super().__init__(creature)
        self._casefold = casefold
        self._map01 = map01
        self._table = _R_B32_HEX if hexvariant else _R_B32_STD

    def _prepare(self, chunk):
        if self._map01 is not None:
            m = _as_bytes(self._map01, "map01")
            if len(m) != 1:
                raise ValueError("map01: exactly 1 character expected")
            chunk = chunk.replace(b"0", b"O").replace(b"1", m)
        if self._casefold:
            chunk = chunk.upper()
        return chunk

    def _decode(self, data):
        return _b32_decode_raw(data, self._table, False, None, None, self.op,
                               True)


class B16Decoder(_DecoderBase):
    name = "b16decode"
    op = "b16decode-stream"
    symbols_per_group, bytes_per_group = 2, 1

    def __init__(self, creature=None, casefold=False):
        super().__init__(creature)
        self._casefold = casefold

    def _prepare(self, chunk):
        return chunk.upper() if self._casefold else chunk

    def _decode(self, data):
        return b16decode(data)


class B85Decoder(_DecoderBase):
    name = "b85decode"
    op = "b85decode-stream"
    symbols_per_group, bytes_per_group = 5, 4

    def _decode(self, data):
        return b85decode(data)


class A85Decoder(_DecoderBase):
    """Ascii85 потоком: foldspaces, adobe-обрамление, ignorechars.

    Сокращения 'z'/'y' разворачиваются в полные пятёрки, чтобы поток резался
    однородными группами."""

    name = "a85decode"
    op = "a85decode-stream"
    symbols_per_group, bytes_per_group = 5, 4

    def __init__(self, creature=None, foldspaces=False, adobe=False,
                 ignorechars=b" \t\n\r\v"):
        super().__init__(creature)
        self._foldspaces = foldspaces
        self._adobe = adobe
        self._ignore = set(_as_bytes(ignorechars, "ignorechars"))
        self._prefix_done = not adobe
        self._pending = bytearray()
        self._terminated = False

    def _prepare(self, chunk):
        out = bytearray()
        for ch in chunk:
            if ch in self._ignore:
                continue
            if self._terminated:
                continue
            if not self._prefix_done:
                self._pending.append(ch)
                if len(self._pending) == 2:
                    if bytes(self._pending) != b"<~":
                        raise DecodeError(
                            "Ascii85: Adobe framing must start with '<~'",
                            position=0, kind="framing")
                    self._prefix_done = True
                    self._pending = bytearray()
                continue
            if self._adobe and ch == ord("~"):
                self._terminated = True
                continue
            if ch == ord("z"):
                out += _A85_ZERO_GROUP
                continue
            if ch == ord("y") and self._foldspaces:
                out += _A85_SPACE_GROUP
                continue
            out.append(ch)
        return bytes(out)

    def _decode(self, data):
        return a85decode(data, foldspaces=False, adobe=False, ignorechars=b"")

    def finish(self):
        if self._adobe and not self._done and not self._terminated:
            raise DecodeError("Ascii85: Adobe framing not closed with '~>'",
                              kind="framing")
        return super().finish()


# ── фабрика ──────────────────────────────────────────────────────────────────

_ENCODERS = {
    "base64": B64Encoder, "b64": B64Encoder,
    "urlsafe_base64": lambda creature=None, **kw: B64Encoder(
        creature, urlsafe=True, **kw),
    "base32": B32Encoder, "b32": B32Encoder,
    "base32hex": lambda creature=None, **kw: B32Encoder(
        creature, hexvariant=True, **kw),
    "base16": B16Encoder, "b16": B16Encoder, "hex": B16Encoder,
    "base85": B85Encoder, "b85": B85Encoder,
    "ascii85": A85Encoder, "a85": A85Encoder,
}

_DECODERS = {
    "base64": B64Decoder, "b64": B64Decoder,
    "urlsafe_base64": lambda creature=None, **kw: B64Decoder(
        creature, urlsafe=True, **kw),
    "base32": B32Decoder, "b32": B32Decoder,
    "base32hex": lambda creature=None, **kw: B32Decoder(
        creature, hexvariant=True, **kw),
    "base16": B16Decoder, "b16": B16Decoder, "hex": B16Decoder,
    "base85": B85Decoder, "b85": B85Decoder,
    "ascii85": A85Decoder, "a85": A85Decoder,
}


def make_base_filter(name, mode="decode", creature=None, **options):
    """Собрать потоковый фильтр по имени кодировки.

    name: base64/urlsafe_base64/base32/base32hex/base16/base85/ascii85
    mode: 'decode' (умолчание) или 'encode'.
    """
    table = _DECODERS if mode == "decode" else _ENCODERS
    key = str(name).lower().replace("-", "_")
    if key not in table:
        raise ValueError("unknown encoding: {0!r}".format(name))
    return table[key](creature, **options)
