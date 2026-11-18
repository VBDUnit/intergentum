# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Кадрирование: поток байт транспорта ↔ сообщения JSON-RPC (спека MCP «Transports»).

`Framer` — база: `feed(bytes) → [элемент]` порционно (порция режется где угодно, хоть посреди буквы), `encode(сообщение)
→ bytes`, потолок одного кадра. Элемент — сообщение `JsonRpcMessage` или `BadFrame`: нечитаемый кадр не роняет поток и
не теряется молча — вызывающий решает, ответить ли `-32700` и доложить ли (сервер, пишущий в stdout свои логи, —
частая поломка реального мира).

Наследники: `LineFramer` — stdio (одно сообщение — одна строка UTF-8, разделитель `\\n`, перевода строки внутри
сообщения не бывает); `SseFramer` — поток Server-Sent Events (HTML «Server-sent events» §9.2: поля `event`, `data`,
`id`, `retry`, конец события — пустая строка), события `message` → сообщения, прочие (`endpoint` старого транспорта
HTTP+SSE) → `SseEvent`; `JsonBodyFramer` — тело HTTP целиком: объект или пачка. Новый транспорт (WebSocket, длина-
префикс) — новый наследник.
"""
from .errors import PARSE_ERROR, FramingError, MessageError
from .jsonrpc import decode_messages, encode_batch

#: Потолок одного кадра по умолчанию: 16 МиБ — ответ с картинкой в base64 помещается с запасом, а бесконечная строка
#: без перевода не съест память читателя. Вызывающий ставит свой (настройки модуля).
DEFAULT_MAX_FRAME = 16 * 1024 * 1024
#: Сколько байт битого кадра показывать в диагностике: начала хватает узнать, что это (лог, баннер, трассировка).
EXCERPT = 200


class BadFrame:
    """Кадр, который не стал сообщением: причина, код JSON-RPC (`-32700` / `-32600` / `-32602`) и начало байт."""

    __slots__ = ('reason', 'code', 'excerpt')

    def __init__(self, reason, code, excerpt):
        self.reason = reason
        self.code = code
        self.excerpt = excerpt

    def __repr__(self):
        return f'BadFrame({self.code}, {self.reason!r}, {self.excerpt!r})'


class SseEvent:
    """Событие SSE не вида `message`: `event` — тип, `data` — текст, `id` — последний известный id потока."""

    __slots__ = ('event', 'data', 'id')

    def __init__(self, event, data, id):
        self.event = event
        self.data = data
        self.id = id

    def __repr__(self):
        return f'SseEvent({self.event!r}, {self.data!r}, id={self.id!r})'


class Framer:
    """База кадрирования. `batches` — разрешены ли пачки (по версии протокола: их знает только 2025-03-26)."""

    def __init__(self, *, max_frame=DEFAULT_MAX_FRAME, batches=False):
        if not isinstance(max_frame, int) or isinstance(max_frame, bool) or max_frame < 1:
            raise FramingError(f'потолок кадра — целое ≥ 1, получено {max_frame!r}')
        self.max_frame = max_frame
        self.batches = batches

    def feed(self, data):
        raise NotImplementedError

    def encode(self, message):
        raise NotImplementedError

    def _decode(self, frame, out):
        try:
            out.extend(decode_messages(frame, batches=self.batches))
        except MessageError as error:
            out.append(BadFrame(error.reason, error.code, bytes(frame[:EXCERPT])))


class LineFramer(Framer):
    """stdio: сообщение — строка, конец — `\\n` (хвостовой `\\r` срезается: сервер на Windows). Пустые строки
    пропускаются. Строка длиннее потолка — `BadFrame` и пропуск до следующего перевода строки (не держим её в памяти)."""

    def __init__(self, **options):
        super().__init__(**options)
        self._buffer = bytearray()
        self._skipping = False

    def feed(self, data):
        out = []
        start = 0
        while True:
            end = data.find(b'\n', start)
            if end < 0:
                break
            self._line(bytes(data[start:end]), out)
            start = end + 1
        rest = data[start:]
        if self._skipping:
            return out
        if len(self._buffer) + len(rest) > self.max_frame:
            out.append(BadFrame(f'строка длиннее {self.max_frame} байт', PARSE_ERROR,
                                bytes((self._buffer + rest)[:EXCERPT])))
            self._buffer.clear()
            self._skipping = True
        else:
            self._buffer += rest
        return out

    def _line(self, tail, out):
        if self._skipping:
            self._skipping = False
            self._buffer.clear()
            return
        if len(self._buffer) + len(tail) > self.max_frame:
            out.append(BadFrame(f'строка длиннее {self.max_frame} байт', PARSE_ERROR,
                                bytes((self._buffer + tail)[:EXCERPT])))
            self._buffer.clear()
            return
        line = bytes(self._buffer) + tail
        self._buffer.clear()
        if line.endswith(b'\r'):
            line = line[:-1]
        if line.strip():
            self._decode(line, out)

    @property
    def pending(self):
        """Байт недочитанной строки (у конца потока непустой хвост — оборванное сообщение)."""
        return len(self._buffer)

    def encode(self, message):
        data = message.encode() if not isinstance(message, (list, tuple)) else encode_batch(message)
        return data + b'\n'


class SseFramer(Framer):
    """Поток SSE. Строки — по `\\r\\n`, `\\r` или `\\n`; поле без значения и комментарии (`:`) — по стандарту; потолок
    — на одно событие (сумма строк `data`). `last_event_id` и `retry` (мс) — для возобновления потока."""

    def __init__(self, **options):
        super().__init__(**options)
        self._buffer = bytearray()
        self._event = ''
        self._data = []
        self._size = 0
        self._oversized = False
        self._pending_cr = False
        self.last_event_id = None
        self.retry = None

    def feed(self, data):
        out = []
        data = bytes(data)
        if self._pending_cr:
            self._pending_cr = False
            if data.startswith(b'\n'):
                data = data[1:]
        start = 0
        length = len(data)
        index = 0
        while index < length:
            byte = data[index]
            if byte == 0x0A or byte == 0x0D:
                self._line(bytes(self._buffer) + data[start:index], out)
                self._buffer.clear()
                if byte == 0x0D:
                    if index + 1 < length:
                        if data[index + 1] == 0x0A:
                            index += 1
                    else:
                        self._pending_cr = True
                start = index + 1
            index += 1
        self._buffer += data[start:]
        if len(self._buffer) > self.max_frame:
            raise FramingError(f'строка SSE длиннее {self.max_frame} байт')
        return out

    def _line(self, raw, out):
        try:
            line = raw.decode('utf-8')
        except UnicodeDecodeError as error:
            raise FramingError(f'поток SSE — не UTF-8: {error}') from None
        if not line:
            self._dispatch(out)
            return
        if line.startswith(':'):
            return
        name, colon, value = line.partition(':')
        if colon and value.startswith(' '):
            value = value[1:]
        if name == 'event':
            self._event = value
        elif name == 'data':
            self._size += len(value) + 1
            if self._size > self.max_frame:
                self._oversized = True
            elif not self._oversized:
                self._data.append(value)
        elif name == 'id':
            if '\x00' not in value:
                self.last_event_id = value
        elif name == 'retry':
            if value.isascii() and value.isdigit():
                self.retry = int(value)

    def _dispatch(self, out):
        event, data, oversized = self._event or 'message', '\n'.join(self._data), self._oversized
        self._event, self._data, self._size, self._oversized = '', [], 0, False
        if oversized:
            out.append(BadFrame(f'событие SSE длиннее {self.max_frame} байт', PARSE_ERROR, b''))
            return
        if not data:
            return                          # событие без данных стандарт не отдаёт (так сервер «пинает» поток)
        if event != 'message':
            out.append(SseEvent(event, data, self.last_event_id))
            return
        self._decode(data.encode('utf-8'), out)

    def encode(self, message):
        """Сообщение событием SSE (сервер к клиенту; для стенда и будущего `mcp_server`)."""
        data = message.encode() if not isinstance(message, (list, tuple)) else encode_batch(message)
        return b'event: message\ndata: ' + data + b'\n\n'


class JsonBodyFramer(Framer):
    """Тело HTTP целиком: один объект или пачка. `feed` копит, `finish()` разбирает накопленное; `decode(body)` —
    сразу всё тело."""

    def __init__(self, **options):
        super().__init__(**options)
        self._buffer = bytearray()

    def feed(self, data):
        if len(self._buffer) + len(data) > self.max_frame:
            raise FramingError(f'тело длиннее {self.max_frame} байт')
        self._buffer += data
        return []

    def finish(self):
        body, self._buffer = bytes(self._buffer), bytearray()
        return self.decode(body)

    def decode(self, body):
        if len(body) > self.max_frame:
            raise FramingError(f'тело длиннее {self.max_frame} байт')
        out = []
        if body.strip():
            self._decode(body, out)
        return out

    def encode(self, message):
        return message.encode() if not isinstance(message, (list, tuple)) else encode_batch(message)
