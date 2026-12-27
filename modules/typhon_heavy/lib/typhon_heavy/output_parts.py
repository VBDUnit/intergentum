# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ordered, acknowledged output for hosts that supply core.output_part.

The destination belongs to the host. A run has one in-flight part. Only the
last frame commits that part. A new call may follow a caught file error.
"""
from .errors import ErrorKind, TyphonError
from .values import DANGER_convert as convert, DANGER_files as files
from .values import DANGER_handles as handles, DANGER_render as render
from .values import DANGER_calls as calls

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


def valid_extension(text):
    return (type(text) is str and 0 < len(text) <= 64 and text.isascii()
            and all(c.isalnum() or c in "_+-" for c in text))


def valid_binary_snapshot(value):
    if type(value) is not tuple or len(value) != 3:
        return False
    data, mime, ext = value
    return (type(data) is bytes and type(mime) is str and 2 < len(mime) <= 255
            and mime.isascii() and mime.count("/") == 1 and not mime.startswith("/")
            and not mime.endswith("/") and all(c.isalnum() or c in "/!#$&^_.+-" for c in mime)
            and valid_extension(ext))


def _export(ev, value, number):
    """Only direct handles opt in. Never infer an export from a guest tuple."""
    s = ev.serotonin
    s.stress(1)
    if type(value) is bytes:
        return value, None, "bin"
    if handles.is_handle(value):
        export = convert.snapshot_exporter(s, value, ev.registry)
        if export is not None:
            name = value._видимое
            try:
                result = calls._вызвать_и_проверить(
                    s, name, "TYPHON_RETURNABLE", False, export, keep_refusal=True)
            except calls._kit_отказ() as refusal:
                s.check_running()
                s.stress(len(refusal.message))
                return "[Export error (argument %d, %s): %s]" % (number, name, refusal.message)
            s.stress(1)
            if valid_binary_snapshot(result):
                return result
            if type(result) is bytes:
                return result, None, "bin"
            if not (type(result) is tuple and result and type(result[0]) is bytes):
                try:
                    value = convert.to_typhon(s, result)
                except TyphonError as error:
                    s.check_running()
                    if error.kind != ErrorKind.TYPE:
                        raise
                else:
                    return render.to_text(s, value)
            error = calls._фасад_сломан(name, "TYPHON_RETURNABLE", "invalid snapshot or media metadata")
            s.mark_terminal(error)
            raise error
    return render.to_text(s, value)


class OutputParts:
    """One per run. Transfer charge = 1 per object, then one per byte.

    Encoding, reading, conversion and channel exchanges keep their own costs.
    Parts retain neither the source data nor a second console log.
    """

    def __init__(self, ev, send):
        self.ev = ev
        self.send = send
        self.s = ev.serotonin
        self.organism = ev.milieu.organism
        self.total = self.calls = self.parts = 0

    def _ask(self, *args):
        self.s.check_running()
        try:
            return self.send(*args)
        except OSError:
            self.s.check_running()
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

    def _binary(self, data, mime, ext):
        self._begin("bytes", len(data), mime, ext)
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
        suffix = path[-65:].rpartition(".")
        ext = suffix[2] if suffix[1] and valid_extension(suffix[2]) else "bin"
        self._begin("bytes", size, None, ext)
        memory = 4096 + 6 * min(size, WINDOW)
        self.organism.charge(memory)
        try:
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
                self._binary(*part)
            else:
                if len(args) == 1:
                    return self._text((part, end))
                self._text((part,))
            del part
        if end or not args:
            self._text((end,))
