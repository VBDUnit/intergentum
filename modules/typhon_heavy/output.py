# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Приёмник одного запуска. В ленте появляются только законченные части."""
from errno import EINVAL
from io import BytesIO

from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import CUSTOM_TAIL_MAX_BYTES, check_custom_tail
from kernel.entities.meta import AREA_GLOBAL
from modules.typhon_heavy import state
from modules.typhon_heavy.lib.typhon_heavy import output_parts as protocol


def _require(condition):
    if not condition:
        raise PermissionError('invalid or excessive script output')


def _file_name(name):
    """Проверить имя из песочницы. Как у SafeShell, без расширения добавляем .bin."""
    _require(type(name) is str and len(name) <= 2 * CUSTOM_TAIL_MAX_BYTES + 1)
    stem, dot, extension = name.rpartition('.')
    if not dot or not stem or not extension:
        stem, extension = name, 'bin'
    try:
        return check_custom_tail(stem), check_custom_tail(extension)
    except ValueError:
        raise OSError(EINVAL, 'invalid attachment file name') from None


def _new_input_chunk(item):
    """Новое имя и чистые служебные признаки, без чтения тела бинарного вложения."""
    if isinstance(item, TextChunk):
        return TextChunk(item.text, type_hint=item.type_hint, extension=item.extension, id_tail=item.custom_tail)
    copy = state.CTX.kernel_copy_chunk_atomic(item)
    for key in copy.meta.keys():
        if key.area == AREA_GLOBAL or key.owner == 'typhon_heavy':
            copy.meta.delete(key.area, key.name)
    return copy


class OutputReceiver:
    """One bounded buffer, no queue. The feed owns committed data, including after cancellation."""

    def __init__(self, activity, attachments, limit, message_factory, progress):
        self.activity = activity
        self.inputs = tuple(attachments or ())
        self.sizes = {}
        self.remaining = {False: max(0, limit), True: max(0, limit)}
        self.message_factory = message_factory
        self.progress = progress
        self.message = self.pending = None
        self.calls = self.parts = self.total = self.frames = 0
        self.published = False

    def _size(self, index):
        if type(index) is not int or not 0 <= index < len(self.inputs):
            return None
        if index not in self.sizes:
            item = self.inputs[index]
            if isinstance(item, TextChunk):
                step = protocol.TEXT_WINDOW
                size = sum(len(item.text[i:i + step].encode('utf-8', 'replace'))
                           for i in range(0, len(item.text), step))
            else:
                size = item.size
            self.sizes[index] = size
        return self.sizes[index]

    def _start(self, header):
        _require(type(header) is tuple and len(header) == 6)
        publish, first, kind, hint, ext, size = header
        _require(type(publish) is bool and type(first) is bool and type(kind) is str)
        if first:
            self.calls += 1
            _require(self.calls <= protocol.MAX_CALLS)
            self.close()
            self.message = None
            self.publish = publish
        else:
            _require(self.pending is None and self.message is not None and publish == self.publish)
        self.parts += 1
        _require(self.parts <= protocol.MAX_PARTS)
        self.tail = None
        if kind == 'named_bytes':
            _require(publish and first and type(hint) is tuple and len(hint) == 2)
            hint, tail = hint
            try:
                self.tail = check_custom_tail(tail)
            except ValueError:
                raise OSError(EINVAL, 'invalid id_tail') from None
            kind = 'bytes'
        if kind == 'text':
            _require(size is None and hint is None and ext is None)
        else:
            _require(type(size) is int and 0 <= size <= protocol.MAX_OBJECT_BYTES
                     and size <= protocol.MAX_TOTAL_BYTES - self.total)
            if kind == 'attachment':
                _require(ext is None and self._size(hint) == size)
            elif kind == 'file':
                _require(publish and first and ext is None)
                hint, ext = _file_name(hint)
            else:
                _require(kind == 'bytes' and (protocol.valid_extension(ext) if hint is None
                                             else protocol.valid_binary_snapshot((b'', hint, ext))))
        self.kind, self.hint, self.ext, self.expected = kind, hint, ext, size
        self.pending = BytesIO()

    def _make_chunk(self):
        if self.kind == 'attachment':
            return _new_input_chunk(self.inputs[self.hint])
        data = self.pending.getvalue()
        if self.kind == 'file':
            return state.CTX.kernel_create_binary_chunk_from_bytes_atomic(data, id_tail=self.hint, extension=self.ext)
        if self.kind == 'text':
            room = self.remaining[self.publish]
            if len(data) <= room * 4:
                text = data.decode('utf-8')
                if len(text) <= room:
                    self.remaining[self.publish] -= len(text)
                    if not self.publish:
                        self.progress(text)
                    return TextChunk(text)
            self.hint, self.ext = 'text/plain', 'txt'
        return state.CTX.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint=self.hint, extension=self.ext,
                                                                      id_tail=self.tail)

    def _commit(self, chunk):
        if self.message is None:
            message = self.message_factory((chunk,))
            if self.publish:
                message.meta.set(AREA_GLOBAL, 'forward_group', 'Script results')
            else:
                message.meta.set(AREA_GLOBAL, 'no_forward', True)
            self.activity.feed.add_message_atomic(message)
            self.message = message.id
        else:
            state.CTX.kernel_append_chunk_atomic(self.activity.id, self.message, chunk)
        if self.publish:
            self.published = True

    def receive(self, *args):
        self.frames += 1
        _require(self.frames <= 4 * protocol.MAX_PARTS + protocol.MAX_TOTAL_BYTES // protocol.TEXT_WINDOW)
        if len(args) == 2 and args[0] == 'size':
            return self._size(args[1])
        _require(len(args) == 4 and args[0] == 'piece')
        _, header, data, final = args
        _require(type(data) is bytes and len(data) <= protocol.WINDOW and type(final) is bool)
        if header is not None:
            self._start(header)
        _require(self.pending is not None)
        amount = len(data)
        if self.kind == 'attachment':
            _require(final and not data)
            amount = self.expected
        length = self.pending.tell() + amount
        _require(length <= protocol.MAX_OBJECT_BYTES and amount <= protocol.MAX_TOTAL_BYTES - self.total)
        if self.expected is not None:
            _require(length <= self.expected and (not final or length == self.expected))
        self.total += amount
        self.pending.write(data)
        if final:
            try:
                self._commit(self._make_chunk())
            finally:
                self.close()

    def close(self):
        if self.pending is not None:
            self.pending.close()
            self.pending = None
