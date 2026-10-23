# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Кодеки base-N — утилита ядра (арх 040 §6.3): base16, base32, base32hex, base64, base64url, base85 (RFC 1924),
ascii85 (Adobe) — разовые функции и потоковые кодировщик и декодировщик.

Что откуда. Само кодирование и разбор — stdlib (`binascii`, `base64`): base16 и base64 там на C (порядка 3 мс на
мегабайт), остальные — на питоне той же скорости, что и своя реализация, писать их заново незачем. Своё — то, чего в
stdlib нет: точная ошибка разбора (позиция и вид), потоковые кодеки (`feed` / `finish`: развернуть шапку и бросить,
не трогая остального; большие вложения без материализации целиком), потолки входа и результата. Устройство потоковых
кодеков, виды ошибок и разбор групп base85 / ascii85 — по архивной библиотеке владельца.

Проверки — до работы и на скорости C: символы вне алфавита ищутся `bytes.translate` (одна операция на весь вход), а
не циклом по символам; позиция ищется только у найденной ошибки. Пробельные символы ASCII в base16/32/64/85 данными
не бывают и при разборе пропускаются (перенос строк MIME, отступы в конфигах); у ascii85 пропускаемое задаёт
`ignorechars`. Позиция ошибки — индекс во входе (у потока — в потоке целиком), пробелы считаются.

Вход разбора враждебен по определению (данные от модели и из внешнего мира), а разбор РАСШИРЯЕТ данные (ascii85:
один символ `z` — четыре байта). Поэтому размер результата оценивается по длине входа до выделения буфера, и сверх
потолка — отказ, не усечение (`general-coding` §4.2).
"""
import base64
import binascii

SCHEMES = ('base16', 'base32', 'base32hex', 'base64', 'base64url', 'base85', 'ascii85')

#: Потолок входа одного вызова (разового или порции потока), байт. Физика: честный тяжёлый вход — вложение письма в
#: 25 МБ (верх того, что пропускают почтовые серверы); ×10 — уже не данные, а давление на память процесса. 256 МБ —
#: круглая граница над ×10.
MAX_INPUT = 256 * 1024 * 1024
#: Потолок результата одного вызова, байт — та же физика: результат живёт в памяти рядом со входом.
MAX_OUTPUT = 256 * 1024 * 1024

_WHITESPACE = b' \t\n\r\v\f'
_B16 = b'0123456789ABCDEF'
_B32 = b'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'
_B32HEX = b'0123456789ABCDEFGHIJKLMNOPQRSTUV'
_B64 = b'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
_B64URL = _B64[:62] + b'-_'
#: RFC 1924.
_B85 = b'0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz!#$%&()*+-;<=>?@^_`{|}~'
#: Ascii85: символы `!`(33)…`u`(117); сокращения `z` (четыре нулевых байта) и `y` (четыре пробела) — только на
#: границе группы.
_A85 = bytes(range(33, 118))
_A85_EXPANSION = {ord('z'): b'!!!!!', ord('y'): b'+<VdL'}

#: (байт в группе, символов в группе) — выравнивание потока и оценка результата до работы.
_GROUPS = {'base16': (1, 2), 'base32': (5, 8), 'base32hex': (5, 8), 'base64': (3, 4), 'base64url': (3, 4),
           'base85': (4, 5), 'ascii85': (4, 5)}
#: Допустимое число символов набивки `=` в последней группе (RFC 4648 §4, §6).
_VALID_PADS = {'base32': (1, 3, 4, 6), 'base32hex': (1, 3, 4, 6), 'base64': (1, 2), 'base64url': (1, 2)}

#: Параметры по схемам и направлениям (имена — по API архивной библиотеки владельца; `padding` — набивка `=`,
#: `pad` — добивка входа нулями до группы у base85 / ascii85; `lower` — строчные буквы base16).
_ENCODE_OPTIONS = {
    'base16': {'lower': False},
    'base32': {'padding': True},
    'base32hex': {'padding': True},
    'base64': {'padding': True, 'altchars': None, 'wrapcol': 0},
    'base64url': {'padding': True, 'wrapcol': 0},
    'base85': {'pad': False},
    'ascii85': {'foldspaces': False, 'wrapcol': 0, 'pad': False, 'adobe': False},
}
#: `validate=False` (base64) — символы вне алфавита отбрасываются молча, как в stdlib; по умолчанию — ошибка с
#: позицией (молчаливой порчи в системе нет). `padding=False` — набивка необязательна (base64url в JWT и URL).
_DECODE_OPTIONS = {
    'base16': {'casefold': False},
    'base32': {'casefold': False, 'map01': None, 'padding': True},
    'base32hex': {'casefold': False, 'padding': True},
    'base64': {'altchars': None, 'validate': True, 'padding': True},
    'base64url': {'validate': True, 'padding': True},
    'base85': {},
    'ascii85': {'foldspaces': False, 'adobe': False, 'ignorechars': _WHITESPACE},
}


class BaseDecodeError(ValueError):
    """Битая кодировка: что не так (`kind`: `alphabet` / `padding` / `length` / `range` / `framing` / `state`) и где
    (`position` — индекс во входе разового вызова или в потоке целиком)."""

    def __init__(self, message, position=None, kind='format'):
        self.position = position
        self.kind = kind
        super().__init__(message if position is None else f'{message} (позиция {position})')


class BaseLimitError(ValueError):
    """Вход или ожидаемый результат больше потолка: отказ до работы, не усечение."""


# ── параметры и границы ──────────────────────────────────────────────────────

def _scheme(scheme):
    if scheme not in _GROUPS:
        raise ValueError(f'схема base-N {scheme!r} неизвестна; допустимые: {", ".join(SCHEMES)}')
    return scheme


def _options(table, scheme, given, direction):
    allowed = table[scheme]
    unknown = sorted(set(given) - set(allowed))
    if unknown:
        raise TypeError(f'{scheme} ({direction}): неизвестные параметры {unknown}; допустимые: {sorted(allowed)}')
    options = dict(allowed)
    options.update(given)
    if options.get('altchars') is not None:
        options['altchars'] = _exact(options['altchars'], 2, 'altchars')
    if options.get('map01') is not None:
        options['map01'] = _exact(options['map01'], 1, 'map01')
    if 'wrapcol' in options and (isinstance(options['wrapcol'], bool) or not isinstance(options['wrapcol'], int)
                                 or options['wrapcol'] < 0):
        raise ValueError(f'wrapcol: целое ≥ 0, получено {options["wrapcol"]!r}')
    if 'ignorechars' in options:
        options['ignorechars'] = _as_bytes(options['ignorechars'], 'ignorechars')
    return options


def _as_bytes(data, what):
    """bytes или str (str — только ASCII: алфавиты base-N — ASCII по определению)."""
    if isinstance(data, (bytes, bytearray, memoryview)):
        return bytes(data)
    if isinstance(data, str):
        try:
            return data.encode('ascii')
        except UnicodeEncodeError as error:
            raise BaseDecodeError(f'{what}: не-ASCII символ', position=error.start, kind='alphabet') from None
    raise TypeError(f'{what}: ожидались bytes или str, получено {type(data).__name__}')


def _exact(value, length, what):
    value = _as_bytes(value, what)
    if len(value) != length:
        raise ValueError(f'{what}: ожидалось ровно {length} символа')
    return value


def _check_input(length, what):
    if length > MAX_INPUT:
        raise BaseLimitError(f'{what}: вход {length} байт больше потолка {MAX_INPUT}')


def _check_output(estimate, what):
    if estimate > MAX_OUTPUT:
        raise BaseLimitError(f'{what}: ожидаемый результат {estimate} байт больше потолка {MAX_OUTPUT}')


def _encoded_estimate(scheme, length, wrapcol):
    group_in, group_out = _GROUPS[scheme]
    estimate = -(-length // group_in) * group_out + 4                # +4: обрамление ascii85 `<~ ~>`
    if wrapcol:
        estimate += estimate // wrapcol + 1                          # перевод строки на каждые wrapcol символов
    return estimate


def _decoded_estimate(scheme, length):
    if scheme == 'ascii85':
        return length * 4                                            # `z` / `y`: 1 символ → 4 байта
    group_in, group_out = _GROUPS[scheme]
    return -(-length // group_out) * group_in


def _alphabet(scheme, options):
    if scheme == 'base64' and options.get('altchars') is not None:
        return _B64[:62] + options['altchars']
    return {'base16': _B16, 'base32': _B32, 'base32hex': _B32HEX, 'base64': _B64, 'base64url': _B64URL,
            'base85': _B85, 'ascii85': _A85}[scheme]


# ── поиск ошибки ─────────────────────────────────────────────────────────────

def _first_outside(data, allowed):
    """Индекс первого байта `data` вне набора `allowed` или `None`: проверка — `translate` (на C), поиск индекса —
    только по найденным плохим байтам."""
    bad = data.translate(None, allowed)
    if not bad:
        return None
    return min(data.find(bytes((byte,))) for byte in set(bad))


def _nth_kept(data, index, ignore):
    """Индекс во входе `index`-го символа, не входящего в `ignore` (за последним — длина входа)."""
    if not ignore:
        return min(index, len(data))
    seen = 0
    for position, byte in enumerate(data):
        if byte in ignore:
            continue
        if seen == index:
            return position
        seen += 1
    return len(data)


def _group_overflow(scheme, symbols, table):
    """Индекс первой группы base85 / ascii85 больше 2³²−1 (разбор групп архивной библиотеки владельца): неполная
    группа добивается старшим символом алфавита, как при разборе."""
    for index in range(0, len(symbols), 5):
        group = symbols[index:index + 5]
        value = 0
        for byte in group + table[-1:] * (5 - len(group)):
            value = value * 85 + table.index(byte)
        if value > 0xFFFFFFFF:
            return index
    return None


# ── разовые функции ──────────────────────────────────────────────────────────

def encode(data, scheme, **options):
    """`data` (bytes) → текст схемы (str ASCII)."""
    scheme = _scheme(scheme)
    options = _options(_ENCODE_OPTIONS, scheme, options, 'кодирование')
    data = _as_bytes(data, f'{scheme}: вход')
    _check_input(len(data), scheme)
    _check_output(_encoded_estimate(scheme, len(data), options.get('wrapcol', 0)), scheme)
    wrapper = _Wrapper(options.get('wrapcol', 0), options.get('adobe', False))
    return (wrapper.start() + wrapper.wrap(_encode_groups(data, scheme, options, final=True)) + wrapper.end()).decode(
        'ascii')


def _encode_groups(data, scheme, options, *, final):
    """Кодирование без переноса строк и обрамления; `final=False` — порция потока, выровненная по группе."""
    if scheme == 'base16':
        out = base64.b16encode(data)
        return out.lower() if options['lower'] else out
    if scheme in ('base32', 'base32hex'):
        out = (base64.b32encode if scheme == 'base32' else base64.b32hexencode)(data)
        return out if options['padding'] else out.rstrip(b'=')
    if scheme in ('base64', 'base64url'):
        out = binascii.b2a_base64(data, newline=False)
        if scheme == 'base64url':
            out = out.translate(bytes.maketrans(b'+/', b'-_'))
        elif options['altchars'] is not None:
            out = out.translate(bytes.maketrans(b'+/', options['altchars']))
        return out if options['padding'] else out.rstrip(b'=')
    if scheme == 'base85':
        return base64.b85encode(data, pad=options['pad'] and final)
    return base64.a85encode(data, foldspaces=options['foldspaces'], pad=options['pad'] and final)


def decode(text, scheme, **options):
    """Текст схемы (str ASCII или bytes) → bytes; битый вход — `BaseDecodeError` с позицией и видом."""
    scheme = _scheme(scheme)
    options = _options(_DECODE_OPTIONS, scheme, options, 'разбор')
    data = _as_bytes(text, f'{scheme}: вход')
    _check_input(len(data), scheme)
    _check_output(_decoded_estimate(scheme, len(data)), scheme)
    decoder = BaseDecoder(scheme, **options)
    return decoder.feed(data) + decoder.finish()


# ── перенос строк и обрамление ───────────────────────────────────────────────

class _Wrapper:
    """Перенос строк каждые `wrapcol` символов с колонкой между порциями; обрамление ascii85 `<~ ~>` считается в
    колонку — байт в байт как `base64.a85encode(..., wrapcol, adobe)` stdlib."""

    def __init__(self, wrapcol, adobe=False):
        self._wrap = max(wrapcol, 2 if adobe else 1) if wrapcol else 0
        self._adobe = adobe
        self._col = 0

    def wrap(self, body):
        if not self._wrap or not body:
            self._col += len(body)
            return body
        out = bytearray()
        position = 0
        while position < len(body):
            if self._col >= self._wrap:
                out.append(0x0A)
                self._col = 0
            take = min(self._wrap - self._col, len(body) - position)
            out += body[position:position + take]
            self._col += take
            position += take
        return bytes(out)

    def start(self):
        return self.wrap(b'<~') if self._adobe else b''

    def end(self):
        if not self._adobe:
            return b''
        return (b'\n' if self._wrap and self._col + 2 > self._wrap else b'') + b'~>'


# ── потоковые кодеки ─────────────────────────────────────────────────────────

class BaseEncoder:
    """Потоковое кодирование: `feed(bytes) → str` отдаёт закодированные полные группы, хвост держит; `finish() → str`
    добивает хвост (набивка, обрамление). Склейка всех выходов — байт в байт разовый `encode`."""

    def __init__(self, scheme, **options):
        self._scheme = _scheme(scheme)
        self._options = _options(_ENCODE_OPTIONS, scheme, options, 'кодирование')
        self._wrapper = _Wrapper(self._options.get('wrapcol', 0), self._options.get('adobe', False))
        self._group = _GROUPS[self._scheme][0]
        self._tail = b''
        self._started = False
        self._done = False

    def feed(self, data):
        if self._done:
            raise BaseDecodeError(f'{self._scheme}: поток уже закрыт finish()', kind='state')
        data = _as_bytes(data, f'{self._scheme}: порция')
        _check_input(len(data), self._scheme)
        buffer = self._tail + data
        aligned = len(buffer) - len(buffer) % self._group
        self._tail = buffer[aligned:]
        body = _encode_groups(buffer[:aligned], self._scheme, self._options, final=False) if aligned else b''
        return self._emit(body)

    def finish(self):
        if self._done:
            return ''
        self._done = True
        body = _encode_groups(self._tail, self._scheme, self._options, final=True) if self._tail else b''
        self._tail = b''
        return self._emit(body) + self._wrapper.end().decode('ascii')

    def _emit(self, body):
        prefix = b''
        if not self._started:
            self._started = True
            prefix = self._wrapper.start()
        return (prefix + self._wrapper.wrap(body)).decode('ascii')


class BaseDecoder:
    """Потоковый разбор: `feed(str | bytes) → bytes` отдаёт байты полных групп, хвост держит; `finish() → bytes`
    разбирает хвост. Ошибка называет позицию в потоке целиком. После набивки `=` (или конца обрамления ascii85 `~>`)
    дальше допустимы только пропускаемые символы и набивка — хвост не растёт."""

    def __init__(self, scheme, **options):
        self._scheme = _scheme(scheme)
        self._options = _options(_DECODE_OPTIONS, scheme, options, 'разбор')
        self._group = _GROUPS[self._scheme][1]
        self._alphabet = _alphabet(self._scheme, self._options)
        self._padded = self._scheme in _VALID_PADS
        self._ignore = self._options['ignorechars'] if self._scheme == 'ascii85' else _WHITESPACE
        self._pending = b''          # значимые символы неполной группы (у набивки — вся последняя группа)
        self._consumed = 0           # байт потока пройдено
        self._pad_seen = False
        self._prefix_left = b'<~' if self._scheme == 'ascii85' and self._options['adobe'] else b''
        self._terminated = False
        self._need_gt = False        # «~» закрывающего «~>» пришёл концом порции, «>» — первым символом следующей
        self._done = False

    # -- общий вход --

    def feed(self, text):
        if self._done:
            raise BaseDecodeError(f'{self._scheme}: поток уже закрыт finish()', kind='state')
        data = _as_bytes(text, f'{self._scheme}: порция')
        _check_input(len(data), self._scheme)
        _check_output(_decoded_estimate(self._scheme, len(data)), self._scheme)
        offset = self._consumed
        self._consumed += len(data)
        if self._scheme == 'ascii85':
            return self._feed_a85(data, offset)
        return self._feed_rfc(data, offset)

    def finish(self):
        if self._done:
            return b''
        self._done = True
        tail, self._pending = self._pending, b''
        end = self._consumed
        if self._scheme == 'ascii85':
            if self._prefix_left or self._need_gt or self._options['adobe'] and not self._terminated:
                raise BaseDecodeError("ascii85: обрамление adobe не закрыто '~>'", position=end, kind='framing')
            return self._decode_85(tail, end, 'ascii85')
        if self._scheme == 'base85':
            return self._decode_85(tail, end, 'base85')
        if self._scheme == 'base16':
            if len(tail) % 2:
                raise BaseDecodeError('base16: нечётная длина', position=end, kind='length')
            return base64.b16decode(tail) if tail else b''
        return self._decode_padded(tail, end, final=True)

    # -- base16 / base32 / base64 / base85 --

    def _feed_rfc(self, data, offset):
        options = self._options
        scheme = self._scheme
        if scheme in ('base64', 'base64url') and not options['validate']:
            data = data.translate(None, data.translate(None, self._alphabet + b'='))     # отбросить чужие молча
        if scheme in ('base16', 'base32', 'base32hex') and options['casefold']:
            data = data.upper()
        if scheme == 'base32' and options['map01'] is not None:
            data = data.replace(b'0', b'O').replace(b'1', options['map01'])
        allowed = self._alphabet + _WHITESPACE + (b'=' if self._padded else b'')
        position = _first_outside(data, b'=' + _WHITESPACE if self._pad_seen else allowed)
        if position is not None:
            if self._pad_seen:
                raise BaseDecodeError(f'{scheme}: данные после набивки «=»', position=offset + position,
                                      kind='padding')
            raise BaseDecodeError(f'{scheme}: символ вне алфавита: {data[position:position + 1]!r}',
                                  position=offset + position, kind='alphabet')
        symbols = data.translate(None, _WHITESPACE)
        if self._padded and not self._pad_seen and b'=' in symbols:
            first = symbols.index(b'=')
            after = symbols[first:].strip(b'=')
            if after:
                index = _nth_kept(data, first + symbols[first:].index(after[:1]), _WHITESPACE)
                raise BaseDecodeError(f'{scheme}: данные после набивки «=»', position=offset + index,
                                      kind='padding')
            self._pad_seen = True
        buffer = self._pending + symbols
        if self._pad_seen:
            cut = buffer.index(b'=') if b'=' in buffer else len(buffer)
            cut -= cut % self._group                                  # группа с набивкой — последняя, в finish()
        else:
            cut = len(buffer) - len(buffer) % self._group
        piece, self._pending = buffer[:cut], buffer[cut:]
        if not piece:
            return b''
        if scheme == 'base16':
            return base64.b16decode(piece)
        if scheme == 'base85':
            return self._decode_85(piece, offset, 'base85')
        return self._decode_padded(piece, offset, final=False)

    def _decode_padded(self, symbols, position, *, final):
        """base32 / base64: `symbols` без пробелов; `final` — последняя группа (проверка набивки и длины)."""
        scheme = self._scheme
        if final and symbols:
            pads = len(symbols) - len(symbols.rstrip(b'='))
            body = len(symbols) - pads
            if pads and (len(symbols) % self._group or pads not in _VALID_PADS[scheme]):
                raise BaseDecodeError(f'{scheme}: неверная набивка «=» ({pads} символов)', position=position,
                                      kind='padding')
            if not pads:
                missing = (self._group - body % self._group) % self._group
                if missing and self._options['padding']:
                    raise BaseDecodeError(f'{scheme}: длина не кратна {self._group} (набивка «=» отсутствует)',
                                          position=position, kind='padding')
                if missing and missing not in _VALID_PADS[scheme]:
                    raise BaseDecodeError(f'{scheme}: обрывок группы длиной {body % self._group}',
                                          position=position, kind='length')
                symbols += b'=' * missing
        if not symbols:
            return b''
        if scheme in ('base32', 'base32hex'):
            try:
                return (base64.b32decode if scheme == 'base32' else base64.b32hexdecode)(symbols)
            except binascii.Error as error:
                raise BaseDecodeError(f'{scheme}: битая последняя группа ({error})', position=position,
                                      kind='padding') from None
        if scheme == 'base64url' or self._options.get('altchars') is not None:
            source = b'-_' if scheme == 'base64url' else self._options['altchars']
            symbols = symbols.translate(bytes.maketrans(source, b'+/'))
        try:
            return binascii.a2b_base64(symbols, strict_mode=True)
        except binascii.Error as error:
            raise BaseDecodeError(f'{scheme}: битая последняя группа ({error})', position=position,
                                  kind='padding') from None

    # -- base85 / ascii85 --

    def _decode_85(self, symbols, position, scheme):
        if not symbols:
            return b''
        if len(symbols) % 5 == 1:
            raise BaseDecodeError(f'{scheme}: обрывок группы длиной 1', position=position, kind='length')
        try:
            return base64.b85decode(symbols) if scheme == 'base85' else base64.a85decode(symbols)
        except ValueError:
            index = _group_overflow(scheme, symbols, self._alphabet)
            raise BaseDecodeError(f'{scheme}: группа превышает 32 бита', position=position,
                                  kind='range' if index is not None else 'format') from None

    def _feed_a85(self, data, offset):
        options = self._options
        body = data.translate(None, self._ignore) if self._ignore else data
        skipped = 0
        if self._prefix_left:
            take = self._prefix_left[:len(body)]
            if body[:len(take)] != take:
                raise BaseDecodeError("ascii85: обрамление adobe должно начинаться с '<~'",
                                      position=offset + _nth_kept(data, 0, self._ignore), kind='framing')
            self._prefix_left = self._prefix_left[len(take):]
            body = body[len(take):]
            skipped = len(take)
        if self._need_gt and body:
            if body[:1] != b'>':
                raise BaseDecodeError("ascii85: после '~' ждали '>'", position=offset + _nth_kept(
                    data, skipped, self._ignore), kind='framing')
            self._need_gt = False
            body = body[1:]
            skipped += 1
        if self._terminated and body:
            raise BaseDecodeError("ascii85: данные после '~>'", position=offset + _nth_kept(data, skipped,
                                                                                            self._ignore),
                                  kind='framing')
        if options['adobe'] and b'~' in body:
            end = body.index(b'~')
            if body[end:] not in (b'~>', b'~'):
                raise BaseDecodeError("ascii85: данные после '~'", position=offset + _nth_kept(
                    data, skipped + end, self._ignore), kind='framing')
            self._need_gt = body[end:] == b'~'
            self._terminated = True
            body = body[:end]
        allowed = _A85 + b'z' + (b'y' if options['foldspaces'] else b'')
        index = _first_outside(body, allowed)
        if index is not None:
            raise BaseDecodeError(f'ascii85: символ вне алфавита: {body[index:index + 1]!r}',
                                  position=offset + _nth_kept(data, skipped + index, self._ignore), kind='alphabet')
        expanded = self._expand(body, data, offset, skipped)
        buffer = self._pending + expanded
        cut = len(buffer) - len(buffer) % 5
        piece, self._pending = buffer[:cut], buffer[cut:]
        return self._decode_85(piece, offset, 'ascii85')

    def _expand(self, body, data, offset, skipped):
        """Сокращения `z` / `y` — в полные пятёрки; сокращение посреди группы — ошибка с позицией."""
        shortcuts = b'zy' if self._options['foldspaces'] else b'z'
        if not body.translate(None, body.translate(None, shortcuts)):
            return body
        out = bytearray()
        carry = len(self._pending) % 5
        for index, byte in enumerate(body):
            if byte in shortcuts:
                if carry:
                    raise BaseDecodeError(f'ascii85: сокращение {bytes((byte,))!r} посреди группы',
                                          position=offset + _nth_kept(data, skipped + index, self._ignore),
                                          kind='alphabet')
                out += _A85_EXPANSION[byte]
            else:
                out.append(byte)
                carry = (carry + 1) % 5
        return bytes(out)


def create_encoder(scheme, **options):
    """Потоковый кодировщик схемы (`feed` / `finish`)."""
    return BaseEncoder(scheme, **options)


def create_decoder(scheme, **options):
    """Потоковый декодировщик схемы (`feed` / `finish`)."""
    return BaseDecoder(scheme, **options)
