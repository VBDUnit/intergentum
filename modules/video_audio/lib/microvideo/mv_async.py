# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""microvideo: асинхронный вариант сессии.

    async with microvideo.open_async(path, ...) as s:
        f = await s.read()
        await s.seek(83.5)
        async for f in s.frames(10, 20): ...

Устройство
----------
* РАБОТА — в отдельном процессе-хозяине: там живёт обычная синхронная Session.
  Процесс запускает дверь хоста (stdio_process_start); связь с ним — через его
  стандартные ввод и вывод, кадрами «длина (8 байт) + pickle». Цикл событий
  только отправляет команду и ждёт ответ; потоков нет.
* Ответы читает одна задача-читатель сессии и раздаёт их ожидающим по номеру
  команды. Отменённое ожидание не рвёт протокол: читатель дочитывает ответ.
* СУЩЕСТВО — одно, у вызывающего. Его состояние едет в хозяина с каждой
  командой и возвращается с ответом уже потраченным: упорство считается на
  ОДНОМ существе, а не на двух копиях. Паника в хозяине — исключение на await;
  состояние на момент паники тоже возвращается.
* ПОРЯДОК: операции одной сессии идут строго по очереди (замок цикла событий).
* ОТМЕНА: отменённый await не останавливает хозяина: команда доводится до
  конца, её ответ отбрасывается — но потраченное существом учитывается.
* Хозяин живёт не дольше вызывающего: конец ввода — выход.
"""
import asyncio
import itertools
import pickle
import struct
from fractions import Fraction

from .host import get_host
from . import h264dec as _H
from .mv_part import Options, new_being
from .mv_types import SessionClosedError, DecodeError, panic_from

_SKIP = ("observer", "limits")          # не переносятся между процессами
_LEN = struct.Struct(">Q")


def _being_state(b):
    return {k: getattr(b, k) for k in type(b).__slots__ if k not in _SKIP and hasattr(b, k)}


def _being_apply(b, st):
    for k, v in st.items():
        setattr(b, k, v)


def _frame(msg):
    body = pickle.dumps(msg, protocol=pickle.HIGHEST_PROTOCOL)
    return _LEN.pack(len(body)) + body


def _pack(msg):
    """Кадр протокола. Ответ, который не переносится (непереносимый объект в
    исключении), заменяется переносимой ошибкой с тем же текстом."""
    try:
        body = pickle.dumps(msg, protocol=pickle.HIGHEST_PROTOCOL)
    except (pickle.PicklingError, TypeError, AttributeError) as e:
        rid, kind, res, st, pos = msg
        res = DecodeError("%s: %s (not transferable: %s)" % (type(res).__name__, res, e))
        body = pickle.dumps((rid, "err", res, st, pos), protocol=pickle.HIGHEST_PROTOCOL)
    return _LEN.pack(len(body)) + body


# ═══ ПРОЦЕСС-ХОЗЯИН ══════════════════════════════════════════════════════════
def _host_main(source, kwargs):
    """Живёт в отдельном процессе: синхронная сессия + разбор команд."""
    from . import mv_session
    chan = get_host().stdio_channel()

    def recv():
        n = _LEN.unpack(chan.read_exactly(_LEN.size))[0]
        return pickle.loads(chan.read_exactly(n))

    being = new_being(kwargs.get("limits"))
    try:
        s = mv_session.open(source, being=being, **kwargs)
    except Exception as e:                           # открытие не удалось
        chan.write(_pack((0, "err", e, _being_state(being), None)))
        return
    aprops = None
    if s.audio is not None:
        aprops = (s.audio.sample_rate, s.audio.channels, s.audio.sample_format)
    chan.write(_pack((0, "ok", (s.info, s.audio_status, s.video_status,
                                s.subtitles_status, aprops),
                      _being_state(being), s.position)))
    gens = {}
    files = {}                                       # звук «как есть»: номер -> AudioFile
    gid = itertools.count(1)
    try:
        while True:
            try:
                rid, op, args, st = recv()
            except EOFError:                          # вызывающий ушёл
                break
            _being_apply(being, st)                  # существо вызывающего — сюда
            try:
                if op == "close":
                    res = None
                elif op == "frames":
                    g = next(gid)
                    gens[g] = s.frames(*args)
                    res = g
                elif op == "audio_file":
                    af = s.audio_file(*args)
                    g = next(gid)
                    files[g] = af
                    res = (g, {k: getattr(af, k) for k in _AUDIO_FILE_FIELDS})
                elif op == "audio_file.chunks":
                    f = files.get(args[0])
                    if f is None:
                        raise SessionClosedError("audio file handle is gone")
                    g = next(gid)
                    gens[g] = f.chunks(args[1])
                    res = g
                elif op in ("audio.chunks",):
                    g = next(gid)
                    gens[g] = s.audio.chunks(*args)
                    res = g
                elif op.startswith("audio.") or op.startswith("subtitles."):
                    view = s.audio if op.startswith("audio.") else s.subtitles
                    if view is None:
                        raise SessionClosedError("session has no %s" % op.split(".")[0])
                    res = getattr(view, op.split(".", 1)[1])(*args)
                elif op == "gen_next":
                    g, n = args
                    out = []
                    it = gens.get(g)
                    for _ in range(n):
                        try:
                            out.append(next(it))
                        except StopIteration:
                            gens.pop(g, None)
                            out.append(None)
                            break
                    res = out
                elif op == "gen_close":
                    it = gens.pop(args[0], None)
                    if it is not None:
                        it.close()
                    res = None
                else:
                    res = getattr(s, op)(*args)
                reply = (rid, "ok", res, _being_state(being), s.position)
            except Exception as e:
                reply = (rid, "err", e, _being_state(being), s.position)
            chan.write(_pack(reply))
            if op == "close":
                break
    finally:
        for it in gens.values():
            it.close()
        s.close()


# ═══ СТОРОНА ВЫЗЫВАЮЩЕГО ══════════════════════════════════════════════════════
class _AsyncVideoView:
    def __init__(self, s):
        self._s = s

    async def read(self):
        f = await self._s.read()
        return None if f is None else f.video

    async def frames(self, start=None, end=None):
        async for f in self._s.frames(start, end):
            yield f.video

    async def seek(self, t, exact=None):
        return await self._s.seek(t, exact)

    async def seek_frame(self, n):
        return await self._s.seek_frame(n)

    async def step(self, n=1):
        f = await self._s.step(n)
        return None if f is None else f.video


class _AsyncAudioView:
    """s.audio асинхронной сессии: те же методы, что у синхронной, с await."""

    def __init__(self, s):
        self._s = s
        self.sample_rate, self.channels, self.sample_format = s._aprops

    async def read(self, start=None, end=None):
        return await self._s._rpc("audio.read", start, end)

    async def chunks(self, start=None, end=None, seconds=Fraction(1, 10)):
        g = await self._s._rpc("audio.chunks", start, end, seconds)
        async for x in self._s._drain(g):
            yield x


_AUDIO_FILE_FIELDS = ("codec", "mime", "extension", "sample_rate", "channels",
                      "start", "end", "packets")


class AsyncAudioFile:
    """s.audio_file() асинхронной сессии: те же поля; chunks() — с async for."""

    def __init__(self, s, handle, fields):
        self._s = s
        self._h = handle
        for k in _AUDIO_FILE_FIELDS:
            setattr(self, k, fields[k])

    def __repr__(self):
        return "AsyncAudioFile(%s %s, %.3f..%.3f s, %d packets)" % (
            self.codec, self.mime, float(self.start), float(self.end), self.packets)

    async def chunks(self, size=1 << 20):
        g = await self._s._rpc("audio_file.chunks", self._h, size)
        async for x in self._s._drain(g):
            yield x

    def __aiter__(self):
        return self.chunks()


class _AsyncSubtitleView:
    def __init__(self, s):
        self._s = s

    @property
    def status(self):
        return self._s.subtitles_status

    async def cues(self, start=None, end=None):
        return await self._s._rpc("subtitles.cues", start, end)

    async def at(self, t):
        return await self._s._rpc("subtitles.at", t)


class AsyncSession:
    """Та же сессия, те же методы — с await. Существо — у вызывающего."""

    BATCH = 4                                      # кадров за один обмен в frames()

    def __init__(self, source, video=0, audio=0, subtitles=0, options=None,
                 being=None, limits=None):
        self._args = (source, dict(video=video, audio=audio, subtitles=subtitles,
                                   options=options or Options(), limits=limits))
        self._own_being = being is None
        self.being = being if being is not None else new_being(limits)
        self._ids = itertools.count(1)
        self._lock = None
        self._closed = False
        self._proc = None
        self._reader = None
        self._waiting = {}
        self.info = None
        self.audio_status = None
        self.video_status = None
        self.subtitles_status = None
        self._aprops = None
        self.subtitles = _AsyncSubtitleView(self)
        self.position = (0, 0)
        self.video = _AsyncVideoView(self)

    # --- запуск и обмен ---
    async def _start(self):
        # Сторона вызывающего вооружена сама — пол за открытие; процесс-хозяин —
        # кортизол ДО запуска (отпускается при закрытии).
        try:
            self.being.touch("open-async")
            self.being.charge(_H._PROC_BYTES, "async-host")
        except (_H.SerotoninBurnout, _H.CortisolBurnout) as e:
            raise panic_from(e) from e
        self._host_bytes = _H._PROC_BYTES
        self._lock = asyncio.Lock()
        self._waiting = {}
        try:
            self._proc = await get_host().stdio_process_start(_host_main, self._args)
        except OSError as e:
            await self._shutdown()
            raise SessionClosedError("async host process did not start: %s" % e) from e
        opened = asyncio.get_running_loop().create_future()
        self._waiting[0] = opened
        self._reader = asyncio.ensure_future(self._read_loop())
        kind, res = await opened
        if kind == "err":
            await self._shutdown()
            raise res
        (self.info, self.audio_status, self.video_status, self.subtitles_status,
         aprops) = res
        self._aprops = aprops
        return self

    async def _read_loop(self):
        """Единственный читатель ответов хозяина. Потраченное существом
        учитывается ВСЕГДА — и за ответ на отменённую команду тоже."""
        err = None
        try:
            while True:
                n = _LEN.unpack(await self._proc.read_exactly(_LEN.size))[0]
                rid, kind, res, st, pos = pickle.loads(await self._proc.read_exactly(n))
                _being_apply(self.being, st)
                if pos is not None:
                    self.position = pos
                fut = self._waiting.pop(rid, None)
                if fut is not None and not fut.done():
                    fut.set_result((kind, res))
        except EOFError as e:
            err = e
        finally:
            for fut in self._waiting.values():
                if not fut.done():
                    fut.set_exception(SessionClosedError(
                        "async host process ended%s" % ("" if err is None else ": %s" % err)))
            self._waiting.clear()

    async def _rpc(self, op, *args):
        if self._closed:
            raise SessionClosedError("async session is closed")
        if self._reader is None:
            raise SessionClosedError("async session is not started: use open_async()")
        try:
            self.being.touch("async-" + op)      # пол за вызов — и у вызывающего
        except (_H.SerotoninBurnout, _H.CortisolBurnout) as e:
            raise panic_from(e) from e
        async with self._lock:
            if self._reader.done():
                raise SessionClosedError("async host process ended")
            rid = next(self._ids)
            fut = asyncio.get_running_loop().create_future()
            self._waiting[rid] = fut
            await self._proc.write(_frame((rid, op, args, _being_state(self.being))))
            kind, res = await fut
        if kind == "err":
            if isinstance(res, (_H.SerotoninBurnout, _H.CortisolBurnout)):
                raise panic_from(res) from res                 # различимо
            raise res
        return res

    # --- методы сессии ---
    async def read(self):
        return await self._rpc("read")

    async def seek(self, t, exact=None):
        return await self._rpc("seek", t, exact)

    async def seek_frame(self, n):
        return await self._rpc("seek_frame", n)

    async def step(self, n=1):
        return await self._rpc("step", n)

    async def _drain(self, g):
        try:
            while True:
                batch = await self._rpc("gen_next", g, self.BATCH)
                for f in batch:
                    if f is None:
                        return
                    yield f
        finally:
            if not self._closed:
                try:
                    await self._rpc("gen_close", g)
                except (SessionClosedError, OSError):
                    # хозяин уже ушёл — вместе с ним ушёл и перебор
                    self._closed = True

    async def frames(self, start=None, end=None):
        g = await self._rpc("frames", start, end)
        async for f in self._drain(g):
            yield f

    async def audio_file(self, start=None, end=None):
        """Звуковая дорожка «как есть» файлом (см. Session.audio_file)."""
        h, fields = await self._rpc("audio_file", start, end)
        return AsyncAudioFile(self, h, fields)

    @property
    def audio(self):
        return _AsyncAudioView(self) if self._aprops is not None else None

    @property
    def closed(self):
        return self._closed

    async def close(self):
        if self._closed:
            return
        if self._proc is not None and self._reader is not None and not self._reader.done():
            try:
                await self._rpc("close")
            except (OSError, SessionClosedError):
                # хозяин уже ушёл — закрывать нечего, ниже только уборка
                self._closed = True
        await self._shutdown()

    async def _shutdown(self):
        self._closed = True
        if getattr(self, "_host_bytes", 0):
            self.being.release(self._host_bytes)
            self._host_bytes = 0
        if self._proc is not None:
            if await self._proc.wait(10) is None:
                self._proc.kill()
                await self._proc.wait(5)
        if self._reader is not None:
            if not self._reader.done():
                self._reader.cancel()
            try:
                await self._reader
            except asyncio.CancelledError:
                if not self._reader.cancelled():
                    raise

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.close()
        return False


class _Opener:
    """open_async(...) — и `await`, и `async with`."""

    def __init__(self, *a, **k):
        self._s = AsyncSession(*a, **k)

    def __await__(self):
        return self._s._start().__await__()

    async def __aenter__(self):
        return await self._s._start()

    async def __aexit__(self, *exc):
        await self._s.close()
        return False


def open_async(source, video=0, audio=0, subtitles=0, options=None, being=None, limits=None):
    """Асинхронная сессия: `async with open_async(...) as s` или `s = await open_async(...)`."""
    return _Opener(source, video, audio, subtitles, options, being, limits)
