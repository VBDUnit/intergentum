# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""gpu.d3d11 — бэкенд Direct3D 11 для Windows (`АРХ_GPU_ОС.md` §2.3).

Только системные библиотеки: `d3d11.dll` (+ `dxgi` через интерфейсы устройства), позже —
`d3dcompiler_47.dll`. COM без обёрток: метод — по номеру в таблице виртуальных функций интерфейса.
Номера — таблицы ниже, по описанию интерфейсов D3D11/DXGI; каждый задействованный номер проверен
пробой на машине владельца (`tools/gpu_pack`, журнал `ТЗ_GPU_ОС.md`). Видеокарта — `HARDWARE`,
программный запас — `WARP` (встроен в систему). Файл ВНЕШНЕЙ СРЕДЫ: `ctypes` — только здесь и в
соседних бэкендах.
"""
import ctypes as _C

from ..core.errors import GpuLostError, GpuExecutionError
from .shader import SLOT_INTERNAL, generate

OS = "win"
BACKEND = "d3d11"
CONVENTION = {"clip_z": (0, 1), "origin": "top"}

_DRIVER_HARDWARE, _DRIVER_WARP = 1, 5
_FL_11_1, _FL_11_0 = 0xB100, 0xB000
_SDK_VERSION = 7
_FORMAT_RGBA8 = 28
_VENDOR_MICROSOFT = 0x1414                     # «Microsoft Basic Render Driver» — программный, даже как HARDWARE

#: номера методов: IUnknown 0..2; дальше — по интерфейсу
IUNKNOWN = {"QueryInterface": 0, "AddRef": 1, "Release": 2}
DEVICE = {"CreateBuffer": 3, "CreateTexture2D": 5, "CreateShaderResourceView": 7, "CreateUnorderedAccessView": 8,
          "CreateRenderTargetView": 9, "CreateDepthStencilView": 10, "CreateVertexShader": 12, "CreatePixelShader": 15,
          "CreateComputeShader": 18, "CreateBlendState": 20, "CreateDepthStencilState": 21, "CreateRasterizerState": 22,
          "CreateSamplerState": 23, "CheckMultisampleQualityLevels": 30, "GetFeatureLevel": 37,
          "GetDeviceRemovedReason": 39}
CONTEXT = {"VSSetConstantBuffers": 7, "PSSetShaderResources": 8, "PSSetShader": 9, "PSSetSamplers": 10, "VSSetShader": 11,
           "Map": 14, "Unmap": 15, "PSSetConstantBuffers": 16, "IASetInputLayout": 17, "IASetIndexBuffer": 19,
           "DrawIndexedInstanced": 20, "DrawInstanced": 21, "IASetPrimitiveTopology": 24, "VSSetShaderResources": 25,
           "VSSetSamplers": 26, "OMSetRenderTargets": 33, "OMSetBlendState": 35, "OMSetDepthStencilState": 36,
           "Dispatch": 41, "RSSetState": 43, "RSSetViewports": 44, "CopySubresourceRegion": 46, "CopyResource": 47,
           "UpdateSubresource": 48, "ClearRenderTargetView": 50, "ClearDepthStencilView": 53, "GenerateMips": 54,
           "ResolveSubresource": 57, "CSSetShaderResources": 67, "CSSetUnorderedAccessViews": 68, "CSSetShader": 69,
           "CSSetSamplers": 70, "CSSetConstantBuffers": 71, "ClearState": 110, "Flush": 111}
BLOB = {"GetBufferPointer": 3, "GetBufferSize": 4}
#: формат слоя → (формат ресурса, формат вида SRV/RTV, байт на пиксель); глубина — бестиповой ресурс
_FMT = {"rgba8": (28, 28, 4), "rgba8_srgb": (29, 29, 4), "rgba16f": (10, 10, 8), "rgba32f": (2, 2, 16),
        "r32ui": (42, 42, 4), "r32f": (41, 41, 4), "depth32f": (39, 41, 4)}
_DSV_D32 = 40
DXGI_DEVICE = {"GetAdapter": 7}
DXGI_ADAPTER = {"GetDesc": 8}
_IID_DXGI_DEVICE = "54ec77fa-1377-44e6-8c32-88fd5f44c84c"

#: пределы уровня 11_0 — гарантии API (вычисления: группа 1024 потока, 1024×1024×64, общая память 32 КБ)
_FL11_CAPS = {"max_texture": 16384, "float_targets": True, "int_targets": True,
              "compute": {"max_group": (1024, 1024, 64), "max_group_threads": 1024, "shared_bytes": 32768,
                          "max_groups": (65535, 65535, 65535)}}


class _GUID(_C.Structure):
    _fields_ = [("d1", _C.c_uint32), ("d2", _C.c_uint16), ("d3", _C.c_uint16), ("d4", _C.c_ubyte * 8)]


class _AdapterDesc(_C.Structure):
    _fields_ = [("Description", _C.c_wchar * 128), ("VendorId", _C.c_uint), ("DeviceId", _C.c_uint),
                ("SubSysId", _C.c_uint), ("Revision", _C.c_uint), ("DedicatedVideoMemory", _C.c_size_t),
                ("DedicatedSystemMemory", _C.c_size_t), ("SharedSystemMemory", _C.c_size_t),
                ("LuidLow", _C.c_uint32), ("LuidHigh", _C.c_int32)]


class _BufferDesc(_C.Structure):
    _fields_ = [("ByteWidth", _C.c_uint), ("Usage", _C.c_uint), ("BindFlags", _C.c_uint), ("CPUAccessFlags", _C.c_uint),
                ("MiscFlags", _C.c_uint), ("StructureByteStride", _C.c_uint)]


class _TexDesc(_C.Structure):
    _fields_ = [("Width", _C.c_uint), ("Height", _C.c_uint), ("MipLevels", _C.c_uint), ("ArraySize", _C.c_uint),
                ("Format", _C.c_uint), ("SampleCount", _C.c_uint), ("SampleQuality", _C.c_uint), ("Usage", _C.c_uint),
                ("BindFlags", _C.c_uint), ("CPUAccessFlags", _C.c_uint), ("MiscFlags", _C.c_uint)]


class _Init(_C.Structure):
    _fields_ = [("pSysMem", _C.c_void_p), ("SysMemPitch", _C.c_uint), ("SysMemSlicePitch", _C.c_uint)]


class _ViewDesc(_C.Structure):
    """SRV / UAV: формат, вид, объединение (4 UINT — самый большой член SRV)."""
    _fields_ = [("Format", _C.c_uint), ("ViewDimension", _C.c_uint), ("a", _C.c_uint), ("b", _C.c_uint),
                ("c", _C.c_uint), ("d", _C.c_uint)]


class _DsvDesc(_C.Structure):
    _fields_ = [("Format", _C.c_uint), ("ViewDimension", _C.c_uint), ("Flags", _C.c_uint), ("a", _C.c_uint),
                ("b", _C.c_uint), ("c", _C.c_uint)]


class _Mapped(_C.Structure):
    _fields_ = [("pData", _C.c_void_p), ("RowPitch", _C.c_uint), ("DepthPitch", _C.c_uint)]


class _Box(_C.Structure):
    _fields_ = [("left", _C.c_uint), ("top", _C.c_uint), ("front", _C.c_uint), ("right", _C.c_uint),
                ("bottom", _C.c_uint), ("back", _C.c_uint)]


class _Viewport(_C.Structure):
    _fields_ = [("TopLeftX", _C.c_float), ("TopLeftY", _C.c_float), ("Width", _C.c_float), ("Height", _C.c_float),
                ("MinDepth", _C.c_float), ("MaxDepth", _C.c_float)]


class _RastDesc(_C.Structure):
    _fields_ = [("FillMode", _C.c_int), ("CullMode", _C.c_int), ("FrontCounterClockwise", _C.c_int),
                ("DepthBias", _C.c_int), ("DepthBiasClamp", _C.c_float), ("SlopeScaledDepthBias", _C.c_float),
                ("DepthClipEnable", _C.c_int), ("ScissorEnable", _C.c_int), ("MultisampleEnable", _C.c_int),
                ("AntialiasedLineEnable", _C.c_int)]


class _StencilOp(_C.Structure):
    _fields_ = [("FailOp", _C.c_int), ("DepthFailOp", _C.c_int), ("PassOp", _C.c_int), ("Func", _C.c_int)]


class _DepthDesc(_C.Structure):
    _fields_ = [("DepthEnable", _C.c_int), ("DepthWriteMask", _C.c_int), ("DepthFunc", _C.c_int),
                ("StencilEnable", _C.c_int), ("StencilReadMask", _C.c_ubyte), ("StencilWriteMask", _C.c_ubyte),
                ("FrontFace", _StencilOp), ("BackFace", _StencilOp)]


class _RtBlend(_C.Structure):
    _fields_ = [("BlendEnable", _C.c_int), ("SrcBlend", _C.c_int), ("DestBlend", _C.c_int), ("BlendOp", _C.c_int),
                ("SrcBlendAlpha", _C.c_int), ("DestBlendAlpha", _C.c_int), ("BlendOpAlpha", _C.c_int),
                ("RenderTargetWriteMask", _C.c_ubyte)]


class _BlendDesc(_C.Structure):
    _fields_ = [("AlphaToCoverageEnable", _C.c_int), ("IndependentBlendEnable", _C.c_int), ("RenderTarget", _RtBlend * 8)]


class _SamplerDesc(_C.Structure):
    _fields_ = [("Filter", _C.c_int), ("AddressU", _C.c_int), ("AddressV", _C.c_int), ("AddressW", _C.c_int),
                ("MipLODBias", _C.c_float), ("MaxAnisotropy", _C.c_uint), ("ComparisonFunc", _C.c_int),
                ("BorderColor", _C.c_float * 4), ("MinLOD", _C.c_float), ("MaxLOD", _C.c_float)]


class _Res:
    """Ресурс D3D11 и его виды; всё здесь — объекты COM, отпускаются вместе."""
    __slots__ = ("what", "obj", "srv", "uav", "rtv", "dsv", "staging", "fmt", "w", "h", "levels", "samples",
                 "size", "shader", "vs", "ps", "cs")

    def __init__(self, what, obj, **kw):
        self.what, self.obj = what, obj
        for k in self.__slots__[2:]:
            setattr(self, k, kw.get(k))

    def coms(self):
        return [o for o in (self.srv, self.uav, self.rtv, self.dsv, self.staging, self.vs, self.ps, self.cs, self.obj) if o]


def _arr(objs):
    """Массив указателей COM для Set*-методов (None — пустой слот)."""
    a = (_C.c_void_p * max(1, len(objs)))(*[(o.value if o is not None else None) for o in objs])
    return _C.cast(a, _C.c_void_p), a


def _guid(s):
    a, b, c, d, e = s.split("-")
    return _GUID(int(a, 16), int(b, 16), int(c, 16), (_C.c_ubyte * 8)(*bytes.fromhex(d + e)))


def com(obj, idx, restype, *argtypes):
    """Метод COM номер `idx` объекта `obj` (указатель на указатель на таблицу)."""
    vt = _C.cast(obj, _C.POINTER(_C.POINTER(_C.c_void_p))).contents
    fn = _C.WINFUNCTYPE(restype, _C.c_void_p, *argtypes)(vt[idx])
    return lambda *a: fn(obj, *a)


def release(obj):
    if obj is not None and getattr(obj, "value", None):
        com(obj, IUNKNOWN["Release"], _C.c_ulong)()


class _Device:
    """Устройство и непосредственный контекст D3D11."""

    backend = BACKEND
    convention = CONVENTION

    def __init__(self, dev, ctx, level, software):
        self._dev = dev
        self._ctx = ctx
        self.level = level
        self.software = software
        self.caps = {}
        self._states = {}
        self._base = None

    def _adapter(self):
        """(описание, VendorId) адаптера: IDXGIDevice → GetAdapter → GetDesc."""
        dxgi, ad = _C.c_void_p(), _C.c_void_p()
        iid = _guid(_IID_DXGI_DEVICE)
        try:
            if com(self._dev, IUNKNOWN["QueryInterface"], _C.c_long, _C.POINTER(_GUID),
                   _C.POINTER(_C.c_void_p))(_C.byref(iid), _C.byref(dxgi)) < 0:
                return "?", 0
            if com(dxgi, DXGI_DEVICE["GetAdapter"], _C.c_long, _C.POINTER(_C.c_void_p))(_C.byref(ad)) < 0:
                return "?", 0
            desc = _AdapterDesc()
            if com(ad, DXGI_ADAPTER["GetDesc"], _C.c_long, _C.POINTER(_AdapterDesc))(_C.byref(desc)) < 0:
                return "?", 0
            return desc.Description, desc.VendorId
        finally:
            release(ad)
            release(dxgi)

    def _probe(self):
        got = com(self._dev, DEVICE["GetFeatureLevel"], _C.c_uint)()
        if got != self.level:                       # сверка таблицы: номер метода не тот — дальше нельзя
            raise GpuExecutionError("gpu.d3d11: GetFeatureLevel = 0x%X, expected 0x%X (method table?)"
                                   % (got, self.level))
        name, vendor = self._adapter()
        if vendor == _VENDOR_MICROSOFT:
            self.software = True
        check = com(self._dev, DEVICE["CheckMultisampleQualityLevels"], _C.c_long, _C.c_uint, _C.c_uint,
                    _C.POINTER(_C.c_uint))
        samples = 1
        for n in (8, 4, 2):
            q = _C.c_uint(0)
            if check(_FORMAT_RGBA8, n, _C.byref(q)) >= 0 and q.value > 0:
                samples = n
                break
        caps = dict(_FL11_CAPS)
        caps["compute"] = dict(_FL11_CAPS["compute"])
        caps.update(name=name, version="Direct3D 11, level %d_%d" % (self.level >> 12, (self.level >> 8) & 0xF),
                    max_samples=samples)
        self.caps = caps

    # ── ресурсы и команды (АРХ §2.2) ─────────────────────────────────────────
    def _d(self, name, restype, *argt):
        return com(self._dev, DEVICE[name], restype, *argt)

    def _c(self, name, restype, *argt):
        return com(self._ctx, CONTEXT[name], restype, *argt)

    def _create(self, name, *args, argt=()):
        out = _C.c_void_p()
        hr = self._d(name, _C.c_long, *argt, _C.POINTER(_C.c_void_p))(*args, _C.byref(out))
        if hr < 0:
            raise GpuExecutionError("gpu.d3d11: %s — HRESULT 0x%08X" % (name, hr & 0xFFFFFFFF))
        return out

    def buffer_create(self, size, kind, stride, data):
        bind = {"storage": 0x8 | 0x80, "constant": 0x4, "index": 0x2}[kind]
        misc = 0x40 if kind == "storage" else 0
        desc = _BufferDesc(size, 0, bind, 0, misc, stride if kind == "storage" else 0)
        src = _C.create_string_buffer(data, size) if data is not None else _C.create_string_buffer(size)
        init = _Init(_C.cast(src, _C.c_void_p), 0, 0)
        obj = self._create("CreateBuffer", _C.byref(desc), _C.byref(init),
                           argt=(_C.POINTER(_BufferDesc), _C.POINTER(_Init)))
        r = _Res("buffer", obj, size=size)
        if kind == "storage":
            vd = _ViewDesc(0, 1, 0, size // stride, 0, 0)                     # UNKNOWN, BUFFER, [0, n)
            r.srv = self._create("CreateShaderResourceView", obj, _C.byref(vd), argt=(_C.c_void_p, _C.POINTER(_ViewDesc)))
            r.uav = self._create("CreateUnorderedAccessView", obj, _C.byref(vd), argt=(_C.c_void_p, _C.POINTER(_ViewDesc)))
        return r

    def buffer_write(self, h, data, offset):
        src = _C.create_string_buffer(data, len(data))
        box = _Box(offset, 0, 0, offset + len(data), 1, 1)
        whole = offset == 0 and len(data) == h.size
        self._c("UpdateSubresource", None, _C.c_void_p, _C.c_uint, _C.c_void_p, _C.c_void_p, _C.c_uint, _C.c_uint)(
            h.obj, 0, None if whole else _C.cast(_C.pointer(box), _C.c_void_p), _C.cast(src, _C.c_void_p), 0, 0)

    def _map_read(self, staging, nbytes_row, rows):
        mp = _Mapped()
        hr = self._c("Map", _C.c_long, _C.c_void_p, _C.c_uint, _C.c_uint, _C.c_uint, _C.POINTER(_Mapped))(
            staging, 0, 1, 0, _C.byref(mp))
        if hr < 0:
            raise GpuExecutionError("gpu.d3d11: Map — HRESULT 0x%08X" % (hr & 0xFFFFFFFF))
        try:
            if rows == 1:
                return _C.string_at(mp.pData, nbytes_row)
            return b"".join(_C.string_at(mp.pData + y * mp.RowPitch, nbytes_row) for y in range(rows))
        finally:
            self._c("Unmap", None, _C.c_void_p, _C.c_uint)(staging, 0)

    def buffer_read(self, h, size):
        if h.staging is None:
            desc = _BufferDesc(size, 3, 0, 0x20000, 0, 0)                     # STAGING, CPU_READ
            h.staging = self._create("CreateBuffer", _C.byref(desc), None, argt=(_C.POINTER(_BufferDesc), _C.c_void_p))
        self._c("CopyResource", None, _C.c_void_p, _C.c_void_p)(h.staging, h.obj)
        return self._map_read(h.staging, size, 1)

    def texture_create(self, fmt, w, hh, levels, samples, target, storage, data):
        res_fmt, view_fmt, bpp = _FMT[fmt]
        depth = fmt == "depth32f"
        bind = 0
        if samples == 1:
            bind |= 0x8                                                        # SHADER_RESOURCE
        if (target and not depth) or levels > 1:
            bind |= 0x20                                                       # RENDER_TARGET (GenerateMips — тоже)
        if depth:
            bind |= 0x40
        if storage:
            bind |= 0x80
        desc = _TexDesc(w, hh, levels, 1, res_fmt, samples, 0, 0, bind, 0, 0x1 if levels > 1 else 0)
        obj = self._create("CreateTexture2D", _C.byref(desc), None, argt=(_C.POINTER(_TexDesc), _C.c_void_p))
        r = _Res("texture", obj, fmt=fmt, w=w, h=hh, levels=levels, samples=samples)
        vt = (_C.c_void_p, _C.POINTER(_ViewDesc))
        if samples == 1:
            vd = _ViewDesc(view_fmt, 4, 0, levels, 0, 0)                       # TEXTURE2D: все мипы
            r.srv = self._create("CreateShaderResourceView", obj, _C.byref(vd), argt=vt)
        if target and not depth:
            r.rtv = self._create("CreateRenderTargetView", obj, None, argt=(_C.c_void_p, _C.c_void_p))
        if depth:
            dd = _DsvDesc(_DSV_D32, 5 if samples > 1 else 3, 0, 0, 0, 0)
            r.dsv = self._create("CreateDepthStencilView", obj, _C.byref(dd), argt=(_C.c_void_p, _C.POINTER(_DsvDesc)))
        if storage:
            ud = _ViewDesc(view_fmt, 4, 0, 0, 0, 0)                            # TEXTURE2D, мип 0
            r.uav = self._create("CreateUnorderedAccessView", obj, _C.byref(ud), argt=vt)
        if data is not None:
            src = _C.create_string_buffer(data, len(data))
            self._c("UpdateSubresource", None, _C.c_void_p, _C.c_uint, _C.c_void_p, _C.c_void_p, _C.c_uint, _C.c_uint)(
                obj, 0, None, _C.cast(src, _C.c_void_p), w * bpp, 0)
        return r

    def texture_read(self, h, fmt, w, hh):
        res_fmt, _vf, bpp = _FMT[fmt]
        if h.staging is None:
            desc = _TexDesc(w, hh, 1, 1, res_fmt, 1, 0, 3, 0, 0x20000, 0)
            h.staging = self._create("CreateTexture2D", _C.byref(desc), None, argt=(_C.POINTER(_TexDesc), _C.c_void_p))
        self._c("CopySubresourceRegion", None, _C.c_void_p, _C.c_uint, _C.c_uint, _C.c_uint, _C.c_uint, _C.c_void_p,
                _C.c_uint, _C.c_void_p)(h.staging, 0, 0, 0, 0, h.obj, 0, None)
        return self._map_read(h.staging, w * bpp, hh)                         # D3D: строка 0 — верх

    def texture_mips(self, h):
        self._c("GenerateMips", None, _C.c_void_p)(h.srv)

    def sampler_create(self, filt, address, mips):
        lin = filt == "linear"
        f = (0x15 if lin else 0x0) if mips else (0x14 if lin else 0x0)
        a = 1 if address == "repeat" else 3
        desc = _SamplerDesc(f, a, a, a, 0.0, 1, 1, (_C.c_float * 4)(0, 0, 0, 0), 0.0, 3.4e38 if mips else 0.0)
        return _Res("sampler", self._create("CreateSamplerState", _C.byref(desc), argt=(_C.POINTER(_SamplerDesc),)))

    def _compile(self, src, entry, target, label):
        comp = _compiler()
        code, err = _C.c_void_p(), _C.c_void_p()
        txt = src.encode("utf-8")
        hr = comp(txt, len(txt), label.encode("utf-8"), None, None, entry, target, 0, 0, _C.byref(code), _C.byref(err))
        if hr < 0:
            msg = ""
            if err.value:
                p = com(err, BLOB["GetBufferPointer"], _C.c_void_p)()
                n = com(err, BLOB["GetBufferSize"], _C.c_size_t)()
                msg = _C.string_at(p, n).decode("utf-8", "replace")
                release(err)
            raise GpuExecutionError("gpu.d3d11: shader %s (%s) did not compile: %s" % (label, target.decode(), msg))
        release(err)
        return code

    def _shader(self, kind, code):
        try:
            p = com(code, BLOB["GetBufferPointer"], _C.c_void_p)()
            n = com(code, BLOB["GetBufferSize"], _C.c_size_t)()
            return self._create(kind, p, n, None, argt=(_C.c_void_p, _C.c_size_t, _C.c_void_p))
        finally:
            release(code)

    def program_create(self, shader):
        src = generate(shader, "hlsl")
        r = _Res("program", None, shader=shader)
        if shader.kind == "compute":
            r.cs = self._shader("CreateComputeShader", self._compile(src["cs"], b"cs_main", b"cs_5_0", shader.name))
        else:
            r.vs = self._shader("CreateVertexShader", self._compile(src["vs"], b"vs_main", b"vs_5_0", shader.name))
            r.ps = self._shader("CreatePixelShader", self._compile(src["fs"], b"fs_main", b"ps_5_0", shader.name))
        return r

    def _state(self, key, build):
        st = self._states.get(key)
        if st is None:
            st = self._states[key] = build()
        return st

    def _rast(self, cull):
        def build():
            # FrontCounterClockwise = 1: D3D судит обход в NDC (y вверх), как Metal; лицо — против
            # часовой в NDC (замер на RTX 5090 и WARP, 06.11).
            d = _RastDesc(3, {"none": 1, "front": 2, "back": 3}[cull], 1, 0, 0.0, 0.0, 1, 0, 1, 0)
            return self._create("CreateRasterizerState", _C.byref(d), argt=(_C.POINTER(_RastDesc),))
        return self._state(("rast", cull), build)

    def _depth(self, test, write):
        def build():
            op = _StencilOp(1, 1, 1, 8)
            d = _DepthDesc(1 if (test or write) else 0, 1 if write else 0, 4 if test else 8, 0, 0xFF, 0xFF, op, op)
            return self._create("CreateDepthStencilState", _C.byref(d), argt=(_C.POINTER(_DepthDesc),))
        return self._state(("depth", test, write), build)

    def _blend(self, mode):
        def build():
            src, dst = (5, 6) if mode == "alpha" else (2, 2)
            rt = _RtBlend(1, src, dst, 1, 2, 6 if mode == "alpha" else 2, 1, 0xF)
            d = _BlendDesc(0, 0, (_RtBlend * 8)(*([rt] * 8)))
            return self._create("CreateBlendState", _C.byref(d), argt=(_C.POINTER(_BlendDesc),))
        return self._state(("blend", mode), build)

    def _srvs(self, b):
        return [x.srv for x in b["buffer"]] + [x.srv for x in b["texture"]]

    def draw(self, prog, colors, depth, count, instances, index, b, clear, clear_depth, depth_test, depth_write,
             blend, cull, w, h):
        c = self._c
        c("ClearState", None)()
        rtvs, _keep = _arr([t.rtv for t, _f in colors])
        c("OMSetRenderTargets", None, _C.c_uint, _C.c_void_p, _C.c_void_p)(len(colors), rtvs, depth.dsv if depth else None)
        if clear is not None:
            for (t, _f), cc in zip(colors, clear):
                c("ClearRenderTargetView", None, _C.c_void_p, _C.POINTER(_C.c_float))(t.rtv, (_C.c_float * 4)(*cc))
        if clear_depth is not None and depth is not None:
            c("ClearDepthStencilView", None, _C.c_void_p, _C.c_uint, _C.c_float, _C.c_ubyte)(depth.dsv, 1, clear_depth, 0)
        vp = _Viewport(0.0, 0.0, float(w), float(h), 0.0, 1.0)
        c("RSSetViewports", None, _C.c_uint, _C.POINTER(_Viewport))(1, _C.byref(vp))
        c("RSSetState", None, _C.c_void_p)(self._rast(cull))
        c("OMSetDepthStencilState", None, _C.c_void_p, _C.c_uint)(self._depth(depth_test, depth_write), 0)
        c("OMSetBlendState", None, _C.c_void_p, _C.c_void_p, _C.c_uint)(
            self._blend(blend) if blend else None, None, 0xFFFFFFFF)
        c("IASetInputLayout", None, _C.c_void_p)(None)
        c("IASetPrimitiveTopology", None, _C.c_uint)(4)
        c("VSSetShader", None, _C.c_void_p, _C.c_void_p, _C.c_uint)(prog.vs, None, 0)
        c("PSSetShader", None, _C.c_void_p, _C.c_void_p, _C.c_uint)(prog.ps, None, 0)
        if b["constants"] is not None:
            cb, _k1 = _arr([b["constants"].obj])
            c("VSSetConstantBuffers", None, _C.c_uint, _C.c_uint, _C.c_void_p)(0, 1, cb)
            c("PSSetConstantBuffers", None, _C.c_uint, _C.c_uint, _C.c_void_p)(0, 1, cb)
        srv = self._srvs(b)
        if srv:
            sa, _k2 = _arr(srv)
            c("VSSetShaderResources", None, _C.c_uint, _C.c_uint, _C.c_void_p)(0, len(srv), sa)
            c("PSSetShaderResources", None, _C.c_uint, _C.c_uint, _C.c_void_p)(0, len(srv), sa)
        if b["sampler"]:
            sm, _k3 = _arr([x.obj for x in b["sampler"]])
            c("VSSetSamplers", None, _C.c_uint, _C.c_uint, _C.c_void_p)(0, len(b["sampler"]), sm)
            c("PSSetSamplers", None, _C.c_uint, _C.c_uint, _C.c_void_p)(0, len(b["sampler"]), sm)
        if count:
            if index is not None:
                c("IASetIndexBuffer", None, _C.c_void_p, _C.c_uint, _C.c_uint)(index.obj, 42, 0)   # R32_UINT
                c("DrawIndexedInstanced", None, _C.c_uint, _C.c_uint, _C.c_uint, _C.c_int, _C.c_uint)(count, instances, 0, 0, 0)
            else:
                c("DrawInstanced", None, _C.c_uint, _C.c_uint, _C.c_uint, _C.c_uint)(count, instances, 0, 0)
        c("ClearState", None)()
        self._removed("draw")

    def dispatch(self, prog, groups, base, b):
        c = self._c
        c("ClearState", None)()
        c("CSSetShader", None, _C.c_void_p, _C.c_void_p, _C.c_uint)(prog.cs, None, 0)
        if self._base is None:
            self._base = self.buffer_create(16, "constant", 16, None)
        self.buffer_write(self._base, bytes((_C.c_uint * 4)(base[0], base[1], base[2], 0)), 0)
        bc, _k0 = _arr([self._base.obj])
        c("CSSetConstantBuffers", None, _C.c_uint, _C.c_uint, _C.c_void_p)(SLOT_INTERNAL["hlsl"], 1, bc)
        if b["constants"] is not None:
            cb, _k1 = _arr([b["constants"].obj])
            c("CSSetConstantBuffers", None, _C.c_uint, _C.c_uint, _C.c_void_p)(0, 1, cb)
        sh = prog.shader
        rb = [x for x, d in zip(b["buffer"], sh.buffers) if d[2] == "read"]
        wb = [x for x, d in zip(b["buffer"], sh.buffers) if d[2] != "read"]
        srv = [x.srv for x in rb] + [x.srv for x in b["texture"]]
        uav = [x.uav for x in wb] + [x.uav for x in b["image"]]
        if srv:
            sa, _k2 = _arr(srv)
            c("CSSetShaderResources", None, _C.c_uint, _C.c_uint, _C.c_void_p)(0, len(srv), sa)
        if uav:
            ua, _k3 = _arr(uav)
            c("CSSetUnorderedAccessViews", None, _C.c_uint, _C.c_uint, _C.c_void_p, _C.c_void_p)(0, len(uav), ua, None)
        if b["sampler"]:
            sm, _k4 = _arr([x.obj for x in b["sampler"]])
            c("CSSetSamplers", None, _C.c_uint, _C.c_uint, _C.c_void_p)(0, len(b["sampler"]), sm)
        c("Dispatch", None, _C.c_uint, _C.c_uint, _C.c_uint)(groups[0], groups[1], groups[2])
        c("ClearState", None)()
        self._removed("dispatch")

    def _removed(self, where):
        hr = com(self._dev, DEVICE["GetDeviceRemovedReason"], _C.c_long)()
        if hr < 0:
            raise GpuLostError("gpu.d3d11: device lost after %s (0x%08X)" % (where, hr & 0xFFFFFFFF))

    def barrier(self):
        pass                                                                   # D3D11 упорядочивает сам

    def resolve(self, src, dst, fmt, w, h):
        self._c("ResolveSubresource", None, _C.c_void_p, _C.c_uint, _C.c_void_p, _C.c_uint, _C.c_uint)(
            dst.obj, 0, src.obj, 0, _FMT[fmt][1])

    def copy_buffer(self, src, dst, size):
        self._c("CopyResource", None, _C.c_void_p, _C.c_void_p)(dst.obj, src.obj)

    def copy_texture(self, src, dst, fmt, w, h):
        self._c("CopySubresourceRegion", None, _C.c_void_p, _C.c_uint, _C.c_uint, _C.c_uint, _C.c_uint, _C.c_void_p,
                _C.c_uint, _C.c_void_p)(dst.obj, 0, 0, 0, 0, src.obj, 0, None)

    def finish(self):
        self._c("Flush", None)()

    def release(self, h):
        if self._dev is None:
            return
        for o in h.coms():
            release(o)

    def close(self):
        ctx, dev = self._ctx, self._dev
        if ctx is not None:
            com(ctx, CONTEXT["ClearState"], None)()
            com(ctx, CONTEXT["Flush"], None)()
        for st in self._states.values():
            release(st)
        self._states = {}
        if self._base is not None:
            for o in self._base.coms():
                release(o)
            self._base = None
        self._ctx = self._dev = None
        release(ctx)
        release(dev)


_dcomp = [None]


def _compiler():
    """D3DCompile системы (`d3dcompiler_47.dll`, Windows 10+)."""
    if _dcomp[0] is None:
        try:
            f = _C.WinDLL("d3dcompiler_47.dll").D3DCompile
        except OSError:
            raise GpuExecutionError("gpu.d3d11: no d3dcompiler_47.dll (Windows 10+)")
        f.argtypes = [_C.c_char_p, _C.c_size_t, _C.c_char_p, _C.c_void_p, _C.c_void_p, _C.c_char_p, _C.c_char_p,
                      _C.c_uint, _C.c_uint, _C.POINTER(_C.c_void_p), _C.POINTER(_C.c_void_p)]
        f.restype = _C.c_long
        _dcomp[0] = f
    return _dcomp[0]


def open_device(platform, software):
    """Устройство D3D11: `software` — WARP, иначе видеокарта. None — создать не удалось."""
    if platform != OS:
        raise GpuExecutionError("gpu.d3d11: a Windows backend, the door platform is %s" % (platform,))
    try:
        d3d = _C.WinDLL("d3d11.dll")
    except OSError:
        return None
    create = d3d.D3D11CreateDevice
    create.argtypes = [_C.c_void_p, _C.c_uint, _C.c_void_p, _C.c_uint, _C.c_void_p, _C.c_uint, _C.c_uint,
                       _C.POINTER(_C.c_void_p), _C.POINTER(_C.c_uint), _C.POINTER(_C.c_void_p)]
    create.restype = _C.c_long
    driver = _DRIVER_WARP if software else _DRIVER_HARDWARE
    dev, ctx, level = _C.c_void_p(), _C.c_void_p(), _C.c_uint()
    levels = (_C.c_uint * 2)(_FL_11_1, _FL_11_0)
    hr = create(None, driver, None, 0, _C.cast(levels, _C.c_void_p), 2, _SDK_VERSION,
                _C.byref(dev), _C.byref(level), _C.byref(ctx))
    if hr < 0:                                       # рантайм без 11_1 — просим только 11_0
        one = (_C.c_uint * 1)(_FL_11_0)
        hr = create(None, driver, None, 0, _C.cast(one, _C.c_void_p), 1, _SDK_VERSION,
                    _C.byref(dev), _C.byref(level), _C.byref(ctx))
    if hr < 0:
        return None
    d = _Device(dev, ctx, level.value, software)
    try:
        d._probe()
    except BaseException:
        d.close()
        raise
    if d.software != software:                       # просили видеокарту, а это Basic Render — не она
        d.close()
        return None
    return d
