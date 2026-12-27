# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Per-run output endpoint. No kernel object or privileged path is sent to a command."""

from io import BytesIO

from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.identifiers import check_custom_tail
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from modules.safe_shell import state


MAX_ITEM = 1 << 30
MAX_TOTAL = 2 << 30
MAX_ITEMS = 4096
MAX_INPUTS = 16


class Refused(Exception):
    """A problem the user can correct, with no paths or details from the host."""


def _require(condition, explanation="Invalid output request."):
    if not condition:
        raise Refused(explanation)


def _filename(name):
    _require(isinstance(name, str) and name and not any(c in name for c in "/\\\0"),
             "Give a file name without directories.")
    stem, dot, extension = name.rpartition(".")
    if not dot or not stem or not extension:
        stem, extension = name, "bin"
    try:
        check_custom_tail(stem)
        check_custom_tail(extension)
    except ValueError:
        raise Refused("Use a valid attachment file name.") from None
    return stem, extension


def _encoded(text, window):
    step = window // 4
    for start in range(0, len(text), step):
        yield text[start:start + step].encode("utf-8", "replace")


def _copy_input(item):
    if isinstance(item, TextChunk):
        return TextChunk(item.text, type_hint=item.type_hint, extension=item.extension, id_tail=item.custom_tail)
    chunk = state.CTX.kernel_copy_chunk_atomic(item)
    for key in chunk.meta.keys():
        if key.area == AREA_GLOBAL or key.owner == "safe_shell":
            chunk.meta.delete(key.area, key.name)
    return chunk


class Output:
    """One bounded transfer at a time. The activity feed owns all completed results."""

    def __init__(self, activity, attachments, limits):
        self.activity = activity
        self.inputs = tuple(attachments or ())
        self.sizes = {}
        self.window = limits.copy_window_bytes
        self.remaining = {False: limits.max_console_chars, True: limits.max_console_chars}
        self.total = self.count = 0
        self.buffer = None
        self.reader = None
        self.owner = None
        self.closed = False

    def _reset(self):
        if self.buffer is not None:
            self.buffer.close()
        self.buffer = self.reader = self.owner = None

    def close(self):
        self.closed = True
        self._reset()

    def _reserve(self, size):
        _require(type(size) is int and 0 <= size <= MAX_ITEM, "Result exceeds the per-object limit.")
        _require(self.count < MAX_ITEMS and self.total + size <= MAX_TOTAL, "Run output limit exceeded.")
        self.count += 1
        self.total += size

    def _commit(self, chunk, publish):
        _require(not self.closed)
        message = Message((chunk,))
        message.meta.set(AREA_GLOBAL, "import", "safe_shell")
        if publish:
            message.meta.set(AREA_GLOBAL, "forward_group", "Shell results")
        else:
            message.meta.set(AREA_GLOBAL, "no_forward", True)
            if isinstance(chunk, TextChunk):
                chunk.meta.set(AREA_GLOBAL, "script_output", "stdout")
        self.activity.feed.add_message_atomic(message)

    def _text(self, text, publish):
        _require(isinstance(text, str) and len(text) <= MAX_ITEM)
        data = text.encode("utf-8", "replace")
        self._reserve(len(data))
        if len(text) <= self.remaining[publish]:
            self.remaining[publish] -= len(text)
            return TextChunk(text)
        return state.CTX.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint="text/plain", extension="txt")

    def _selected(self, position):
        _require(type(position) is int and 1 <= position <= len(self.inputs),
                 "Select an existing position in attachments. The first is 1.")
        item = self.inputs[position - 1]
        _require(isinstance(item, (TextChunk, BinaryChunk)), "Select a text or binary input.")
        if position not in self.sizes:
            self.sizes[position] = (sum(map(len, _encoded(item.text, self.window)))
                                    if isinstance(item, TextChunk) else item.size)
        return item, self.sizes[position]

    async def _read(self, link, position, offset):
        item, size = self._selected(position)
        if offset == 0:
            self._reserve(size)
            self.owner = link
            self.position, self.offset = position, 0
            if isinstance(item, TextChunk):
                self.reader = _encoded(item.text, self.window)
        _require(self.owner == link and self.position == position and self.offset == offset)
        if self.reader is not None:
            data = next(self.reader, b"")
        else:
            data = bytes(await item.read_async(offset, min(self.window, size - offset))) if size else b""
        _require((data or not size) and offset + len(data) <= size, "Incomplete attachment.")
        self.offset += len(data)
        if self.offset == size:
            self._reset()
        return {"data": data, "size": size, "hint": item.type_hint}

    def _start(self, link, name, size, hint, source=None):
        self.tail, self.ext = _filename(name)
        _require(hint is None or isinstance(hint, str) and len(hint) <= 512)
        self._reserve(size)
        self.owner, self.size, self.hint, self.source = link, size, hint, source
        self.buffer = BytesIO()
        return {"window": self.window, "size": size}

    def _append(self, offset, data):
        _require(self.buffer is not None and type(offset) is int and offset == self.buffer.tell()
                 and isinstance(data, bytes) and 0 < len(data) <= self.window and offset + len(data) <= self.size,
                 "Incomplete or out-of-order result.")
        self.buffer.write(data)

    def _finish(self, files):
        _require(self.buffer is not None and self.buffer.tell() == self.size, "Incomplete result.")
        if self.source is not None:
            path, info = self.source
            _require(not files.read(path, self.size, 1) and files.info(path) == info,
                     "File changed during publication.")
        chunk = state.CTX.kernel_create_binary_chunk_from_bytes_atomic(
            self.buffer.getvalue(), id_tail=self.tail, extension=self.ext, type_hint=self.hint)
        self._reset()
        self._commit(chunk, True)

    async def __call__(self, system, request):
        try:
            return await self._handle(system, request)
        except Refused as error:
            reason = str(error)
        except OSError:
            reason = "Cannot read the complete file or input. Check its name and read permission."
        if self.owner == system.link:
            self._reset()
        return {"error": reason}

    async def _handle(self, system, request):
        _require(not self.closed and system.command in ("echo", "publish_result") and isinstance(request, dict))
        publish = system.command == "publish_result"
        kind = request.get("kind")
        link = system.link
        _require(self.owner in (None, link))
        if kind == "read" and not publish:
            return await self._read(link, request.get("position"), request.get("offset"))
        if kind in ("piece", "next", "finish") and publish:
            _require(self.owner == link and self.buffer is not None)
            if kind == "finish":
                self._finish(system.files)
            elif kind == "piece":
                _require(self.source is None)
                self._append(request.get("offset"), request.get("data"))
            else:
                _require(self.source is not None)
                offset = self.buffer.tell()
                amount = min(self.window, self.size - offset)
                data = system.files.read(self.source[0], offset, amount)
                _require(len(data) == amount, "File changed during publication.")
                self._append(offset, data)
            return {}
        _require(self.owner is None)
        if kind == "input":
            item, size = self._selected(request.get("position"))
            self._reserve(size)
            self._commit(_copy_input(item), publish)
        elif kind == "text":
            self._commit(self._text(request.get("text"), publish), publish)
        elif kind == "start" and publish:
            return self._start(link, request.get("name"), request.get("size"), request.get("hint"))
        elif kind == "file" and publish:
            path = request.get("path")
            _require(isinstance(path, str) and path, "Provide a file path.")
            info = system.files.info(path)
            _require(info and not info["directory"] and "size" in info,
                     "Cannot read that file. Check its name and read permission.")
            return self._start(link, info["name"], info["size"], None, (path, info))
        else:
            raise Refused("Invalid output request.")
        return {}
