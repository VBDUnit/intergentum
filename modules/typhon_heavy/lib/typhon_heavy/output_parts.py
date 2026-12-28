# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ordered, acknowledged output for hosts that supply core.output_part.

The destination belongs to the host. A run has one in-flight part. Only the
last frame commits that part. A new call may follow a caught file error.
"""
from errno import EINVAL

from .errors import ErrorKind, TyphonError
from .values import DANGER_convert as convert, DANGER_files as files
from .values import DANGER_handles as handles, DANGER_render as render
from .values import DANGER_calls as calls
from .values.DANGER_convert import valid_extension, valid_binary_snapshot

WINDOW = 1 << 20
TEXT_WINDOW = WINDOW // 4
MAX_OBJECT_BYTES = 1 << 30
MAX_TOTAL_BYTES = 2 << 30
MAX_CALLS = 4096
MAX_PARTS = 8192


def _invalid(message):
    raise TyphonError(ErrorKind.TYPE, message, None)


def _limit():
    raise TyphonError(ErrorKind.VALUE, "too much output in this run", None)


def _export(ev, value, number):
    """Only direct handles opt in. Never infer an export from a guest tuple."""
    s = ev.serotonin
    s.stress(1)
    if type(value) is bytes:
        return value, None, "bin"
    if handles.is_handle(value):
        try:
            result = convert.snapshot(s, value, ev.registry, for_output=True, level=ev.depth)
        except calls._kit_отказ() as refusal:
            return "[Export error (argument %d, %s): %s]" % (number, value._видимое, refusal.message)
        if result is not convert.NO_SNAPSHOT:
            if type(result) is bytes:
                return result, None, "bin"
            if type(result) is tuple and result and type(result[0]) is bytes:
                return result
            value = result
    return render.to_text(s, value)


class OutputParts:
    """One per run. Transfer charge = 1 per object, then one per byte.

    Encoding, reading, conversion and channel exchanges keep their own costs.
    Parts retain neither the source data nor a second console log.
    """

    def __init__(self, ev, send, *, named_files=False):
        self.ev = ev
        self.send = send
        self.named_files = named_files
        self.header = None
        self.s = ev.serotonin
        self.organism = ev.milieu.organism
        self.total = self.calls = self.parts = 0

    def _ask(self, *args):
        self.s.check_running()
        try:
            return self.send(*args)
        except OSError as exc:
            self.s.check_running()
            if exc.errno == EINVAL and self.header is not None and self.header[2] == "file":
                raise TyphonError(ErrorKind.VALUE, "invalid attachment file name. Rename the file and retry", None) from None
            if exc.errno == EINVAL and self.header is not None and self.header[2] == "named_bytes":
                raise TyphonError(ErrorKind.VALUE, "invalid id_tail for the attachment", None) from None
            raise TyphonError(ErrorKind.VALUE, "output was refused by the host", None) from None

    def _begin(self, kind, size=None, hint=None, extension=None):
        self.s.stress(1)
        if self.parts >= MAX_PARTS:
            _limit()
        self.parts += 1
        self.size = 0
        self.header = self.publish, self.first, kind, hint, extension, size
        self.first = False
        if size is not None:
            self._pay(size)

    def _pay(self, count):
        if count > MAX_OBJECT_BYTES - self.size or count > MAX_TOTAL_BYTES - self.total:
            _limit()
        if count:
            self.s.stress(count)
        self.total += count
        self.size += count

    def _frame(self, piece, last):
        self._ask("piece", self.header, piece, last)
        self.header = None

    def _text(self, strings):
        self._begin("text")
        # Batch small fields and their separators. Bound both the payload and
        # the number of fragments, even for thousands of empty strings.
        pending = []
        used = reserved = 0
        try:
            for text in strings:
                self.s.stress(1)
                if len(text) > MAX_OBJECT_BYTES - self.size:
                    _limit()
                for pos in range(0, len(text), TEXT_WINDOW):
                    count = min(TEXT_WINDOW, len(text) - pos)
                    self.s.stress(count)
                    if used + count * 4 > WINDOW or len(pending) >= 1024:
                        self._frame(b"".join(pending), False)
                        pending.clear()
                        self.organism.release(reserved)
                        used = reserved = 0
                    # Source slice, UTF-8 bytes, joined buffer and request.
                    memory = 128 + 20 * count
                    self.organism.charge(memory)
                    reserved += memory
                    data = text[pos:pos + count].encode("utf-8", "replace")
                    self._pay(len(data))
                    pending.append(data)
                    used += len(data)
                    del data
            self._frame(b"".join(pending), True)
        finally:
            pending.clear()
            self.organism.release(reserved)

    def _binary(self, data, mime, ext, tail):
        if tail is None:
            self._begin("bytes", len(data), mime, ext)
        else:
            self._begin("named_bytes", len(data), (mime, tail), ext)
        for pos in range(0, max(1, len(data)), WINDOW):
            end = min(pos + WINDOW, len(data))
            memory = 1024 + 3 * (end - pos)
            self.organism.charge(memory)
            try:
                self._frame(data[pos:end], end == len(data))
            finally:
                self.organism.release(memory)

    def _file(self, path):
        self.s.stress(1)
        fs = self.ev.script_fs
        if fs is None:
            raise TyphonError(ErrorKind.VALUE, "file access is restricted here", None)
        size = files._п_getsize(self.s, fs.os_path, [path], {})
        memory = 4096 + 6 * min(size, WINDOW) + (16 * len(path) if self.named_files else 0)
        self.organism.charge(memory)
        try:
            if self.named_files:
                # The host gets just the leaf, even for Windows paths on a POSIX host.
                self.s.stress(len(path))
                name = files._п_basename(self.s, fs.os_path, [path.replace("\\", "/")], {})
                self._begin("file", size, name)
            else:
                suffix = path[-65:].rpartition(".")
                ext = suffix[2] if suffix[1] and valid_extension(suffix[2]) else "bin"
                self._begin("bytes", size, None, ext)
            source = files.открыть(fs, self.s, [path, "rb"], {})
            try:
                remaining = size
                while remaining:
                    data = source.прочитать(self.s, min(WINDOW, remaining))
                    if not data:
                        raise TyphonError(ErrorKind.VALUE, "file ended before the expected size", None)
                    self._frame(data, False)
                    remaining -= len(data)
                    del data
                if source.прочитать(self.s, 1):
                    raise TyphonError(ErrorKind.VALUE, "file grew during output", None)
            finally:
                source.закрыть(self.s)
            self._frame(b"", True)
        finally:
            self.header = None
            self.organism.release(memory)

    def _attachment(self, index):
        self.s.stress(1)
        if type(index) is not int or index < 0:
            _invalid("attachment must be a zero-based integer index")
        self.s.stress_magnitude(index, 31)
        if index.bit_length() > 31:
            raise TyphonError(ErrorKind.VALUE, "no selected attachment at this index", None)
        size = self._ask("size", index)
        if type(size) is not int or size < 0:
            raise TyphonError(ErrorKind.VALUE, "no selected attachment at this index", None)
        self._begin("attachment", size, index)
        self._frame(b"", True)

    def write(self, publish, args, kwargs):
        self.s.stress(1)
        if self.calls >= MAX_CALLS:
            _limit()
        self.calls += 1
        self.first = True
        self.publish = publish
        if "attachment" in kwargs or "file" in kwargs:
            if args or len(kwargs) != 1:
                _invalid("use attachment= or file= alone, without other arguments")
            if "attachment" in kwargs:
                return self._attachment(kwargs["attachment"])
            return self._file(kwargs["file"])
        sep = kwargs.pop("sep", " ")
        end = kwargs.pop("end", "\n")
        tail = extension = None
        if publish and ("id_tail" in kwargs or "extension" in kwargs):
            if len(args) != 1 or not (type(args[0]) is bytes or handles.is_handle(args[0])):
                _invalid("id_tail and extension require one binary argument")
            if "id_tail" in kwargs:
                tail = kwargs.pop("id_tail")
                if type(tail) is not str or not 0 < len(tail) <= 255:
                    _invalid("id_tail must be a non-empty string of at most 255 UTF-8 bytes")
            if "extension" in kwargs:
                extension = kwargs.pop("extension")
                if type(args[0]) is not bytes or not valid_extension(extension):
                    _invalid("extension requires raw bytes and an extension without a dot")
        if kwargs:
            _invalid("invalid keyword argument for %s()" % ("publish_result" if publish else "print"))
        if type(sep) is not str or type(end) is not str:
            _invalid("sep and end must be strings")
        # A text-only call is one record. Providers may insert newlines between
        # adjacent text parts, so separators must stay inside the record.
        self.s.stress(max(1, len(args)))
        if not any(type(v) is bytes or handles.is_handle(v) for v in args):
            def fields():
                for i, value in enumerate(args):
                    if i and sep:
                        yield sep
                    yield render.to_text(self.s, value)
                yield end
            return self._text(fields())
        for i, value in enumerate(args, 1):
            if i > 1 and sep:
                self._text((sep,))
            part = _export(self.ev, value, i)
            if type(part) is tuple:
                # A codec owns its temporary allocation. Hold the returned body
                # across transfers alongside the transport's window reservation.
                held = len(part[0]) if handles.is_handle(value) else 0
                self.organism.charge(held)
                try:
                    self._binary(part[0], part[1], extension or part[2], tail)
                finally:
                    self.organism.release(held)
            else:
                if tail is not None:
                    _invalid("id_tail requires a binary export")
                if len(args) == 1:
                    return self._text((part, end))
                self._text((part,))
            del part
        if end or not args:
            self._text((end,))
