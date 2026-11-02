# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Асинхронный потоковый вход: open_stream_async.

Декод идёт в отдельном процессе ОС: чистый Python на HE-AAC v2 -- десятки мс на пакет, нарезкой
в 10 мс не уложиться, потоки не помогают. Процесс запускает дверь хоста (HostMethods.open_worker),
сама либа процессов, потоков и пулов не создаёт. В процессе работает тот же синхронный декодер,
поэтому результат бит в бит совпадает с open_stream.

Порядок: decode()/reset()/flush()/close() ставят запрос в очередь синхронно в момент вызова и
возвращают awaitable -- порядок задаётся вызовом, а не await; запросы исполняются по очереди.
Отмена: не отправленный запрос снимается, и декодер требует reset() (NeedsResetError);
отправленный декодируется целиком (состояние декодера остаётся целым), результат выбрасывается.

Вегетатика: существо одно, у вызывающего. С каждым запросом в процесс уходит снимок гормонов;
процесс тратит от снимка и возвращает дельты; они списываются с существа вызывающего
(Homeostasis.absorb) до возврата await. Паника в процессе -- LimitExceededError на await.
Процесс декода изолирован: по желанию ему ставится стена ОС на адресное пространство
(process_memory_limit_mb), по умолчанию её нет.
"""
from ..api import _codec_or_raise, open_stream
from ..core.common import (ArgumentError, AudioError, DEFAULT, DecodeError, Homeostasis, LimitExceededError,
                           MalformedError, Track, UnsupportedError, beast, bytes_per_sample)
from ..host import get_host
from .base import AudioBuffer, NeedsResetError, StreamChunk, StreamInfo
from .wire import _wire_pack, _wire_unpack

_WORKER_ARGS = ('--stream-worker',)


def _worker_module():
    """Имя модуля воркера для `python -m`: в пакете -- <пакет>.stream.worker_main; в собранном
    одном файле воркер -- сам этот модуль."""
    tail = '.stream.process'
    if __name__.endswith(tail):
        return __name__[:-len(tail)] + '.stream.worker_main'
    return __name__


def _worker_frame_write(write, obj):
    data = _wire_pack(obj)
    write(len(data).to_bytes(4, 'little') + data)


def _worker_frame_read(read):
    n = int.from_bytes(read(4), 'little')
    return _wire_unpack(read(n))


def _being_snapshot(h):
    return (h.serotonin, h.cortisol, h._cort_cap, h.grind_counter, h.op_counter)


def _being_load(hs, snap):
    ser, cort, cap, grind, ops = snap
    hs.serotonin = ser
    hs.cortisol = cort
    hs._cort_cap = cap
    hs.grind_counter = grind
    hs.op_counter = ops


def _being_delta(hs, snap):
    ser, cort, cap, grind, ops = snap
    return (max(0, ser - hs.serotonin), hs.cortisol - cort, max(0, hs.grind_counter - grind),
            max(0, hs.op_counter - ops))


def _stream_props(dec):
    return {'sample_rate': dec.sample_rate, 'channels': dec.channels,
            'channel_roles': list(dec.channel_roles), 'sample_format': dec.sample_format,
            'max_packet_samples': dec.max_packet_samples, 'max_channels': dec.max_channels,
            'delay_samples': dec.delay_samples, 'preroll_packets': dec.preroll_packets,
            'preroll_exact': dec.preroll_exact, 'preroll_note': dec.preroll_note,
            'settled': dec._settled, 'packet_index': dec._packet_index}


def _pack_exc(e):
    if isinstance(e, LimitExceededError):
        return ('LimitExceededError', str(e), e.hormone, e.op)
    for cls in (NeedsResetError, MalformedError, UnsupportedError, DecodeError, ArgumentError, AudioError):
        if isinstance(e, cls):
            return (cls.__name__, str(e), None, None)
    if isinstance(e, (ValueError, TypeError)):
        return ('ArgumentError', str(e), None, None)
    return ('AudioError', 'internal error in stream worker: %s: %s' % (type(e).__name__, e), None, None)


_EXC_BY_NAME = {'NeedsResetError': NeedsResetError, 'MalformedError': MalformedError,
                'UnsupportedError': UnsupportedError, 'DecodeError': DecodeError,
                'ArgumentError': ArgumentError, 'AudioError': AudioError}


def _unpack_exc(p):
    if not (isinstance(p, tuple) and len(p) == 4 and isinstance(p[0], str) and isinstance(p[1], str)):
        return AudioError('stream worker sent a malformed error report')
    name, msg, hormone, op = p
    if name == 'LimitExceededError':
        return LimitExceededError(msg, hormone=hormone, op=op)
    if name == 'SystemExit':
        return SystemExit(msg)
    return _EXC_BY_NAME.get(name, AudioError)(msg)


def _stream_worker(conn, codec, config, limits, on_error, snap):
    """Тело процесса декода (conn: send/recv кадров). Отвечает кортежами (ok, payload, delta, props).
    Граница процесса обязана донести до вызывающего любой сбой, поэтому здесь ловится всё, что
    наследует Exception, и отправляется отчётом; SystemExit (mem_kill) тоже передаётся -- его
    поднимет вызывающий."""
    hs = Homeostasis(limits)
    _being_load(hs, snap)
    try:
        dec = open_stream(codec, config, state=hs, limits=limits, on_error=on_error)
    except SystemExit as e:
        conn.send((False, ('SystemExit', str(e), None, None), _being_delta(hs, snap), None))
        return
    except Exception as e:
        conn.send((False, _pack_exc(e), _being_delta(hs, snap), None))
        return
    conn.send((True, None, _being_delta(hs, snap), _stream_props(dec)))
    while True:
        try:
            op, args, snap = conn.recv()
        except (EOFError, OSError, AudioError, ValueError):
            return
        _being_load(hs, snap)
        try:
            if op == 'decode':
                ck = dec.decode(args)
                payload = ([bytes(t.samples) for t in ck.tracks], ck.sample_count, ck.sample_rate,
                           list(ck.channel_roles), ck.sample_format, ck.format_changed,
                           ck.concealed, ck.settled)
            elif op == 'flush':
                ck = dec.flush()
                payload = ([bytes(t.samples) for t in ck.tracks], 0, ck.sample_rate,
                           list(ck.channel_roles), ck.sample_format, False, False, dec._settled)
            elif op == 'reset':
                dec.reset(args)
                payload = None
            elif op == 'close':
                dec.close()
                conn.send((True, None, _being_delta(hs, snap), _stream_props(dec)))
                return
            else:
                raise ArgumentError('unknown stream worker request %r' % (op,))
            reply = (True, payload, _being_delta(hs, snap), _stream_props(dec))
        except SystemExit as e:
            conn.send((False, ('SystemExit', str(e), None, None), _being_delta(hs, snap), None))
            return
        except Exception as e:
            reply = (False, _pack_exc(e), _being_delta(hs, snap), _stream_props(dec))
        conn.send(reply)


class AsyncStreamDecoder:
    """Асинхронный потоковый декодер (см. open_stream_async). Те же методы и свойства, что у
    синхронного; decode/flush/reset/close возвращают awaitable."""

    def __init__(self, codec, config, state, limits, on_error, mem_limit_mb):
        import asyncio
        self._asyncio = asyncio
        self.codec = codec
        self._h = beast(state, limits)
        self._limits = limits
        self._args = (codec, config, limits, on_error, mem_limit_mb)
        self._queue = []                 # [(op, args, future, out)]
        self._wake = None
        self._worker = None
        self._chan = None
        self._closed = False
        self._needs_reset = False
        self._props = {}
        self._charged = 0

    # --- свойства (зеркало синхронного)
    def __getattr__(self, name):
        props = self.__dict__.get('_props') or {}
        if name in props:
            return props[name]
        raise AttributeError(name)

    @property
    def settled(self):
        return self._props.get('settled', True)

    def info(self):
        p = self._props
        return StreamInfo(self.codec, p['sample_rate'], p['channels'], list(p['channel_roles']),
                          p['sample_format'], p['max_packet_samples'], p['max_channels'],
                          p['delay_samples'], p['preroll_packets'], p['preroll_exact'],
                          p['preroll_note'], {})

    # --- обмен кадрами с процессом
    async def _send(self, obj):
        data = _wire_pack(obj)
        await self._chan.write(len(data).to_bytes(4, 'little') + data)

    async def _recv(self, op):
        n = int.from_bytes(await self._chan.read_exactly(4), 'little')
        h = self._h
        h.charge(n, op)                              # приём ответа -- память до чтения
        try:
            data = await self._chan.read_exactly(n)
            reply = _wire_unpack(data)
        finally:
            h.release(n)
        if not (isinstance(reply, tuple) and len(reply) == 4 and isinstance(reply[2], tuple)
                and len(reply[2]) == 4 and all(isinstance(x, int) for x in reply[2])):
            raise AudioError('stream worker sent a malformed reply')
        return reply

    # --- жизненный цикл
    async def _start(self):
        loop = self._asyncio.get_running_loop()
        h = self._h
        h.stress(1, 'stream.async.open')             # минимум за вызов -- у вызывающего
        opener = getattr(get_host(), 'open_worker', None)
        if opener is None:
            raise UnsupportedError('asynchronous decoding needs a host with open_worker()')
        codec, config, limits, on_error, mem = self._args
        snap = _being_snapshot(h)
        msg = (codec, config, limits, on_error, snap, mem)
        _wire_pack(msg)                              # неотправляемый config -- ошибка до запуска
        try:
            self._chan = await opener(_worker_module(), list(_WORKER_ARGS))
            await self._send(msg)
            reply = await self._recv('stream.async.open')
        except (EOFError, OSError) as e:
            await self._kill()
            raise AudioError('stream worker process failed to start: %s' % e) from None
        except BaseException:
            await self._kill()
            raise
        ok, payload, delta, props = reply
        self._absorb(delta, 'stream.async.open')
        if not ok:
            await self._kill()
            raise _unpack_exc(payload)
        self._props = props
        self._wake = self._asyncio.Event()
        self._worker = loop.create_task(self._run())
        return self

    def _absorb(self, delta, op):
        ser, cort, grind, ops = delta
        self._h.absorb(ser, cort, grind, ops, op)

    async def _kill(self):
        chan, self._chan = self._chan, None
        if chan is not None:
            try:
                await chan.close()
            except (OSError, EOFError):
                pass                                 # процесс уже ушёл -- закрывать нечего

    # --- очередь
    def _submit(self, op, args=None, out=None):
        fut = self._asyncio.get_running_loop().create_future()
        if self._closed:
            fut.set_exception(ArgumentError('stream decoder is closed'))
            return fut
        if op == 'decode' and out is not None:
            self._check_out(out)                      # ошибка до записи в буфер
        self._queue.append((op, args, fut, out))
        if op == 'close':
            self._closed = True
        self._wake.set()
        return fut

    def decode(self, packet, out=None):
        return self._submit('decode', bytes(packet), out)

    def flush(self):
        return self._submit('flush')

    def reset(self, packet_index=None):
        return self._submit('reset', packet_index)

    def close(self):
        return self._submit('close')

    def make_buffer(self):
        h = self._h
        h.stress(1, 'stream.make_buffer')
        h.grind('stream.make_buffer')
        p = self._props
        bps = bytes_per_sample(p['sample_format'])
        buf = AudioBuffer()
        buf.data = []
        for _ in range(max(1, p['max_channels'])):
            buf.data.append(h.alloc_bytes(p['max_packet_samples'] * bps))
            self._charged += p['max_packet_samples'] * bps
        buf.capacity = p['max_packet_samples']
        buf.max_channels = max(1, p['max_channels'])
        buf.sample_format = p['sample_format']
        buf.bytes_per_sample = bps
        buf.sample_count = 0
        buf.sample_rate = p['sample_rate']
        buf.channels = p['channels']
        buf.channel_roles = list(p['channel_roles'])
        buf.format_changed = False
        buf.concealed = False
        buf.settled = p['settled']
        buf._owner = self
        return buf

    def _check_out(self, out):
        p = self._props
        if not isinstance(out, AudioBuffer):
            raise ArgumentError('out must be AudioBuffer from make_buffer()')
        if out.sample_format != p['sample_format'] or out.capacity < p['max_packet_samples'] \
                or out.max_channels < max(1, p['max_channels']):
            raise ArgumentError('out buffer does not fit this decoder')

    def _fail_all(self, fut, err):
        self._closed = True
        if not fut.cancelled():
            fut.set_exception(err)
        for _o, _a, f, _b in self._queue:
            if not f.cancelled():
                f.set_exception(err)
        self._queue.clear()

    async def _run(self):
        while True:
            if not self._queue:
                self._wake.clear()
                await self._wake.wait()
                continue
            op, args, fut, out = self._queue.pop(0)
            if fut.cancelled():
                if op == 'decode':
                    self._needs_reset = True          # пакет пропущен -- разрыв потока
                continue
            if op == 'decode' and self._needs_reset:
                fut.set_exception(NeedsResetError('a decode was cancelled before it ran: call reset()'))
                continue
            if op == 'reset':
                self._needs_reset = False
            h = self._h
            try:
                h.stress(1, 'stream.async.' + op)     # минимум за вызов -- у вызывающего
            except LimitExceededError as e:
                if not fut.cancelled():
                    fut.set_exception(e)
                continue
            snap = _being_snapshot(h)
            try:
                await self._send((op, args, snap))
                reply = await self._recv('stream.async.' + op)
            except (EOFError, OSError) as e:
                self._fail_all(fut, AudioError('decoder process died: %s' % type(e).__name__))
                await self._kill()
                return
            except (AudioError, SystemExit) as e:
                self._fail_all(fut, e)
                await self._kill()
                return
            ok, payload, delta, props = reply
            absorb_exc = None
            try:
                self._absorb(delta, 'stream.async.' + op)      # траты процесса -> существу вызывающего
            except LimitExceededError as e:
                absorb_exc = e
            if isinstance(props, dict):
                self._props = props
            if not ok or absorb_exc is not None:
                # паника процесса -- его исключение (с точным именем операции); иначе -- паника
                # существа вызывающего при списании трат процесса
                exc = _unpack_exc(payload) if not ok else absorb_exc
                if isinstance(exc, SystemExit):
                    self._fail_all(fut, exc)
                    await self._kill()
                    return
                if isinstance(exc, LimitExceededError) and op == 'decode':
                    self._needs_reset = True
                if not fut.cancelled():
                    fut.set_exception(exc)
            elif fut.cancelled():
                pass                                   # декодировано целиком, результат не нужен
            elif op in ('decode', 'flush'):
                try:
                    fut.set_result(self._deliver(payload, out))
                except AudioError as e:
                    fut.set_exception(e)
            else:
                fut.set_result(None)
            if op == 'close':
                if self._charged:
                    h.release(self._charged)
                    self._charged = 0
                await self._kill()
                return

    def _deliver(self, payload, out):
        try:
            chans, ns, rate, roles, fmt, fchg, conc, settled = payload
        except (TypeError, ValueError):
            raise AudioError('stream worker sent a malformed chunk') from None
        if out is None:
            tracks = [Track(bytearray(b), rate or 1, fmt, roles[c] if c < len(roles) else 'ch%d' % c)
                      for c, b in enumerate(chans)]
            ck = StreamChunk(tracks, ns, rate, roles if len(roles) == len(chans) else [t.channel_role for t in tracks],
                             fmt, fchg, conc)
            ck.settled = settled
            return ck
        if len(chans) > out.max_channels:
            raise ArgumentError('out buffer has fewer channels than the stream')
        for c, b in enumerate(chans):
            out.data[c][:len(b)] = b
        out.sample_count = ns
        out.sample_rate = rate
        out.channels = len(chans)
        out.channel_roles = list(roles)
        out.format_changed = fchg
        out.concealed = conc
        out.settled = settled
        return out

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        if not self._closed:
            await self.close()
        return False


class _AsyncOpen:
    """Результат open_stream_async: и awaitable, и async-контекст."""
    __slots__ = ('_dec',)

    def __init__(self, dec):
        self._dec = dec

    def __await__(self):
        return self._dec._start().__await__()

    async def __aenter__(self):
        await self._dec._start()
        return self._dec

    async def __aexit__(self, *a):
        if not self._dec._closed:
            await self._dec.close()
        return False


def open_stream_async(codec, config=None, *, state=None, limits=DEFAULT, on_error='raise',
                      process_memory_limit_mb=None):
    """Асинхронный потоковый декодер в отдельном процессе:
        dec = await open_stream_async('aac', asc, state=being)
        async with open_stream_async('aac', asc, state=being) as dec: ...
    Те же методы, свойства и результат (бит в бит), что у open_stream. Существо -- у вызывающего:
    траты процесса списываются с него до возврата каждого await. Процесс запускает дверь хоста
    (нет HostMethods.open_worker -- UnsupportedError при открытии). process_memory_limit_mb --
    необязательная стена ОС на адресное пространство процесса декода (RLIMIT_AS); недоступна на
    платформе -- UnsupportedError при открытии. По умолчанию стены нет."""
    _codec_or_raise(codec)
    if process_memory_limit_mb is not None and (isinstance(process_memory_limit_mb, bool)
                                                or not isinstance(process_memory_limit_mb, int)
                                                or process_memory_limit_mb <= 0):
        raise ArgumentError('process_memory_limit_mb must be a positive int or None')
    return _AsyncOpen(AsyncStreamDecoder(codec, config, state, limits, on_error, process_memory_limit_mb))
