# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Приём publish_result одного процесса. До последней порции данные принадлежат только запуску."""
from errno import EINVAL
from io import BytesIO

from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import check_custom_tail
from kernel.entities.meta import AREA_GLOBAL
from modules.python_scripts import state

#: Окно сообщения процесса — 1 МиБ, как у отправителя в external_environment/publish.py.
WINDOW = 1 << 20
#: Пределы протокола выдачи одинаковы в обоих Python. Ограничиваем и байты, и число мелких частей.
MAX_OBJECT_BYTES = 1 << 30
MAX_TOTAL_BYTES = 2 << 30
MAX_PARTS = 8192
MAX_CALLS = 4096


def _require(condition, reason='invalid or excessive publish_result output'):
    if not condition:
        raise ValueError(reason)


def _file_name(name):
    _require(type(name) is str)
    stem, dot, extension = name.rpartition('.')
    if not dot or not stem or not extension:
        stem, extension = name, 'bin'
    return check_custom_tail(stem), check_custom_tail(extension)


def _copy(item):
    if isinstance(item, TextChunk):
        return TextChunk(item.text, type_hint=item.type_hint, extension=item.extension, id_tail=item.custom_tail)
    chunk = state.CTX.kernel_copy_chunk_atomic(item)
    for key in chunk.meta.keys():
        if key.area == AREA_GLOBAL or key.owner == 'python_scripts':
            chunk.meta.delete(key.area, key.name)
    return chunk


class OutputReceiver:
    """Один неподтверждённый буфер. Готовые части одного вызова составляют одно сообщение."""

    def __init__(self, activity, attachments, limit, message_factory):
        self.activity = activity
        self.inputs = tuple(attachments or ())
        self.remaining = max(0, limit)
        self.message_factory = message_factory
        self.message = self.pending = None
        self.calls = self.parts = self.total = self.frames = 0

    def close(self):
        if self.pending is not None:
            self.pending.close()
            self.pending = None

    def _start(self, header):
        _require(type(header) is tuple and len(header) == 5)
        first, kind, hint, ext, size = header
        _require(type(first) is bool and type(kind) is str)
        if first:
            self.calls += 1
            _require(self.calls <= MAX_CALLS)
            self.close()
            self.message = None
        else:
            _require(self.pending is None and self.message is not None)
        self.parts += 1
        _require(self.parts <= MAX_PARTS)
        if kind == 'attachment':
            _require(first and ext is None and size is None and type(hint) is int and 0 <= hint < len(self.inputs),
                     'attachment must be the zero-based index of a selected input')
            item = self.inputs[hint]
            if isinstance(item, TextChunk):
                step = WINDOW // 4
                size = sum(len(item.text[i:i + step].encode('utf-8', 'replace'))
                           for i in range(0, len(item.text), step))
            else:
                size = item.size
        elif kind == 'file':
            _require(first and ext is None)
            hint, ext = _file_name(hint)
        elif kind == 'bytes':
            if hint is not None:
                check_custom_tail(hint)
            _require(type(ext) is str and 0 < len(ext) <= 64 and ext.isascii()
                     and all(c.isalnum() or c in '_+-' for c in ext), 'invalid extension (omit the dot)')
        else:
            _require(kind == 'text' and hint is None and ext is None)
        _require(type(size) is int and 0 <= size <= MAX_OBJECT_BYTES and size <= MAX_TOTAL_BYTES - self.total)
        self.kind, self.hint, self.ext, self.expected = kind, hint, ext, size
        self.pending = BytesIO()

    def _chunk(self):
        if self.kind == 'attachment':
            return _copy(self.inputs[self.hint])
        data = self.pending.getvalue()
        mime = None
        if self.kind == 'text':
            if len(data) <= self.remaining * 4:
                text = data.decode('utf-8')
                if len(text) <= self.remaining:
                    self.remaining -= len(text)
                    return TextChunk(text)
            mime, self.ext = 'text/plain', 'txt'
        return state.CTX.kernel_create_binary_chunk_from_bytes_atomic(
            data, type_hint=mime, id_tail=self.hint, extension=self.ext)

    def _piece(self, request):
        self.frames += 1
        _require(len(request) == 4 and self.frames <= 4 * MAX_PARTS + MAX_TOTAL_BYTES // WINDOW)
        _, header, data, final = request
        _require(type(data) is bytes and len(data) <= WINDOW and type(final) is bool)
        if header is not None:
            self._start(header)
        _require(self.pending is not None)
        count = len(data)
        if self.kind == 'attachment':
            _require(final and not data)
            count = self.expected
        length = self.pending.tell() + count
        _require(length <= self.expected and (not final or length == self.expected))
        self.total += count
        self.pending.write(data)
        if final:
            chunk = self._chunk()
            self.close()
            if self.message is None:
                message = self.message_factory((chunk,))
                message.meta.set(AREA_GLOBAL, 'forward_group', 'Script results')
                self.activity.feed.add_message_atomic(message)
                self.message = message.id
            else:
                state.CTX.kernel_append_chunk_atomic(self.activity.id, self.message, chunk)

    def receive(self, request):
        try:
            self._piece(request)
        except ValueError as error:
            self.close()
            return ('error', EINVAL, str(error))
        return ('ok', None)
