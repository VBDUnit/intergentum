# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""gpu.process — процесс GPU (`АРХ_GPU_ОС.md` §4, этап O5).

Драйвер видеокарты живёт в ОТДЕЛЬНОМ процессе: его падение, зависание или сброс не роняют процесс
вызывающего — тот получает `GpuLostError` и уходит на свой программный путь.

  * Шов — интерфейс бэкенда (`buffer_create`, `draw`, `dispatch`, … — то, что `Device` зовёт у
    `impl`). `RemoteImpl` — тот же интерфейс, пересылающий вызовы в процесс GPU; `Device` и все
    проверки, учёт байтов и потолок двери остаются в процессе вызывающего, без копий (DRY).
  * Процесс — `python -c` с путём к пакету, НЕ `multiprocessing`: главный модуль вызывающего не
    перезапускается (скрипт без `if __name__ == "__main__"` не порождает процессы лавиной).
    Канал — stdin/stdout ребёнка кадрами (длина + pickle своих же сообщений); дескриптор 1 ребёнка
    сразу переводится на stderr, поэтому печать драйвера канал не портит.
  * Процесс живёт между заданиями (по одному на режим: видеокарта / программный). Скомпилированные
    программы — в его кэше по хешу описания шейдера: второе задание с теми же шейдерами их не
    собирает заново (`stats()["compiled"]`).
  * Ожидание ответа — с таймаутом (`gpu_limits()["timeout"]`, у программного — ×`SOFTWARE_TIMEOUT_K`)
    и проверкой живости каждые `_POLL` с: умер или завис → процесс убит, `GpuLostError`.
  * Программный режим (llvmpipe) берёт потоки из `LP_NUM_THREADS` окружения процесса GPU.

Файл ВНЕШНЕЙ СРЕДЫ (ТЗ_ЛИНТЕР п.4): процессы, потоки, `pickle` — как у пула рендера; запуск
процесса — временное исключение до двери процессов (как у `render/pool.py`).
"""
import atexit as _atexit
import hashlib as _hashlib
import os as _os
import pickle as _pickle
import queue as _queue
import struct as _struct
import subprocess as _subprocess
import sys as _sys
import threading as _threading

from ..core import errors as _errors
from ..core.errors import GpuLostError, MalformedError
from .device import SOFTWARE_K

#: период проверки живости процесса GPU при ожидании ответа, с
_POLL = 0.25
#: программное устройство медленнее — его таймаут во столько раз длиннее (`device.SOFTWARE_K`)
SOFTWARE_TIMEOUT_K = SOFTWARE_K
#: скомпилированных программ в кэше процесса GPU — не больше (старейшие отпускаются)
PROGRAM_CACHE = 64
#: кадр канала — не больше (потолок двери на ресурс и так меньше; защита от битого кадра)
_MAX_FRAME = 1 << 31
#: запуск процесса и открытие устройства — не дольше, с
_START_TIMEOUT = 60.0

_HDR = _struct.Struct("<Q")
#: методы бэкенда, пересылаемые в процесс GPU как есть (аргументы — простые значения и номера ресурсов)
_FORWARD = ("buffer_create", "buffer_write", "buffer_read", "texture_create", "texture_read", "texture_mips",
            "sampler_create", "draw", "dispatch", "barrier", "resolve", "copy_buffer", "copy_texture", "finish")


# ── кадры канала ─────────────────────────────────────────────────────────────
def _write_frame(f, obj):
    data = _pickle.dumps(obj, protocol=_pickle.HIGHEST_PROTOCOL)
    f.write(_HDR.pack(len(data)))
    f.write(data)
    f.flush()


def _read_exact(f, n):
    parts, got = [], 0
    while got < n:
        b = f.read(n - got)
        if not b:
            return None
        parts.append(b)
        got += len(b)
    return b"".join(parts)


def _read_frame(f):
    h = _read_exact(f, _HDR.size)
    if h is None:
        return None
    (n,) = _HDR.unpack(h)
    if n > _MAX_FRAME:
        raise MalformedError("GPU process: frame of %d bytes exceeds %d" % (n, _MAX_FRAME))
    data = _read_exact(f, n)
    return None if data is None else _pickle.loads(data)


# ── ребёнок: процесс GPU ─────────────────────────────────────────────────────
class _Child:
    """Состояние процесса GPU: одно устройство бэкенда, сессии (по одной на `Device` вызывающего)
    с их номерами ресурсов, кэш программ."""

    def __init__(self):
        self.impl = None
        self.sessions = {}              # sid → {номер: (вид, ресурс бэкенда)}
        self.next_id = 1
        self.programs = {}              # хеш описания → ресурс программы бэкенда (порядок — возраст)
        self.compiled = 0

    def open(self, platform, software):
        from .device import _backend, backend_name
        if software:
            _os.environ.setdefault("LP_NUM_THREADS", str(_os.cpu_count() or 1))
        mod = _backend(backend_name(platform))
        impl = None if mod is None else mod.open_device(platform, software)
        if impl is None:
            return None
        self.impl = impl
        return {"backend": impl.backend, "software": bool(impl.software), "caps": impl.caps,
                "convention": impl.convention}

    def _new(self, sid, kind, native):
        n = self.next_id
        self.next_id += 1
        self.sessions[sid][n] = (kind, native)
        return n

    def _h(self, sid, n):
        if n is None:
            return None
        got = self.sessions[sid].get(n)
        if got is None:
            raise MalformedError("GPU process: no resource %r in the session" % (n,))
        return got[1]

    def _binds(self, sid, b):
        out = dict(b)
        out["constants"] = self._h(sid, b["constants"])
        for k in ("buffer", "texture", "image", "sampler"):
            out[k] = [self._h(sid, n) for n in b[k]]
        return out

    def program(self, sid, blob):
        key = _hashlib.sha256(blob).digest()
        native = self.programs.pop(key, None)
        if native is None:
            native = self.impl.program_create(_pickle.loads(blob))
            self.compiled += 1
        self.programs[key] = native                       # свежий — в конец
        while len(self.programs) > PROGRAM_CACHE:
            old_key = next(iter(self.programs))
            if any(v == ("program", self.programs[old_key]) for s in self.sessions.values() for v in s.values()):
                break                                     # ещё в деле — кэш подождёт
            self.impl.release(self.programs.pop(old_key))
        return self._new(sid, "program", native)

    def call(self, sid, name, args):
        h = lambda n: self._h(sid, n)
        impl = self.impl
        if name == "buffer_create":
            return self._new(sid, "res", impl.buffer_create(*args))
        if name == "texture_create":
            return self._new(sid, "res", impl.texture_create(*args))
        if name == "sampler_create":
            return self._new(sid, "res", impl.sampler_create(*args))
        if name in ("buffer_write", "buffer_read", "texture_read", "texture_mips"):
            return getattr(impl, name)(h(args[0]), *args[1:])
        if name == "draw":
            prog, colors, depth, count, instances, index, b = args[:7]
            return impl.draw(h(prog), [(h(c), f) for c, f in colors], h(depth), count, instances, h(index),
                             self._binds(sid, b), *args[7:])
        if name == "dispatch":
            prog, groups, base, b = args
            return impl.dispatch(h(prog), groups, base, self._binds(sid, b))
        if name in ("resolve", "copy_buffer", "copy_texture"):
            return getattr(impl, name)(h(args[0]), h(args[1]), *args[2:])
        if name in ("barrier", "finish"):
            return getattr(impl, name)()
        if name == "release":
            got = self.sessions[sid].pop(args[0], None)
            if got is not None and got[0] == "res":
                impl.release(got[1])                      # программа остаётся в кэше
            return None
        raise MalformedError("GPU process: no method %r" % (name,))

    def session_close(self, sid):
        for kind, native in self.sessions.pop(sid, {}).values():
            if kind == "res":
                self.impl.release(native)
        if self.impl is not None:
            self.impl.finish()

    def handle(self, msg):
        op = msg[0]
        if op == "open":
            return self.open(*msg[1:])
        if self.impl is None:
            raise MalformedError("GPU process: the device is not open")
        if op == "session":
            sid = self.next_id
            self.next_id += 1
            self.sessions[sid] = {}
            return sid
        if op == "call":
            return self.call(msg[1], msg[2], msg[3])
        if op == "program":
            return self.program(msg[1], msg[2])
        if op == "session_close":
            return self.session_close(msg[1])
        if op == "stats":
            return {"compiled": self.compiled, "programs": len(self.programs), "sessions": len(self.sessions),
                    "pid": _os.getpid()}
        raise MalformedError("GPU process: no operation %r" % (op,))

    def close(self):
        for sid in list(self.sessions):
            self.session_close(sid)
        for native in self.programs.values():
            self.impl.release(native)
        self.programs.clear()
        if self.impl is not None:
            self.impl.close()
            self.impl = None


def _child_main():
    """Точка входа процесса GPU: канал — копия дескриптора 1; сам дескриптор 1 — на stderr."""
    out = _os.fdopen(_os.dup(1), "wb")
    _os.dup2(2, 1)
    _sys.stdout = _sys.stderr
    inp = _os.fdopen(_os.dup(0), "rb")
    child = _Child()
    try:
        while True:
            msg = _read_frame(inp)
            if msg is None or msg[0] == "exit":
                break
            try:
                _write_frame(out, ("ok", child.handle(msg)))
            except Exception as e:          # noqa: BLE001 — уходит вызывающему тем же классом
                _write_frame(out, ("err", type(e).__name__, str(e)))
    finally:
        try:
            child.close()
        finally:
            out.close()


# ── родитель ─────────────────────────────────────────────────────────────────
class _Proc:
    """Живой процесс GPU одного режима (видеокарта | программный)."""

    def __init__(self, software, timeout):
        root = _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
        code = "import sys; sys.path.insert(0, %r); from micro3d.gpu.process import _child_main; _child_main()" % root
        self.software = software
        self.timeout = float(timeout) * (SOFTWARE_TIMEOUT_K if software else 1)
        self.p = _subprocess.Popen([_sys.executable, "-c", code], stdin=_subprocess.PIPE, stdout=_subprocess.PIPE,
                                   stderr=None, bufsize=0)
        self.lock = _threading.Lock()
        self.inbox = _queue.Queue()
        self.dead = None
        t = _threading.Thread(target=self._reader, name="micro3d-gpu-reader", daemon=True)
        t.start()

    def _reader(self):
        try:
            while True:
                msg = _read_frame(self.p.stdout)
                self.inbox.put(msg)
                if msg is None:
                    return
        except Exception as e:              # noqa: BLE001 — битый кадр = потеря процесса
            self.inbox.put(("lost", str(e)))
        finally:
            try:
                self.p.stdout.close()           # канал отпущен вместе с процессом (без утечки дескриптора)
            except OSError:
                pass

    @property
    def pid(self):
        return self.p.pid

    def alive(self):
        return self.dead is None and self.p.poll() is None

    def _lose(self, why):
        self.dead = why
        try:
            self.p.kill()
        except OSError:
            pass
        try:
            self.p.stdin.close()
        except OSError:
            pass
        _forget(self)
        raise GpuLostError("GPU process lost: %s" % why)

    def request(self, msg, timeout=None):
        if self.dead is not None:
            raise GpuLostError("GPU process lost: %s" % self.dead)
        limit = self.timeout if timeout is None else timeout
        with self.lock:
            try:
                _write_frame(self.p.stdin, msg)
            except (OSError, ValueError) as e:
                self._lose("channel closed (%s)" % e)
            # срок — числом пустых ожиданий по _POLL с, без часов (часы — только дверью, К12)
            polls = int(limit / _POLL + 0.999)
            while True:
                try:
                    got = self.inbox.get(timeout=_POLL)
                    break
                except _queue.Empty:
                    if self.p.poll() is not None:
                        self._lose("the process exited with code %s" % self.p.returncode)
                    polls -= 1
                    if polls <= 0:
                        self._lose("no answer for %.1f s (timeout)" % limit)
        if got is None:
            self._lose("the process exited with code %s" % self.p.wait())
        if got[0] == "lost":
            self._lose(got[1])
        if got[0] == "ok":
            return got[1]
        cls = getattr(_errors, got[1], None)
        if isinstance(cls, type) and issubclass(cls, _errors.Micro3DError):
            raise cls(got[2])
        raise GpuLostError("GPU process: %s: %s" % (got[1], got[2]))

    def stop(self):
        if self.dead is None:
            self.dead = "stopped"
            try:
                _write_frame(self.p.stdin, ("exit",))
                self.p.stdin.close()
                self.p.wait(timeout=5)
            except (OSError, ValueError, _subprocess.TimeoutExpired):
                self.p.kill()
                self.p.wait()
        _forget(self)


_LIVE = {}                                  # программный? → _Proc (процесс живёт между заданиями)
_NONE = set()                               # режимы, где устройства нет (процесс не запускаем снова)
_REG = _threading.Lock()


def _forget(proc):
    with _REG:
        if _LIVE.get(proc.software) is proc:
            del _LIVE[proc.software]


def _proc_for(platform, software, timeout):
    """Процесс режима — живой из реестра или новый с открытым устройством; None — устройства нет."""
    with _REG:
        if software in _NONE:
            return None, None
        proc = _LIVE.get(software)
    if proc is not None and proc.alive():
        return proc, proc.info
    proc = _Proc(software, timeout)
    try:
        info = proc.request(("open", platform, software), timeout=_START_TIMEOUT * (SOFTWARE_TIMEOUT_K if software else 1))
    except GpuLostError:
        return None, None
    if info is None:
        proc.stop()
        with _REG:
            _NONE.add(software)
        return None, None
    proc.info = info
    with _REG:
        _LIVE[software] = proc
    return proc, info


def shutdown():
    """Остановить все процессы GPU (при выходе — сам, через atexit)."""
    with _REG:
        procs = list(_LIVE.values())
    for p in procs:
        p.stop()


_atexit.register(shutdown)


class RemoteImpl:
    """Бэкенд для `Device`, живущий в процессе GPU: тот же интерфейс, ресурсы — номерами сессии."""

    def __init__(self, proc, info):
        self._proc = proc
        self.backend = info["backend"]
        self.software = info["software"]
        self.caps = info["caps"]
        self.convention = info["convention"]
        self._sid = proc.request(("session",))

    @property
    def pid(self):
        """Номер процесса GPU (гейты живучести)."""
        return self._proc.pid

    def stats(self):
        """Сведения процесса GPU: собрано программ за жизнь, в кэше, сессий."""
        return self._proc.request(("stats",))

    def program_create(self, shader):
        return self._proc.request(("program", self._sid, _pickle.dumps(shader, protocol=_pickle.HIGHEST_PROTOCOL)))

    def release(self, h):
        """Отпустить ресурс. Процесс GPU потерян — отпускать нечего: его ресурсы ушли вместе с ним
        (закрытие потерянного устройства не бросает — как у бэкендов при сбросе драйвера)."""
        if self._sid is not None and self._proc.alive():
            self._proc.request(("call", self._sid, "release", (h,)))

    def close(self):
        sid, self._sid = self._sid, None
        if sid is not None and self._proc.alive():
            self._proc.request(("session_close", sid))


def _forwarder(name):
    def call(self, *args):
        return self._proc.request(("call", self._sid, name, args))
    call.__name__ = name
    call.__doc__ = "Forwards `%s` to the GPU process." % name
    return call


for _name in _FORWARD:
    setattr(RemoteImpl, _name, _forwarder(_name))
del _name


def open_remote(platform, software, timeout):
    """`RemoteImpl` в процессе GPU режима `software` или None (устройства такого нет)."""
    proc, info = _proc_for(platform, software, timeout)
    if proc is None:
        return None
    try:
        return RemoteImpl(proc, info)
    except GpuLostError:
        return None
