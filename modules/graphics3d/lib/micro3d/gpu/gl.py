# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""gpu.gl — бэкенд OpenGL 4.3 core для Linux через EGL без экрана (`АРХ_GPU_ОС.md` §2.3).

Только системные библиотеки: `libEGL.so.1` (Mesa или драйвер), функции GL — `eglGetProcAddress`.
Выбор устройства — перечислением устройств EGL (`EGL_EXT_device_enumeration`): программное устройство
Mesa помечено `EGL_MESA_device_software` (llvmpipe), остальные — видеокарты. Без перечисления —
дисплей без экрана (`EGL_MESA_platform_surfaceless`) или дисплей по умолчанию, программный ли он —
по строке исполнителя. Файл ВНЕШНЕЙ СРЕДЫ: `ctypes` — только здесь и в соседних бэкендах.
"""
import ctypes as _C

from ..core.errors import GpuExecutionError
from .shader import SLOT_INTERNAL, generate

OS = "linux"
BACKEND = "gl"
CONVENTION = {"clip_z": (0, 1), "origin": "top"}     # приведено генератором (АРХ §2.4)

_EGL_EXTENSIONS = 0x3055
_EGL_PLATFORM_DEVICE = 0x313F
_EGL_PLATFORM_SURFACELESS = 0x31DD
_EGL_OPENGL_API = 0x30A2
_SOFT_NAMES = ("llvmpipe", "softpipe", "swrast", "software")

_COPY_READ, _COPY_WRITE, _UNIFORM, _SSBO = 0x8F36, 0x8F37, 0x8A11, 0x90D2
_TEX2D, _TEX2D_MS, _FB = 0x0DE1, 0x9100, 0x8D40
#: формат слоя → (внутренний, формат, тип) GL
_FMT = {"rgba8": (0x8058, 0x1908, 0x1401), "rgba8_srgb": (0x8C43, 0x1908, 0x1401), "rgba16f": (0x881A, 0x1908, 0x140B),
        "rgba32f": (0x8814, 0x1908, 0x1406), "r32ui": (0x8236, 0x8D94, 0x1405), "r32f": (0x822E, 0x1903, 0x1406),
        "depth32f": (0x8CAC, 0x1902, 0x1406)}
_BPP = {"rgba8": 4, "rgba8_srgb": 4, "rgba16f": 8, "rgba32f": 16, "r32ui": 4, "r32f": 4, "depth32f": 4}
_BPP_KIND = {"rgba8": "float", "rgba8_srgb": "float", "rgba16f": "float", "rgba32f": "float", "r32ui": "uint",
             "r32f": "float", "depth32f": "depth"}
_u, _i, _p, _f, _s = _C.c_uint, _C.c_int, _C.c_void_p, _C.c_float, _C.c_ssize_t
_up = _C.POINTER(_C.c_uint)
#: прототипы функций GL: имя → (тип результата, типы аргументов)
_PROTO = {
    "glGetError": (_u, ()), "glGenVertexArrays": (None, (_i, _up)), "glBindVertexArray": (None, (_u,)),
    "glGenBuffers": (None, (_i, _up)), "glBindBuffer": (None, (_u, _u)), "glBufferData": (None, (_u, _s, _p, _u)),
    "glBufferSubData": (None, (_u, _s, _s, _p)), "glGetBufferSubData": (None, (_u, _s, _s, _p)),
    "glBindBufferBase": (None, (_u, _u, _u)), "glCopyBufferSubData": (None, (_u, _u, _s, _s, _s)),
    "glDeleteBuffers": (None, (_i, _up)), "glPixelStorei": (None, (_u, _i)), "glEnable": (None, (_u,)),
    "glDisable": (None, (_u,)), "glGenTextures": (None, (_i, _up)), "glBindTexture": (None, (_u, _u)),
    "glTexStorage2D": (None, (_u, _i, _u, _i, _i)), "glTexStorage2DMultisample": (None, (_u, _i, _u, _i, _i, _C.c_ubyte)),
    "glTexParameteri": (None, (_u, _u, _i)), "glTexSubImage2D": (None, (_u, _i, _i, _i, _i, _i, _u, _u, _p)),
    "glGetTexImage": (None, (_u, _i, _u, _u, _p)), "glGenerateMipmap": (None, (_u,)), "glDeleteTextures": (None, (_i, _up)),
    "glGenSamplers": (None, (_i, _up)), "glSamplerParameteri": (None, (_u, _u, _i)), "glDeleteSamplers": (None, (_i, _up)),
    "glBindSampler": (None, (_u, _u)), "glActiveTexture": (None, (_u,)),
    "glBindImageTexture": (None, (_u, _u, _i, _C.c_ubyte, _i, _u, _u)),
    "glCreateProgram": (_u, ()), "glCreateShader": (_u, (_u,)), "glShaderSource": (None, (_u, _i, _C.POINTER(_C.c_char_p), _p)),
    "glCompileShader": (None, (_u,)), "glGetShaderiv": (None, (_u, _u, _C.POINTER(_i))),
    "glGetShaderInfoLog": (None, (_u, _i, _p, _C.c_char_p)), "glAttachShader": (None, (_u, _u)),
    "glLinkProgram": (None, (_u,)), "glGetProgramiv": (None, (_u, _u, _C.POINTER(_i))),
    "glGetProgramInfoLog": (None, (_u, _i, _p, _C.c_char_p)), "glDeleteShader": (None, (_u,)),
    "glDeleteProgram": (None, (_u,)), "glUseProgram": (None, (_u,)),
    "glGenFramebuffers": (None, (_i, _up)), "glBindFramebuffer": (None, (_u, _u)),
    "glFramebufferTexture2D": (None, (_u, _u, _u, _u, _i)), "glDrawBuffers": (None, (_i, _up)),
    "glCheckFramebufferStatus": (_u, (_u,)), "glDeleteFramebuffers": (None, (_i, _up)),
    "glViewport": (None, (_i, _i, _i, _i)), "glClearBufferuiv": (None, (_u, _i, _up)),
    "glClearBufferfv": (None, (_u, _i, _C.POINTER(_f))), "glDepthMask": (None, (_C.c_ubyte,)),
    "glDepthFunc": (None, (_u,)), "glCullFace": (None, (_u,)), "glFrontFace": (None, (_u,)),
    "glBlendFuncSeparate": (None, (_u, _u, _u, _u)), "glDrawElementsInstanced": (None, (_u, _i, _u, _p, _i)),
    "glDrawArraysInstanced": (None, (_u, _i, _i, _i)), "glMemoryBarrier": (None, (_u,)),
    "glDispatchCompute": (None, (_u, _u, _u)), "glBlitFramebuffer": (None, (_i, _i, _i, _i, _i, _i, _i, _i, _u, _u)),
    "glCopyImageSubData": (None, (_u, _u, _i, _i, _i, _i, _u, _u, _i, _i, _i, _i, _i, _i, _i)),
    "glFinish": (None, ()),
}


class _Res:
    """Дескриптор ресурса GL: вид, имя объекта, прочее (вид текстуры, формат, шейдер программы)."""
    __slots__ = ("what", "id", "kind", "fmt", "shader")

    def __init__(self, what, oid, kind=None, fmt=None, shader=None):
        self.what, self.id, self.kind, self.fmt, self.shader = what, oid, kind, fmt, shader


_lib = [None]                     # libEGL: None — не грузили, False — нет в системе
_displays = {}                    # дисплей EGL → число открытых на нём устройств (eglTerminate — у последнего)


def _egl():
    if _lib[0] is None:
        try:
            lib = _C.CDLL("libEGL.so.1")
        except OSError:
            _lib[0] = False
            return None
        lib.eglGetProcAddress.restype = _C.c_void_p
        lib.eglGetProcAddress.argtypes = [_C.c_char_p]
        lib.eglQueryString.restype = _C.c_char_p
        lib.eglQueryString.argtypes = [_C.c_void_p, _C.c_int]
        lib.eglGetDisplay.restype = _C.c_void_p
        lib.eglGetDisplay.argtypes = [_C.c_void_p]
        lib.eglInitialize.argtypes = [_C.c_void_p, _C.POINTER(_C.c_int), _C.POINTER(_C.c_int)]
        lib.eglTerminate.argtypes = [_C.c_void_p]
        lib.eglBindAPI.argtypes = [_C.c_uint]
        lib.eglChooseConfig.argtypes = [_C.c_void_p, _C.c_void_p, _C.POINTER(_C.c_void_p), _C.c_int,
                                        _C.POINTER(_C.c_int)]
        lib.eglCreateContext.restype = _C.c_void_p
        lib.eglCreateContext.argtypes = [_C.c_void_p, _C.c_void_p, _C.c_void_p, _C.c_void_p]
        lib.eglDestroyContext.argtypes = [_C.c_void_p, _C.c_void_p]
        lib.eglMakeCurrent.argtypes = [_C.c_void_p, _C.c_void_p, _C.c_void_p, _C.c_void_p]
        _lib[0] = lib
    return _lib[0] or None


def _ext(egl, name, restype, *argtypes):
    addr = egl.eglGetProcAddress(name.encode())
    return _C.CFUNCTYPE(restype, *argtypes)(addr) if addr else None


def _display(egl, software):
    """Дисплей EGL под нужный вид устройства; (дисплей, программный ли — True/False/None — неизвестно)."""
    client = (egl.eglQueryString(None, _EGL_EXTENSIONS) or b"").decode("ascii", "replace").split()
    get_pd = _ext(egl, "eglGetPlatformDisplayEXT", _C.c_void_p, _C.c_uint, _C.c_void_p, _C.c_void_p)
    if get_pd and "EGL_EXT_device_enumeration" in client and "EGL_EXT_platform_device" in client:
        query = _ext(egl, "eglQueryDevicesEXT", _C.c_uint, _C.c_int, _C.POINTER(_C.c_void_p), _C.POINTER(_C.c_int))
        qstr = _ext(egl, "eglQueryDeviceStringEXT", _C.c_char_p, _C.c_void_p, _C.c_int)
        devs = (_C.c_void_p * 32)()
        n = _C.c_int()
        if query and qstr and query(32, devs, _C.byref(n)):
            for i in range(n.value):
                ext = (qstr(devs[i], _EGL_EXTENSIONS) or b"").decode("ascii", "replace")
                soft = "EGL_MESA_device_software" in ext.split()
                if soft == software:
                    dpy = get_pd(_EGL_PLATFORM_DEVICE, devs[i], None)
                    if dpy:
                        return dpy, soft
            return None, None
    if get_pd and "EGL_MESA_platform_surfaceless" in client:
        dpy = get_pd(_EGL_PLATFORM_SURFACELESS, None, None)
        if dpy:
            return dpy, None
    return egl.eglGetDisplay(None), None


class _Context:
    """Контекст GL 4.3 core на дисплее EGL; функции GL — по имени, с кэшем."""

    backend = BACKEND
    convention = CONVENTION

    def __init__(self, egl, dpy, ctx):
        self._egl = egl
        self._dpy = dpy
        self._ctx = ctx
        self._fn = {}
        self.software = False
        self.caps = {}

    def proc(self, name, restype, *argtypes):
        key = (name, restype, argtypes)
        f = self._fn.get(key)
        if f is None:
            addr = self._egl.eglGetProcAddress(name.encode())
            if not addr:
                raise GpuExecutionError("gpu.gl: no function %s" % name)
            f = self._fn[key] = _C.CFUNCTYPE(restype, *argtypes)(addr)
        return f

    def make_current(self):
        if not self._egl.eglMakeCurrent(self._dpy, None, None, self._ctx):
            raise GpuExecutionError("gpu.gl: eglMakeCurrent refused")

    def _probe(self):
        get_s = self.proc("glGetString", _C.c_char_p, _C.c_uint)
        geti = self.proc("glGetIntegerv", None, _C.c_uint, _C.POINTER(_C.c_int))
        geti_i = self.proc("glGetIntegeri_v", None, _C.c_uint, _C.c_uint, _C.POINTER(_C.c_int))

        def one(e):
            v = _C.c_int(0)
            geti(e, _C.byref(v))
            return v.value

        def three(e):
            out = []
            for i in range(3):
                v = _C.c_int(0)
                geti_i(e, i, _C.byref(v))
                out.append(v.value)
            return tuple(out)
        name = (get_s(0x1F01) or b"").decode("utf-8", "replace")
        self.caps = {"name": name, "version": (get_s(0x1F02) or b"").decode("utf-8", "replace"),
                     "max_texture": one(0x0D33), "max_samples": one(0x8D57),
                     "float_targets": True, "int_targets": True,            # GL 4.3 core: RGBA16F/32F и R32UI — цели
                     "compute": {"max_group": three(0x91BF), "max_group_threads": one(0x90EB),
                                 "shared_bytes": one(0x8262), "max_groups": three(0x91BE)}}
        return name

    # ── ресурсы и команды (АРХ §2.2) ─────────────────────────────────────────
    def _gl(self, name, *args):
        """Вызов функции GL по таблице прототипов `_PROTO`."""
        res, argt = _PROTO[name]
        return self.proc(name, res, *argt)(*args)

    def _check(self, where):
        e = self._gl("glGetError")
        if e:
            raise GpuExecutionError("gpu.gl: GL error 0x%X in %s" % (e, where))

    def _ready(self):
        self.make_current()
        if not getattr(self, "_vao", None):
            v = _C.c_uint()
            self._gl("glGenVertexArrays", 1, _C.byref(v))
            self._vao = v.value
            b = _C.c_uint()
            self._gl("glGenBuffers", 1, _C.byref(b))
            self._base_ubo = b.value
            self._gl("glBindBuffer", _COPY_WRITE, self._base_ubo)
            self._gl("glBufferData", _COPY_WRITE, 16, None, 0x88E8)
            self._fbos = {}
            self._gl("glPixelStorei", 0x0D05, 1)
            self._gl("glPixelStorei", 0x0CF5, 1)
            self._gl("glEnable", 0x8DB9)                                   # sRGB-цели пишутся с переводом, как у D3D и Metal
        self._gl("glBindVertexArray", self._vao)

    def buffer_create(self, size, kind, stride, data):
        self._ready()
        b = _C.c_uint()
        self._gl("glGenBuffers", 1, _C.byref(b))
        self._gl("glBindBuffer", _COPY_WRITE, b.value)
        src = _C.create_string_buffer(data, size) if data is not None else _C.create_string_buffer(size)
        self._gl("glBufferData", _COPY_WRITE, size, src, 0x88E8)
        self._check("buffer_create")
        return _Res("buffer", b.value)

    def buffer_write(self, h, data, offset):
        self._ready()
        self._gl("glBindBuffer", _COPY_WRITE, h.id)
        self._gl("glBufferSubData", _COPY_WRITE, offset, len(data), _C.create_string_buffer(data, len(data)))
        self._check("buffer_write")

    def buffer_read(self, h, size):
        self._ready()
        out = _C.create_string_buffer(size)
        self._gl("glBindBuffer", _COPY_READ, h.id)
        self._gl("glGetBufferSubData", _COPY_READ, 0, size, out)
        self._check("buffer_read")
        return out.raw

    def texture_create(self, fmt, w, h, levels, samples, target, storage, data):
        self._ready()
        internal, f, t = _FMT[fmt]
        tx = _C.c_uint()
        self._gl("glGenTextures", 1, _C.byref(tx))
        kind = _TEX2D_MS if samples > 1 else _TEX2D
        self._gl("glBindTexture", kind, tx.value)
        if samples > 1:
            self._gl("glTexStorage2DMultisample", kind, samples, internal, w, h, 1)
        else:
            self._gl("glTexStorage2D", kind, levels, internal, w, h)
            nearest = 0x2700 if levels > 1 else 0x2600                    # FETCH без сэмплера — полнота текстуры
            self._gl("glTexParameteri", kind, 0x2801, nearest)
            self._gl("glTexParameteri", kind, 0x2800, 0x2600)
            self._gl("glTexParameteri", kind, 0x813D, levels - 1)
            if data is not None:
                self._gl("glTexSubImage2D", kind, 0, 0, 0, w, h, f, t, _C.create_string_buffer(data, len(data)))
        self._check("texture_create %s" % fmt)
        return _Res("texture", tx.value, kind=kind, fmt=fmt)

    def texture_read(self, h, fmt, w, hh):
        self._ready()
        _internal, f, t = _FMT[fmt]
        out = _C.create_string_buffer(w * hh * _BPP[fmt])
        self._gl("glBindTexture", _TEX2D, h.id)
        self._gl("glGetTexImage", _TEX2D, 0, f, t, out)
        self._check("texture_read")
        return out.raw                                                     # строка 0 — верх (АРХ §2.4)

    def texture_mips(self, h):
        self._ready()
        self._gl("glBindTexture", _TEX2D, h.id)
        self._gl("glGenerateMipmap", _TEX2D)
        self._check("generate_mips")

    def sampler_create(self, filt, address, mips):
        self._ready()
        sm = _C.c_uint()
        self._gl("glGenSamplers", 1, _C.byref(sm))
        lin = filt == "linear"
        mn = (0x2703 if lin else 0x2700) if mips else (0x2601 if lin else 0x2600)
        wrap = 0x2901 if address == "repeat" else 0x812F
        for pname, val in ((0x2801, mn), (0x2800, 0x2601 if lin else 0x2600), (0x2802, wrap), (0x2803, wrap)):
            self._gl("glSamplerParameteri", sm.value, pname, val)
        self._check("sampler_create")
        return _Res("sampler", sm.value)

    def _compile(self, stages, label):
        p = self._gl("glCreateProgram")
        shaders = []
        for kind, src in stages:
            sh = self._gl("glCreateShader", kind)
            txt = src.encode("utf-8")
            arr = (_C.c_char_p * 1)(txt)
            self._gl("glShaderSource", sh, 1, arr, None)
            self._gl("glCompileShader", sh)
            ok = _C.c_int()
            self._gl("glGetShaderiv", sh, 0x8B81, _C.byref(ok))
            if not ok.value:
                log = _C.create_string_buffer(8192)
                self._gl("glGetShaderInfoLog", sh, 8192, None, log)
                raise GpuExecutionError("gpu.gl: shader %s did not compile: %s" % (label, log.value.decode("utf-8", "replace")))
            self._gl("glAttachShader", p, sh)
            shaders.append(sh)
        self._gl("glLinkProgram", p)
        ok = _C.c_int()
        self._gl("glGetProgramiv", p, 0x8B82, _C.byref(ok))
        for sh in shaders:
            self._gl("glDeleteShader", sh)
        if not ok.value:
            log = _C.create_string_buffer(8192)
            self._gl("glGetProgramInfoLog", p, 8192, None, log)
            raise GpuExecutionError("gpu.gl: program %s did not link: %s" % (label, log.value.decode("utf-8", "replace")))
        return p

    def program_create(self, shader):
        self._ready()
        src = generate(shader, "glsl")
        if shader.kind == "compute":
            pid = self._compile([(0x91B9, src["cs"])], shader.name)
        else:
            pid = self._compile([(0x8B31, src["vs"]), (0x8B30, src["fs"])], shader.name)
        self._check("program_create")
        return _Res("program", pid, shader=shader)

    def _bind(self, prog, b):
        sh = prog.shader
        if b["constants"] is not None:
            self._gl("glBindBufferBase", _UNIFORM, 0, b["constants"].id)
        for i, buf in enumerate(b["buffer"]):
            self._gl("glBindBufferBase", _SSBO, i, buf.id)
        sidx = {name: i for i, name in enumerate(sh.samplers)}
        for i, tx in enumerate(b["texture"]):
            self._gl("glActiveTexture", 0x84C0 + i)
            self._gl("glBindTexture", _TEX2D, tx.id)
            sname = sh.textures[i][2]
            self._gl("glBindSampler", i, b["sampler"][sidx[sname]].id if sname is not None else 0)
        for i, im in enumerate(b["image"]):
            self._gl("glBindImageTexture", i, im.id, 0, 0, 0, 0x88B9, _FMT[im.fmt][0])

    def _fbo(self, colors, depth):
        key = (tuple(c.id for c, _f in colors), depth.id if depth else 0)
        fb = self._fbos.get(key)
        if fb is None:
            v = _C.c_uint()
            self._gl("glGenFramebuffers", 1, _C.byref(v))
            fb = v.value
            self._gl("glBindFramebuffer", _FB, fb)
            for i, (c, _f) in enumerate(colors):
                self._gl("glFramebufferTexture2D", _FB, 0x8CE0 + i, c.kind, c.id, 0)
            if depth is not None:
                self._gl("glFramebufferTexture2D", _FB, 0x8D00, depth.kind, depth.id, 0)
            bufs = (_C.c_uint * max(1, len(colors)))(*[0x8CE0 + i for i in range(len(colors))])
            self._gl("glDrawBuffers", len(colors), bufs)
            st = self._gl("glCheckFramebufferStatus", _FB)
            if st != 0x8CD5:
                raise GpuExecutionError("gpu.gl: the target set is incomplete (0x%X)" % st)
            self._fbos[key] = fb
        self._gl("glBindFramebuffer", _FB, fb)
        return fb

    def draw(self, prog, colors, depth, count, instances, index, b, clear, clear_depth, depth_test, depth_write,
             blend, cull, w, h):
        self._ready()
        self._fbo(colors, depth)
        self._gl("glViewport", 0, 0, w, h)
        self._gl("glDisable", 0x0C11)                                     # без ножниц
        if clear is not None:
            for i, ((c, fmt), cc) in enumerate(zip(colors, clear)):
                if _BPP_KIND[fmt] == "uint":
                    self._gl("glClearBufferuiv", 0x1800, i, (_C.c_uint * 4)(*[int(v) for v in cc]))
                else:
                    self._gl("glClearBufferfv", 0x1800, i, (_C.c_float * 4)(*cc))
        if clear_depth is not None and depth is not None:
            self._gl("glDepthMask", 1)
            self._gl("glClearBufferfv", 0x1801, 0, (_C.c_float * 1)(clear_depth))
        (self._gl("glEnable", 0x0B71) if depth_test else self._gl("glDisable", 0x0B71))
        self._gl("glDepthFunc", 0x0203)
        self._gl("glDepthMask", 1 if depth_write else 0)
        if cull == "none":
            self._gl("glDisable", 0x0B44)
        else:
            self._gl("glEnable", 0x0B44)
            self._gl("glCullFace", 0x0405 if cull == "back" else 0x0404)
        self._gl("glFrontFace", 0x0900)                                   # y отражён генератором: лицо (CCW в NDC) — CW у GL
        if blend is None:
            self._gl("glDisable", 0x0BE2)
        else:
            self._gl("glEnable", 0x0BE2)
            if blend == "alpha":                                          # альфа цели — a + (1 − a)·d, как D3D11/Metal
                self._gl("glBlendFuncSeparate", 0x0302, 0x0303, 1, 0x0303)
            else:
                self._gl("glBlendFuncSeparate", 1, 1, 1, 1)
        self._gl("glUseProgram", prog.id)
        self._bind(prog, b)
        if index is not None:
            self._gl("glBindBuffer", 0x8893, index.id)
            self._gl("glDrawElementsInstanced", 0x0004, count, 0x1405, None, instances)
        else:
            self._gl("glDrawArraysInstanced", 0x0004, 0, count, instances)
        self._gl("glMemoryBarrier", 0xFFFFFFFF)
        self._check("draw %s" % prog.shader.name)

    def dispatch(self, prog, groups, base, b):
        self._ready()
        self._gl("glUseProgram", prog.id)
        self._bind(prog, b)
        self._gl("glBindBuffer", _COPY_WRITE, self._base_ubo)
        self._gl("glBufferSubData", _COPY_WRITE, 0, 16, (_C.c_uint * 4)(base[0], base[1], base[2], 0))
        self._gl("glBindBufferBase", _UNIFORM, SLOT_INTERNAL["glsl"], self._base_ubo)
        self._gl("glDispatchCompute", groups[0], groups[1], groups[2])
        self._gl("glMemoryBarrier", 0xFFFFFFFF)
        self._check("dispatch %s" % prog.shader.name)

    def barrier(self):
        self._ready()
        self._gl("glMemoryBarrier", 0xFFFFFFFF)

    def resolve(self, src, dst, fmt, w, h):
        self._ready()
        rf = self._fbo([(src, fmt)], None)
        df = self._fbo([(dst, fmt)], None)
        self._gl("glBindFramebuffer", 0x8CA8, rf)
        self._gl("glBindFramebuffer", 0x8CA9, df)
        self._gl("glBlitFramebuffer", 0, 0, w, h, 0, 0, w, h, 0x4000, 0x2600)
        self._check("resolve")

    def copy_buffer(self, src, dst, size):
        self._ready()
        self._gl("glBindBuffer", _COPY_READ, src.id)
        self._gl("glBindBuffer", _COPY_WRITE, dst.id)
        self._gl("glCopyBufferSubData", _COPY_READ, _COPY_WRITE, 0, 0, size)
        self._check("copy_buffer")

    def copy_texture(self, src, dst, fmt, w, h):
        self._ready()
        self._gl("glCopyImageSubData", src.id, _TEX2D, 0, 0, 0, 0, dst.id, _TEX2D, 0, 0, 0, 0, w, h, 1)
        self._check("copy_texture")

    def finish(self):
        self._ready()
        self._gl("glFinish")

    def release(self, h):
        if self._ctx is None:
            return
        self.make_current()
        v = (_C.c_uint * 1)(h.id)
        if h.what == "buffer":
            self._gl("glDeleteBuffers", 1, v)
        elif h.what == "texture":
            for key in [k for k in self._fbos if h.id in k[0] or k[1] == h.id]:
                self._gl("glDeleteFramebuffers", 1, (_C.c_uint * 1)(self._fbos.pop(key)))
            self._gl("glDeleteTextures", 1, v)
        elif h.what == "sampler":
            self._gl("glDeleteSamplers", 1, v)
        elif h.what == "program":
            self._gl("glDeleteProgram", h.id)

    def close(self):
        if self._ctx is None:
            return
        egl, dpy, ctx = self._egl, self._dpy, self._ctx
        self._ctx = None
        egl.eglMakeCurrent(dpy, None, None, None)
        egl.eglDestroyContext(dpy, ctx)
        _release_display(egl, dpy)


def _release_display(egl, dpy):
    left = _displays.get(dpy, 1) - 1
    if left <= 0:
        _displays.pop(dpy, None)
        egl.eglTerminate(dpy)
    else:
        _displays[dpy] = left


def _new_context(egl, dpy):
    """Контекст 4.3 core на инициализированном дисплее или None."""
    if not egl.eglBindAPI(_EGL_OPENGL_API):
        return None
    cfg, n = _C.c_void_p(), _C.c_int()
    attrs = (_C.c_int * 5)(0x3040, 0x0008, 0x3033, 0x0000, 0x3038)           # RENDERABLE: OPENGL; без поверхности
    if not egl.eglChooseConfig(dpy, _C.cast(attrs, _C.c_void_p), _C.byref(cfg), 1, _C.byref(n)) or n.value < 1:
        return None
    ca = (_C.c_int * 7)(0x3098, 4, 0x30FB, 3, 0x30FD, 1, 0x3038)              # 4.3, core
    ctx = egl.eglCreateContext(dpy, cfg, None, _C.cast(ca, _C.c_void_p))
    return _Context(egl, dpy, ctx) if ctx else None


def open_device(platform, software):
    """Устройство GL 4.3 core: `software` — программное (llvmpipe), иначе видеокарта. None — такого нет."""
    if platform != OS:
        raise GpuExecutionError("gpu.gl: a Linux backend, the door platform is %s" % (platform,))
    egl = _egl()
    if egl is None:
        return None
    dpy, soft = _display(egl, software)
    if not dpy:
        return None
    ma, mi = _C.c_int(), _C.c_int()
    if not egl.eglInitialize(dpy, _C.byref(ma), _C.byref(mi)):
        return None
    _displays[dpy] = _displays.get(dpy, 0) + 1
    dev = result = None
    try:
        dev = _new_context(egl, dpy)
        if dev is None:
            return None
        dev.make_current()
        name = dev._probe()
        is_soft = soft if soft is not None else any(k in name.lower() for k in _SOFT_NAMES)
        if is_soft != software:                                              # без перечисления: не тот вид
            return None
        dev.software = is_soft
        result = dev
        return result
    finally:
        if result is None:                                                   # отказ: отпустить своё
            if dev is not None:
                dev.close()                                                  # контекст и дисплей
            else:
                _release_display(egl, dpy)
