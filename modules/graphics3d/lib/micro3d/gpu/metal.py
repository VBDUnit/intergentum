# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""gpu.metal — бэкенд Metal для macOS (`АРХ_GPU_ОС.md` §2.3).

Только системное: `libobjc` (рантайм Objective-C: `objc_getClass`, `sel_registerName`,
`objc_msgSend` с точной сигнатурой на каждый вызов) и `Metal.framework`. Программного Metal нет:
`software=True` — всегда None. Файл ВНЕШНЕЙ СРЕДЫ: `ctypes` — только здесь и в соседних бэкендах.
"""
import ctypes as _C
import platform as _platform

from ..core.errors import GpuLostError, GpuExecutionError
from .shader import SLOT_INTERNAL, generate

OS = "darwin"
BACKEND = "metal"
CONVENTION = {"clip_z": (0, 1), "origin": "top"}

_rt = [None]                      # (objc, metal, адрес objc_msgSend, адрес objc_msgSend_stret | None); False — нет


class MTLSize(_C.Structure):
    _fields_ = [("width", _C.c_size_t), ("height", _C.c_size_t), ("depth", _C.c_size_t)]


class MTLOrigin(_C.Structure):
    _fields_ = [("x", _C.c_size_t), ("y", _C.c_size_t), ("z", _C.c_size_t)]


class MTLClearColor(_C.Structure):
    _fields_ = [("red", _C.c_double), ("green", _C.c_double), ("blue", _C.c_double), ("alpha", _C.c_double)]


#: формат слоя → (MTLPixelFormat, байт на пиксель)
_FMT = {"rgba8": (70, 4), "rgba8_srgb": (71, 4), "rgba16f": (115, 8), "rgba32f": (125, 16), "r32ui": (53, 4),
        "r32f": (55, 4), "depth32f": (252, 4)}
_V = _C.c_void_p
_SZ = _C.c_size_t


class _Res:
    """Ресурс Metal: объекты, которыми владеем (+1), отпускаются вместе."""
    __slots__ = ("what", "obj", "fmt", "w", "h", "size", "shader", "lib", "fns", "pso", "pipes")

    def __init__(self, what, obj, **kw):
        self.what, self.obj = what, obj
        for k in self.__slots__[2:]:
            setattr(self, k, kw.get(k))

    def owned(self):
        out = [self.obj, self.lib, self.pso] + list(self.fns or ()) + list((self.pipes or {}).values())
        return [o for o in out if o]


def _runtime():
    if _rt[0] is None:
        try:
            objc = _C.CDLL("/usr/lib/libobjc.A.dylib")
            _C.CDLL("/System/Library/Frameworks/Foundation.framework/Foundation")
            metal = _C.CDLL("/System/Library/Frameworks/Metal.framework/Metal")
        except OSError:
            _rt[0] = False
            return None
        objc.objc_getClass.restype = _C.c_void_p
        objc.objc_getClass.argtypes = [_C.c_char_p]
        objc.sel_registerName.restype = _C.c_void_p
        objc.sel_registerName.argtypes = [_C.c_char_p]
        objc.objc_autoreleasePoolPush.restype = _C.c_void_p
        objc.objc_autoreleasePoolPop.argtypes = [_C.c_void_p]
        metal.MTLCreateSystemDefaultDevice.restype = _C.c_void_p
        send = _C.cast(objc.objc_msgSend, _C.c_void_p).value
        # структуры больше 16 байт на x86_64 возвращаются через objc_msgSend_stret; на arm64 — тем же objc_msgSend
        stret = _C.cast(objc.objc_msgSend_stret, _C.c_void_p).value if _platform.machine() == "x86_64" else None
        _rt[0] = (objc, metal, send, stret)
    return _rt[0] or None


def msg(obj, sel, restype=_C.c_void_p, argtypes=(), *args):
    """[obj sel:args…] — objc_msgSend с точной сигнатурой (на arm64 он не вариадичен)."""
    objc, _metal, send, stret = _runtime()
    if stret is not None and isinstance(restype, type) and issubclass(restype, _C.Structure) and _C.sizeof(restype) > 16:
        send = stret
    f = _C.CFUNCTYPE(restype, _C.c_void_p, _C.c_void_p, *argtypes)(send)
    return f(obj, objc.sel_registerName(sel), *args)


def _runtime_cls(name):
    return _runtime()[0].objc_getClass(name)


def _nsstr(b):
    return msg(_runtime_cls(b"NSString"), b"stringWithUTF8String:", _C.c_void_p, (_C.c_char_p,), b)


def _text(ns):
    return msg(ns, b"UTF8String", _C.c_char_p).decode("utf-8", "replace") if ns else ""


class _Device:
    backend = BACKEND
    convention = CONVENTION
    software = False

    def __init__(self, dev):
        self._dev = dev
        self.caps = {}
        self._queue = None
        self._last = None
        self._states = {}

    def _probe(self):
        grp = msg(self._dev, b"maxThreadsPerThreadgroup", MTLSize)
        threads = min(1024, grp.width)                     # группа потоков всего не больше 1024 (Metal)
        shared = msg(self._dev, b"maxThreadgroupMemoryLength", _C.c_size_t)
        samples = 1
        for n in (8, 4, 2):
            if msg(self._dev, b"supportsTextureSampleCount:", _C.c_bool, (_C.c_size_t,), n):
                samples = n
                break
        self.caps = {"name": _text(msg(self._dev, b"name")), "version": "Metal",
                     "max_texture": 16384, "max_samples": samples, "float_targets": True, "int_targets": True,
                     # число групп сетки у Metal не ограничено в этих пределах; 65535 — общий для бэкендов низ
                     "compute": {"max_group": (grp.width, grp.height, grp.depth), "max_group_threads": threads,
                                 "shared_bytes": int(shared), "max_groups": (65535, 65535, 65535)}}

    # ── ресурсы и команды (АРХ §2.2) ─────────────────────────────────────────
    def _pool(self):
        objc = _runtime()[0]
        return objc, objc.objc_autoreleasePoolPush()

    def _cb(self):
        if self._queue is None:
            self._queue = msg(self._dev, b"newCommandQueue")
        return msg(self._queue, b"commandBuffer")

    def _commit(self, cb):
        msg(cb, b"commit", None)
        msg(cb, b"retain", None)
        if self._last:
            msg(self._last, b"release", None)
        self._last = cb

    def finish(self):
        cb = self._last
        if not cb:
            return
        msg(cb, b"waitUntilCompleted", None)
        st = msg(cb, b"status", _SZ)
        if st == 5:                                                            # MTLCommandBufferStatusError
            err = msg(cb, b"error")
            raise GpuLostError("gpu.metal: command buffer with an error: %s" % (
                _text(msg(err, b"localizedDescription")) if err else "?"))

    def _err(self, e):
        return _text(msg(e, b"localizedDescription")) if e.value else "?"

    def buffer_create(self, size, kind, stride, data):
        objc, pool = self._pool()
        try:
            b = msg(self._dev, b"newBufferWithLength:options:", _V, (_SZ, _SZ), size, 0)     # Shared
            if not b:
                raise GpuExecutionError("gpu.metal: buffer of %d bytes not created" % size)
            p = msg(b, b"contents")
            if data is not None:
                _C.memmove(p, data, size)
            else:
                _C.memset(p, 0, size)
            return _Res("buffer", b, size=size)
        finally:
            objc.objc_autoreleasePoolPop(pool)

    def buffer_write(self, h, data, offset):
        self.finish()
        _C.memmove(msg(h.obj, b"contents") + offset, data, len(data))

    def buffer_read(self, h, size):
        self.finish()
        return _C.string_at(msg(h.obj, b"contents"), size)

    def texture_create(self, fmt, w, hh, levels, samples, target, storage, data):
        objc, pool = self._pool()
        try:
            pf, bpp = _FMT[fmt]
            td = msg(_runtime_cls(b"MTLTextureDescriptor"), b"texture2DDescriptorWithPixelFormat:width:height:mipmapped:",
                     _V, (_SZ, _SZ, _SZ, _C.c_bool), pf, w, hh, levels > 1)
            if samples > 1:
                msg(td, b"setTextureType:", None, (_SZ,), 4)                  # 2DMultisample
                msg(td, b"setSampleCount:", None, (_SZ,), samples)
            usage = (0x1 if samples == 1 else 0) | (0x2 if storage else 0) | (0x4 if (target or fmt == "depth32f" or levels > 1) else 0)
            msg(td, b"setUsage:", None, (_SZ,), usage)
            msg(td, b"setStorageMode:", None, (_SZ,), 2)                      # Private
            t = msg(self._dev, b"newTextureWithDescriptor:", _V, (_V,), td)
            if not t:
                raise GpuExecutionError("gpu.metal: texture %s %d×%d not created" % (fmt, w, hh))
            r = _Res("texture", t, fmt=fmt, w=w, h=hh)
            if data is not None:
                st = msg(self._dev, b"newBufferWithLength:options:", _V, (_SZ, _SZ), len(data), 0)
                _C.memmove(msg(st, b"contents"), data, len(data))
                cb = self._cb()
                bl = msg(cb, b"blitCommandEncoder")
                msg(bl, b"copyFromBuffer:sourceOffset:sourceBytesPerRow:sourceBytesPerImage:sourceSize:toTexture:"
                        b"destinationSlice:destinationLevel:destinationOrigin:", None,
                    (_V, _SZ, _SZ, _SZ, MTLSize, _V, _SZ, _SZ, MTLOrigin),
                    st, 0, w * bpp, w * hh * bpp, MTLSize(w, hh, 1), t, 0, 0, MTLOrigin(0, 0, 0))
                msg(bl, b"endEncoding", None)
                self._commit(cb)
                self.finish()
                msg(st, b"release", None)
            return r
        finally:
            objc.objc_autoreleasePoolPop(pool)

    def texture_read(self, h, fmt, w, hh):
        objc, pool = self._pool()
        try:
            bpp = _FMT[fmt][1]
            st = msg(self._dev, b"newBufferWithLength:options:", _V, (_SZ, _SZ), w * hh * bpp, 0)
            cb = self._cb()
            bl = msg(cb, b"blitCommandEncoder")
            msg(bl, b"copyFromTexture:sourceSlice:sourceLevel:sourceOrigin:sourceSize:toBuffer:destinationOffset:"
                    b"destinationBytesPerRow:destinationBytesPerImage:", None,
                (_V, _SZ, _SZ, MTLOrigin, MTLSize, _V, _SZ, _SZ, _SZ),
                h.obj, 0, 0, MTLOrigin(0, 0, 0), MTLSize(w, hh, 1), st, 0, w * bpp, w * hh * bpp)
            msg(bl, b"endEncoding", None)
            self._commit(cb)
            self.finish()
            out = _C.string_at(msg(st, b"contents"), w * hh * bpp)                  # Metal: строка 0 — верх
            msg(st, b"release", None)
            return out
        finally:
            objc.objc_autoreleasePoolPop(pool)

    def texture_mips(self, h):
        objc, pool = self._pool()
        try:
            cb = self._cb()
            bl = msg(cb, b"blitCommandEncoder")
            msg(bl, b"generateMipmapsForTexture:", None, (_V,), h.obj)
            msg(bl, b"endEncoding", None)
            self._commit(cb)
        finally:
            objc.objc_autoreleasePoolPop(pool)

    def sampler_create(self, filt, address, mips):
        objc, pool = self._pool()
        try:
            d = msg(msg(_runtime_cls(b"MTLSamplerDescriptor"), b"alloc"), b"init")
            f = 1 if filt == "linear" else 0
            msg(d, b"setMinFilter:", None, (_SZ,), f)
            msg(d, b"setMagFilter:", None, (_SZ,), f)
            msg(d, b"setMipFilter:", None, (_SZ,), (2 if filt == "linear" else 1) if mips else 0)
            a = 2 if address == "repeat" else 0
            msg(d, b"setSAddressMode:", None, (_SZ,), a)
            msg(d, b"setTAddressMode:", None, (_SZ,), a)
            s = msg(self._dev, b"newSamplerStateWithDescriptor:", _V, (_V,), d)
            msg(d, b"release", None)
            return _Res("sampler", s)
        finally:
            objc.objc_autoreleasePoolPop(pool)

    def program_create(self, shader):
        objc, pool = self._pool()
        try:
            src = generate(shader, "msl")
            text = src["cs"] if shader.kind == "compute" else src["msl"]
            err = _V()
            lib = msg(self._dev, b"newLibraryWithSource:options:error:", _V, (_V, _V, _C.POINTER(_V)),
                      _nsstr(text.encode("utf-8")), None, _C.byref(err))
            if not lib:
                raise GpuExecutionError("gpu.metal: shader %s did not compile: %s" % (shader.name, self._err(err)))
            names = (b"cs_main",) if shader.kind == "compute" else (b"vs_main", b"fs_main")
            fns = [msg(lib, b"newFunctionWithName:", _V, (_V,), _nsstr(n)) for n in names]
            r = _Res("program", None, shader=shader, lib=lib, fns=fns, pipes={})
            if shader.kind == "compute":
                err = _V()
                r.pso = msg(self._dev, b"newComputePipelineStateWithFunction:error:", _V, (_V, _C.POINTER(_V)),
                            fns[0], _C.byref(err))
                if not r.pso:
                    raise GpuExecutionError("gpu.metal: pipeline %s: %s" % (shader.name, self._err(err)))
                g = shader.group
                mx = msg(r.pso, b"maxTotalThreadsPerThreadgroup", _SZ)
                if g[0] * g[1] * g[2] > mx:
                    raise GpuExecutionError("gpu.metal: %s — group %s exceeds %d threads of this pipeline" % (
                        shader.name, g, mx))
            return r
        finally:
            objc.objc_autoreleasePoolPop(pool)

    def _pipeline(self, prog, fmts, depth, samples, blend):
        key = (tuple(fmts), depth, samples, blend)
        p = prog.pipes.get(key)
        if p:
            return p
        d = msg(msg(_runtime_cls(b"MTLRenderPipelineDescriptor"), b"alloc"), b"init")
        msg(d, b"setVertexFunction:", None, (_V,), prog.fns[0])
        msg(d, b"setFragmentFunction:", None, (_V,), prog.fns[1])
        cas = msg(d, b"colorAttachments")
        for i, f in enumerate(fmts):
            ca = msg(cas, b"objectAtIndexedSubscript:", _V, (_SZ,), i)
            msg(ca, b"setPixelFormat:", None, (_SZ,), _FMT[f][0])
            if blend:
                src, dst = (4, 5) if blend == "alpha" else (1, 1)
                msg(ca, b"setBlendingEnabled:", None, (_C.c_bool,), True)
                msg(ca, b"setSourceRGBBlendFactor:", None, (_SZ,), src)
                msg(ca, b"setDestinationRGBBlendFactor:", None, (_SZ,), dst)
                msg(ca, b"setSourceAlphaBlendFactor:", None, (_SZ,), 1)
                msg(ca, b"setDestinationAlphaBlendFactor:", None, (_SZ,), 5 if blend == "alpha" else 1)
        if depth:
            msg(d, b"setDepthAttachmentPixelFormat:", None, (_SZ,), _FMT["depth32f"][0])
        msg(d, b"setSampleCount:", None, (_SZ,), samples)
        err = _V()
        p = msg(self._dev, b"newRenderPipelineStateWithDescriptor:error:", _V, (_V, _C.POINTER(_V)), d, _C.byref(err))
        msg(d, b"release", None)
        if not p:
            raise GpuExecutionError("gpu.metal: raster pipeline %s: %s" % (prog.shader.name, self._err(err)))
        prog.pipes[key] = p
        return p

    def _depth_state(self, test, write):
        key = (test, write)
        st = self._states.get(key)
        if st is None:
            d = msg(msg(_runtime_cls(b"MTLDepthStencilDescriptor"), b"alloc"), b"init")
            msg(d, b"setDepthCompareFunction:", None, (_SZ,), 3 if test else 7)  # LessEqual | Always
            msg(d, b"setDepthWriteEnabled:", None, (_C.c_bool,), bool(write))
            st = self._states[key] = msg(self._dev, b"newDepthStencilStateWithDescriptor:", _V, (_V,), d)
            msg(d, b"release", None)
        return st

    def draw(self, prog, colors, depth, count, instances, index, b, clear, clear_depth, depth_test, depth_write,
             blend, cull, w, h):
        objc, pool = self._pool()
        try:
            samples = 1
            pd = msg(_runtime_cls(b"MTLRenderPassDescriptor"), b"renderPassDescriptor")
            cas = msg(pd, b"colorAttachments")
            for i, (t, f) in enumerate(colors):
                ca = msg(cas, b"objectAtIndexedSubscript:", _V, (_SZ,), i)
                msg(ca, b"setTexture:", None, (_V,), t.obj)
                msg(ca, b"setLoadAction:", None, (_SZ,), 2 if clear is not None else 1)
                msg(ca, b"setStoreAction:", None, (_SZ,), 1)
                if clear is not None:
                    msg(ca, b"setClearColor:", None, (MTLClearColor,), MTLClearColor(*clear[i]))
                samples = msg(t.obj, b"sampleCount", _SZ)
            if depth is not None:
                da = msg(pd, b"depthAttachment")
                msg(da, b"setTexture:", None, (_V,), depth.obj)
                msg(da, b"setLoadAction:", None, (_SZ,), 2 if clear_depth is not None else 1)
                msg(da, b"setStoreAction:", None, (_SZ,), 1)
                if clear_depth is not None:
                    msg(da, b"setClearDepth:", None, (_C.c_double,), float(clear_depth))
            pso = self._pipeline(prog, [f for _t, f in colors], depth is not None, samples, blend)
            cb = self._cb()
            enc = msg(cb, b"renderCommandEncoderWithDescriptor:", _V, (_V,), pd)
            msg(enc, b"setRenderPipelineState:", None, (_V,), pso)
            msg(enc, b"setDepthStencilState:", None, (_V,), self._depth_state(depth_test, depth_write))
            msg(enc, b"setCullMode:", None, (_SZ,), {"none": 0, "front": 1, "back": 2}[cull])
            # лицо — против часовой в NDC (АРХ §2.4); Metal судит обход в осях с y вверх — CounterClockwise
            # (замер на Mac 06.11: с Clockwise отсечение выходило зеркальным)
            msg(enc, b"setFrontFacingWinding:", None, (_SZ,), 1)
            for stage in (b"Vertex", b"Fragment"):
                if b["constants"] is not None:
                    msg(enc, b"set" + stage + b"Buffer:offset:atIndex:", None, (_V, _SZ, _SZ), b["constants"].obj, 0, 0)
                for i, x in enumerate(b["buffer"]):
                    msg(enc, b"set" + stage + b"Buffer:offset:atIndex:", None, (_V, _SZ, _SZ), x.obj, 0, i + 1)
                for i, x in enumerate(b["texture"]):
                    msg(enc, b"set" + stage + b"Texture:atIndex:", None, (_V, _SZ), x.obj, i)
                for i, x in enumerate(b["sampler"]):
                    msg(enc, b"set" + stage + b"SamplerState:atIndex:", None, (_V, _SZ), x.obj, i)
            if count:
                if index is not None:
                    msg(enc, b"drawIndexedPrimitives:indexCount:indexType:indexBuffer:indexBufferOffset:instanceCount:",
                        None, (_SZ, _SZ, _SZ, _V, _SZ, _SZ), 3, count, 1, index.obj, 0, instances)
                else:
                    msg(enc, b"drawPrimitives:vertexStart:vertexCount:instanceCount:", None, (_SZ, _SZ, _SZ, _SZ),
                        3, 0, count, instances)
            msg(enc, b"endEncoding", None)
            self._commit(cb)
        finally:
            objc.objc_autoreleasePoolPop(pool)

    def dispatch(self, prog, groups, base, b):
        objc, pool = self._pool()
        try:
            cb = self._cb()
            enc = msg(cb, b"computeCommandEncoder")
            msg(enc, b"setComputePipelineState:", None, (_V,), prog.pso)
            bb = (_C.c_uint * 4)(base[0], base[1], base[2], 0)
            msg(enc, b"setBytes:length:atIndex:", None, (_V, _SZ, _SZ), _C.cast(bb, _V), 16, SLOT_INTERNAL["msl"])
            if b["constants"] is not None:
                msg(enc, b"setBuffer:offset:atIndex:", None, (_V, _SZ, _SZ), b["constants"].obj, 0, 0)
            for i, x in enumerate(b["buffer"]):
                msg(enc, b"setBuffer:offset:atIndex:", None, (_V, _SZ, _SZ), x.obj, 0, i + 1)
            nt = len(b["texture"])
            for i, x in enumerate(b["texture"]):
                msg(enc, b"setTexture:atIndex:", None, (_V, _SZ), x.obj, i)
            for i, x in enumerate(b["image"]):
                msg(enc, b"setTexture:atIndex:", None, (_V, _SZ), x.obj, nt + i)
            for i, x in enumerate(b["sampler"]):
                msg(enc, b"setSamplerState:atIndex:", None, (_V, _SZ), x.obj, i)
            g = prog.shader.group
            msg(enc, b"dispatchThreadgroups:threadsPerThreadgroup:", None, (MTLSize, MTLSize),
                MTLSize(*groups), MTLSize(*g))
            msg(enc, b"endEncoding", None)
            self._commit(cb)
        finally:
            objc.objc_autoreleasePoolPop(pool)

    def barrier(self):
        pass                                                                   # проходы одного буфера упорядочены, следит Metal

    def resolve(self, src, dst, fmt, w, h):
        objc, pool = self._pool()
        try:
            pd = msg(_runtime_cls(b"MTLRenderPassDescriptor"), b"renderPassDescriptor")
            ca = msg(msg(pd, b"colorAttachments"), b"objectAtIndexedSubscript:", _V, (_SZ,), 0)
            msg(ca, b"setTexture:", None, (_V,), src.obj)
            msg(ca, b"setLoadAction:", None, (_SZ,), 1)                       # Load
            msg(ca, b"setStoreAction:", None, (_SZ,), 2)                      # MultisampleResolve
            msg(ca, b"setResolveTexture:", None, (_V,), dst.obj)
            cb = self._cb()
            enc = msg(cb, b"renderCommandEncoderWithDescriptor:", _V, (_V,), pd)
            msg(enc, b"endEncoding", None)
            self._commit(cb)
        finally:
            objc.objc_autoreleasePoolPop(pool)

    def _blit(self, sel, argt, *args):
        objc, pool = self._pool()
        try:
            cb = self._cb()
            bl = msg(cb, b"blitCommandEncoder")
            msg(bl, sel, None, argt, *args)
            msg(bl, b"endEncoding", None)
            self._commit(cb)
        finally:
            objc.objc_autoreleasePoolPop(pool)

    def copy_buffer(self, src, dst, size):
        self._blit(b"copyFromBuffer:sourceOffset:toBuffer:destinationOffset:size:", (_V, _SZ, _V, _SZ, _SZ),
                   src.obj, 0, dst.obj, 0, size)

    def copy_texture(self, src, dst, fmt, w, h):
        self._blit(b"copyFromTexture:toTexture:", (_V, _V), src.obj, dst.obj)

    def release(self, h):
        if self._dev is None:
            return
        for o in h.owned():
            msg(o, b"release", None)

    def close(self):
        if self._dev is None:
            return
        try:
            self.finish()
        finally:
            if self._last:
                msg(self._last, b"release", None)
                self._last = None
            for st in self._states.values():
                msg(st, b"release", None)
            self._states = {}
            if self._queue:
                msg(self._queue, b"release", None)
                self._queue = None
            dev, self._dev = self._dev, None
            msg(dev, b"release", None)


def open_device(platform, software):
    """Устройство Metal по умолчанию. `software` — None всегда (программного Metal нет)."""
    if platform != OS:
        raise GpuExecutionError("gpu.metal: a macOS backend, the door platform is %s" % (platform,))
    if software:
        return None
    rt = _runtime()
    if rt is None:
        return None
    objc, metal = rt[0], rt[1]
    pool = objc.objc_autoreleasePoolPush()
    try:
        dev = metal.MTLCreateSystemDefaultDevice()          # «Create» — объект наш (+1), отпускаем в close
        if not dev:
            return None
        d = _Device(dev)
        try:
            d._probe()
        except BaseException:
            d.close()
            raise
        return d
    finally:
        objc.objc_autoreleasePoolPop(pool)
