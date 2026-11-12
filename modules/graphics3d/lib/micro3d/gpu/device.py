# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""gpu.device — контракт слоя «GPU ОС» (`АРХ_GPU_ОС.md` §2.1): открыть устройство видеокарты этой ОС
(или программный запас того же API), его сведения и правила работы с ним.

    gpu_open(prefer="hardware", process=None) → Device | None   (None — открыть нечего; process — §4)
    Device.backend     → "d3d11" | "gl" | "metal"
    Device.software    → bool                        (WARP / llvmpipe)
    Device.caps        → name, version, max_texture, max_samples, float_targets, int_targets,
                         compute: max_group (x, y, z), max_group_threads, shared_bytes, max_groups (x, y, z)
    Device.convention  → clip_z (0, 1) | (-1, 1); origin "top" | "bottom"
    Device.close()
    gpu_limits()   → {"max_bytes": …, "timeout": …}   (потолки GPU — от двери хоста)
    gpu_isolated() → bool                            (вызывающий уже в песочнице — GPU в этом процессе)

Мир — только через дверь хоста (`core.host`): платформа — `platform()`, разрешение — необязательный
`gpu_allowed()`, потолок — `gpu_limits()`, песочница — `gpu_isolated()`. Бэкенд выбирается по
платформе двери (`win` → d3d11, `linux` → gl, `darwin` → metal); каждый бэкенд на чужой ОС
отказывает сразу, до загрузки библиотек. Бэкенды — файлы внешней среды, импортируются здесь только
внутри функции (лениво).
"""
from ..core.errors import LimitExceededError, MalformedError
from ..core.limits import _builder_h
from ..core.host import host_call
from .shader import Shader

#: платформа двери → бэкенд
BACKEND_OF = {"win": "d3d11", "linux": "gl", "darwin": "metal"}
#: потолок памяти GPU, если дверь его не задала (АРХ §5)
DEFAULT_MAX_BYTES = 1 << 30
#: программное устройство (WARP, llvmpipe) медленнее во столько раз: таймауты процесса GPU и оценки цены кадра
#: у потребителей (АРХ §5; замер слоя O6)
SOFTWARE_K = 8
#: срок ответа процесса GPU на одну команду, если дверь его не задала, с (у программного — ×K, АРХ §5)
DEFAULT_TIMEOUT = 60.0
#: ключи сведений устройства — у каждого бэкенда все (гейт `test_gpu_os`)
CAPS_KEYS = ("name", "version", "max_texture", "max_samples", "float_targets", "int_targets", "compute")
COMPUTE_KEYS = ("max_group", "max_group_threads", "shared_bytes", "max_groups")
#: форматы текстур слоя: имя → (байт на пиксель, вид: float | uint | depth)
FORMATS = {"rgba8": (4, "float"), "rgba8_srgb": (4, "float"), "rgba16f": (8, "float"), "rgba32f": (16, "float"),
           "r32ui": (4, "uint"), "r32f": (4, "float"), "depth32f": (4, "depth")}
BUFFER_KINDS = ("storage", "constant", "index")
#: одна команда вычислений — не больше стольких групп по каждой оси (низ пределов API)
MAX_GROUPS_PER_CALL = 65535
#: GLOBAL_ID — uint: групп × размер группы по оси не больше стольких потоков
MAX_THREADS_PER_AXIS = 1 << 32


def _pay(h, *sizes, work=0.0):
    """Плата слоя ДО вызова бэкенда (АРХ §5, канон §20): пол + упорство за вызов; разрядность
    каждого размера — `bits_cost` до арифметики над ним; величина работы — отдельной каплей.
    Существо — потребителя (`h=`), нет — своё на вызов. Возвращает существо (порции dispatch)."""
    h = _builder_h(h)
    h.stress()
    for n in sizes:
        if n > 0:
            h.bits_cost(int(n), 30)
    if work > 0:
        h.stress_amount(work)
    return h


class Resource:
    """Ресурс устройства (буфер, текстура, сэмплер, программа): `release()` отпускает его в API."""

    def __init__(self, device, handle, nbytes):
        self._device = device
        self._h = handle
        self.nbytes = nbytes

    @property
    def released(self):
        return self._h is None

    def handle(self):
        if self._h is None:
            raise MalformedError("the GPU resource is already released")
        if self._device.closed:
            raise MalformedError("the GPU device is closed")
        return self._h

    def release(self):
        h, self._h = self._h, None
        if h is not None:
            self._device._forget(self, h)


class Buffer(Resource):
    def __init__(self, device, handle, size, kind, stride):
        Resource.__init__(self, device, handle, size)
        self.size, self.kind, self.stride = size, kind, stride


class Texture(Resource):
    def __init__(self, device, handle, fmt, width, height, levels, samples, target, storage, nbytes):
        Resource.__init__(self, device, handle, nbytes)
        self.format, self.width, self.height = fmt, width, height
        self.levels, self.samples, self.target, self.storage = levels, samples, target, storage


class Sampler(Resource):
    pass


class Program(Resource):
    def __init__(self, device, handle, shader):
        Resource.__init__(self, device, handle, 0)
        self.shader = shader


class Device:
    """Открытое устройство слоя. Бэкенд держит ресурсы API; `close()` их отпускает (повторно — ничего).
    Сведения (`caps`, `convention`) — копии: правка снаружи бэкенд не трогает."""

    def __init__(self, impl):
        self._impl = impl
        self.backend = impl.backend
        self.software = bool(impl.software)
        self.caps = dict(impl.caps)
        self.caps["compute"] = dict(impl.caps["compute"])
        self.convention = dict(impl.convention)

        self._live = {}                      # id(ресурс) → ресурс: учёт байтов и отпускание при close
        self._bytes = 0
        self._max_bytes = gpu_limits()["max_bytes"]

    @property
    def closed(self):
        return self._impl is None

    @property
    def live(self):
        """Живых ресурсов слоя на устройстве (гейт утечек)."""
        return len(self._live)

    def close(self):
        for r in list(self._live.values()):
            r.release()
        impl, self._impl = self._impl, None
        if impl is not None:
            impl.close()

    def _impl_or_raise(self):
        if self._impl is None:
            raise MalformedError("the GPU device is closed")
        return self._impl

    def _charge(self, nbytes):
        """Потолок памяти GPU (`gpu_limits`) — до создания ресурса (АРХ §5)."""
        if self._bytes + nbytes > self._max_bytes:
            raise LimitExceededError("GPU: resource of %d bytes exceeds the ceiling %d (used %d)" % (
                nbytes, self._max_bytes, self._bytes))

    def _keep(self, r):
        self._live[id(r)] = r
        self._bytes += r.nbytes
        return r

    def _forget(self, r, h):
        if self._live.pop(id(r), None) is not None:
            self._bytes -= r.nbytes
        if self._impl is not None:
            self._impl.release(h)

    # ── ресурсы ──────────────────────────────────────────────────────────────
    def buffer(self, data, kind="storage", stride=16, h=None):
        """Буфер: `data` — байты или размер (нули). kind: storage (шаг 4 | 16 байт; вершины —
        вытягиванием из него, АРХ §2.4) | constant (размер кратен 16) | index (uint32)."""
        h = _pay(h)                              # пол до всего (канон §1); разрядность — до арифметики (§14)
        impl = self._impl_or_raise()
        if kind not in BUFFER_KINDS:
            raise MalformedError("buffer: kind — %s" % " | ".join(BUFFER_KINDS))
        if isinstance(data, int) and not isinstance(data, bool):
            size, payload = data, None
            _pay(h, size)
        else:
            _pay(h, len(data))
            payload = bytes(data)
            size = len(payload)
        stride = {"storage": stride, "constant": 16, "index": 4}[kind]
        if stride not in (4, 16):
            raise MalformedError("buffer: storage stride — 4 or 16 bytes")
        if size <= 0 or size % stride:
            raise MalformedError("buffer: size %d — greater than 0 and a multiple of %d" % (size, stride))
        _pay(h, size, work=size / 4096.0)
        self._charge(size)
        return self._keep(Buffer(self, impl.buffer_create(size, kind, stride, payload), size, kind, stride))

    def write(self, buf, data, offset=0, h=None):
        h = _pay(h)
        _pay(h, len(data), work=len(data) / 4096.0)
        if not isinstance(offset, int) or isinstance(offset, bool):
            raise MalformedError("write: the offset is an integer")
        _pay(h, abs(offset))                     # разрядность смещения — до offset + len
        data = bytes(data)
        if not isinstance(buf, Buffer) or offset < 0 or offset + len(data) > buf.size or offset % 4:
            raise MalformedError("write: a layer buffer, offset a multiple of 4, data within it")
        if buf.kind == "constant" and (offset or len(data) != buf.size):
            raise MalformedError("write: a constant buffer is written whole")
        self._impl_or_raise().buffer_write(buf.handle(), data, offset)

    def texture(self, fmt, width, height, data=None, mips=False, samples=1, target=False, storage=False, h=None):
        """Текстура 2D. `data` — уровень 0 строками сверху вниз, плотно; `mips` — полная цепочка
        (`generate_mips`); `samples` > 1 — MSAA (только цель, сводится `resolve`); `target` — цель
        растра; `storage` — запись из вычислений (IMAGE_STORE)."""
        h = _pay(h)
        impl = self._impl_or_raise()
        if fmt not in FORMATS:
            raise MalformedError("texture: format — %s" % " | ".join(FORMATS))
        bpp, kind = FORMATS[fmt]
        mt = self.caps["max_texture"]
        if not all(isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= mt for v in (width, height)):
            raise MalformedError("texture: size 1…%d" % mt)
        if samples not in (1, 2, 4, 8) or samples > self.caps["max_samples"]:
            raise MalformedError("texture: samples 1 | 2 | 4 | 8, at most %d" % self.caps["max_samples"])
        if samples > 1 and (mips or storage or data is not None or not target):
            raise MalformedError("texture: MSAA — only a raster target, without mips, data or writes")
        if storage and fmt not in ("rgba8", "rgba16f", "rgba32f", "r32ui"):
            raise MalformedError("texture: compute writes — rgba8 | rgba16f | rgba32f | r32ui")
        if kind == "depth" and (storage or mips):
            raise MalformedError("texture: depth — without mips and writes")
        if kind == "uint" and mips:
            raise MalformedError("texture: integer — without mips")
        levels = max(width, height).bit_length() if mips else 1
        nbytes = width * height * bpp * samples * (2 if mips else 1)
        _pay(h, nbytes, work=nbytes / 4096.0)
        payload = None
        if data is not None:
            payload = bytes(data)
            if len(payload) != width * height * bpp:
                raise MalformedError("texture: %d bytes of data, expected %d" % (len(payload), width * height * bpp))
        self._charge(nbytes)
        h = impl.texture_create(fmt, width, height, levels, samples, bool(target), bool(storage), payload)
        return self._keep(Texture(self, h, fmt, width, height, levels, samples, bool(target), bool(storage), nbytes))

    def generate_mips(self, tex, h=None):
        h = _pay(h)
        if not isinstance(tex, Texture) or tex.levels < 2:
            raise MalformedError("generate_mips: a texture with mips=True")
        _pay(h, work=tex.nbytes / 4096.0)
        self._impl_or_raise().texture_mips(tex.handle())

    def sampler(self, filter="linear", address="repeat", mips=True, h=None):
        _pay(h)
        if filter not in ("linear", "nearest") or address not in ("repeat", "clamp"):
            raise MalformedError("sampler: filter — linear | nearest; address — repeat | clamp")
        return self._keep(Sampler(self, self._impl_or_raise().sampler_create(filter, address, bool(mips)), 0))

    def program(self, shader, h=None):
        """Программа из общего источника (`gpu.shader.Shader`); диалект выбирает бэкенд."""
        _pay(h, work=64.0)                   # сборка компилятором ОС — тяжёлый, но ограниченный вызов
        if not isinstance(shader, Shader):
            raise MalformedError("program: a gpu.shader.Shader is needed")
        if shader.kind == "compute":
            g = shader.group
            mg = self.caps["compute"]["max_group"]
            if g[0] * g[1] * g[2] > self.caps["compute"]["max_group_threads"] or any(a > b for a, b in zip(g, mg)):
                raise MalformedError("program: group %s exceeds the device limits %s / %d threads" % (
                    g, mg, self.caps["compute"]["max_group_threads"]))
            shared = sum(n * 4 for _nm, _t, n in shader.shared)
            if shared > self.caps["compute"]["shared_bytes"]:
                raise MalformedError("program: shared memory %d bytes exceeds %d" % (shared, self.caps["compute"]["shared_bytes"]))
        return self._keep(Program(self, self._impl_or_raise().program_create(shader), shader))

    # ── команды ──────────────────────────────────────────────────────────────
    def _bind(self, prog, bind):
        """Привязки по имени → по классам и номерам (`Shader.layout`)."""
        lay = prog.shader.layout()
        extra = set(bind) - set(lay)
        if extra:
            raise MalformedError("bindings: the shader has no %s" % sorted(extra))
        out = {"constants": None, "buffer": [], "texture": [], "image": [], "sampler": []}
        need = {"buffer": Buffer, "texture": Texture, "image": Texture, "sampler": Sampler, "constants": Buffer}
        for name, (cls, idx) in sorted(lay.items(), key=lambda kv: (kv[1][0], kv[1][1])):
            obj = bind.get(name)
            if not isinstance(obj, need[cls]):
                raise MalformedError("bindings: %s — needs %s" % (name, need[cls].__name__))
            if cls == "constants":
                if obj.kind != "constant" or obj.size < prog.shader.constants_size():
                    raise MalformedError("bindings: constants — a constant buffer of at least %d bytes" % prog.shader.constants_size())
                out["constants"] = obj.handle()
            else:
                if cls == "buffer" and obj.kind != "storage":
                    raise MalformedError("bindings: %s — a storage buffer" % name)
                if cls == "image" and not obj.storage:
                    raise MalformedError("bindings: %s — a texture with storage=True" % name)
                if cls == "texture" and obj.samples > 1:
                    raise MalformedError("bindings: %s — MSAA is not readable by a shader (resolve first)" % name)
                out[cls].append(obj.handle())
        return out

    def draw(self, prog, colors, depth=None, count=3, instances=1, index=None, bind=None, clear=None,
             clear_depth=None, depth_test=False, depth_write=False, blend=None, cull="none", h=None):
        """Отрисовка треугольников в цели `colors` (+ `depth`). `count` вершин (или индексов при
        `index`), `instances` копий. `clear` — цвет очистки (на все цели) или список по целям; None —
        без очистки. blend: None | "alpha" (альфа цели — a + (1 − a)·d) | "add"; cull: none | back | front (лицо — против часовой
        в NDC)."""
        h = _pay(h)
        if not isinstance(prog, Program) or prog.shader.kind != "raster":
            raise MalformedError("draw: a raster program")
        colors = list(colors)
        if len(colors) != len(prog.shader.outputs) or not all(isinstance(c, Texture) and c.target for c in colors):
            raise MalformedError("draw: %d targets (as the shader outputs), each a texture(target=True)" % len(prog.shader.outputs))
        for c, o in zip(colors, prog.shader.outputs):
            if FORMATS[c.format][1] == "depth" or (FORMATS[c.format][1] == "uint") != (o == "uint4"):
                raise MalformedError("draw: target %s does not fit output %s" % (c.format, o))
        w, ht, ns = colors[0].width, colors[0].height, colors[0].samples
        if depth is not None and (not isinstance(depth, Texture) or depth.format != "depth32f" or not depth.target):
            raise MalformedError("draw: depth — texture('depth32f', target=True)")
        if any((t.width, t.height, t.samples) != (w, ht, ns) for t in colors + ([depth] if depth else [])):
            raise MalformedError("draw: targets of one size and sample count")
        if blend not in (None, "alpha", "add") or cull not in ("none", "back", "front"):
            raise MalformedError("draw: blend — None | alpha | add; cull — none | back | front")
        if not (isinstance(count, int) and count >= 0 and isinstance(instances, int) and instances >= 1):
            raise MalformedError("draw: count ≥ 0, instances ≥ 1")
        _pay(h, count, instances)                # разрядность — до count·4, count·instances
        if index is not None and (not isinstance(index, Buffer) or index.kind != "index" or count * 4 > index.size):
            raise MalformedError("draw: index — an index buffer of at least count·4 bytes")
        if clear is not None:
            clear = [tuple(clear)] * len(colors) if not isinstance(clear[0], (tuple, list)) else [tuple(c) for c in clear]
            if len(clear) != len(colors) or any(len(c) != 4 for c in clear):
                raise MalformedError("draw: clear — (r, g, b, a) or one per target")
            # очистка цели uint у D3D11 идёт через float32: значения — целые 0…2²⁴ (точны у всех бэкендов)
            for c, cc in zip(colors, clear):
                if FORMATS[c.format][1] == "uint" and any(
                        isinstance(v, bool) or v != int(v) or not 0 <= v <= (1 << 24) for v in cc):
                    raise MalformedError("draw: clear of a uint target — integers 0…2²⁴ (D3D11 clears through float32)")
        verts, px = count * instances, w * ht * ns * len(colors)
        _pay(h, verts, px, work=verts / 16.0 + px / 256.0)
        b = self._bind(prog, bind or {})
        self._impl_or_raise().draw(prog.handle(), [(c.handle(), c.format) for c in colors],
                                   depth.handle() if depth else None, count, instances,
                                   index.handle() if index else None, b, clear, clear_depth,
                                   bool(depth_test), bool(depth_write), blend, cull, w, ht)

    def dispatch(self, prog, groups, bind=None, chunk=None, h=None):
        """Вычисления: `groups` (x, y, z) групп. Слой режет большое на команды не больше `chunk`
        групп по x (и 65535 по каждой оси) — под сторожа ОС за долгие команды (АРХ §5); шейдер этого
        не видит: GLOBAL_ID и GROUP_ID — сквозные."""
        h = _pay(h)
        if not isinstance(prog, Program) or prog.shader.kind != "compute":
            raise MalformedError("dispatch: a compute program")
        g = tuple(groups)
        if len(g) != 3 or not all(isinstance(v, int) and v >= 0 for v in g):
            raise MalformedError("dispatch: groups — (x, y, z) integers ≥ 0")
        _pay(h, *g)                              # разрядность — до групп × размер группы
        cx = MAX_GROUPS_PER_CALL if chunk is None else chunk
        if not isinstance(cx, int) or not 1 <= cx <= MAX_GROUPS_PER_CALL:
            raise MalformedError("dispatch: chunk — 1…%d" % MAX_GROUPS_PER_CALL)
        gs = prog.shader.group
        if any(n * a > MAX_THREADS_PER_AXIS for n, a in zip(g, gs)):
            raise MalformedError("dispatch: groups × group size per axis — at most 2³² threads (GLOBAL_ID is uint)")
        threads = g[0] * g[1] * g[2] * gs[0] * gs[1] * gs[2]
        hh = _pay(h, threads, work=threads / 256.0)
        b = self._bind(prog, bind or {})
        impl = self._impl_or_raise()
        ph = prog.handle()
        for z0 in range(0, g[2], MAX_GROUPS_PER_CALL):
            for y0 in range(0, g[1], MAX_GROUPS_PER_CALL):
                for x0 in range(0, g[0], cx):
                    part = (min(cx, g[0] - x0), min(MAX_GROUPS_PER_CALL, g[1] - y0), min(MAX_GROUPS_PER_CALL, g[2] - z0))
                    hh.stress()                  # пол + упорство за каждую порцию — до команды
                    impl.dispatch(ph, part, (x0, y0, z0), b)

    def barrier(self, h=None):
        """Записи вычислений видны следующим командам (слой ставит его и сам после каждой команды)."""
        _pay(h)
        self._impl_or_raise().barrier()

    def resolve(self, src, dst, h=None):
        """Свести MSAA-цель `src` в обычную `dst` того же формата и размера."""
        h = _pay(h)
        if not (isinstance(src, Texture) and isinstance(dst, Texture) and src.samples > 1 and dst.samples == 1
                and (src.format, src.width, src.height) == (dst.format, dst.width, dst.height)
                and FORMATS[src.format][1] == "float"):
            raise MalformedError("resolve: MSAA → plain, the same color format and size")
        _pay(h, work=src.nbytes / 4096.0)
        self._impl_or_raise().resolve(src.handle(), dst.handle(), src.format, src.width, src.height)

    def copy(self, src, dst, h=None):
        """Копия буфер → буфер (одного размера) или текстура → текстура (того же формата и размера)."""
        h = _pay(h)
        impl = self._impl_or_raise()
        if isinstance(src, Resource):
            _pay(h, work=src.nbytes / 4096.0)
        if isinstance(src, Buffer) and isinstance(dst, Buffer) and src.size == dst.size:
            impl.copy_buffer(src.handle(), dst.handle(), src.size)
        elif isinstance(src, Texture) and isinstance(dst, Texture) and src.samples == dst.samples == 1 and \
                (src.format, src.width, src.height) == (dst.format, dst.width, dst.height):
            impl.copy_texture(src.handle(), dst.handle(), src.format, src.width, src.height)
        else:
            raise MalformedError("copy: buffers of one size or textures of one format and size (without MSAA)")

    def read(self, res, h=None):
        """Байты ресурса: буфер — целиком; текстура — уровень 0 строками СВЕРХУ ВНИЗ, плотно.
        Кортизол — байты результата в нашей памяти, до выделения (АРХ §5)."""
        h = _pay(h)
        impl = self._impl_or_raise()
        if isinstance(res, Buffer):
            n = res.size
        elif isinstance(res, Texture):
            if res.samples > 1:
                raise MalformedError("read: MSAA is not readable (resolve first)")
            n = res.width * res.height * FORMATS[res.format][0]
        else:
            raise MalformedError("read: a layer buffer or texture")
        hh = _pay(h, n, work=n / 4096.0)
        with hh.scope():
            hh.charge(n)
            if isinstance(res, Buffer):
                return impl.buffer_read(res.handle(), res.size)
            return impl.texture_read(res.handle(), res.format, res.width, res.height)

    def finish(self, h=None):
        """Дождаться конца всех команд."""
        _pay(h)
        self._impl_or_raise().finish()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def __repr__(self):
        return "Device(%s%s: %s)" % (self.backend, ", software" if self.software else "", self.caps.get("name"))


def backend_name(platform):
    """Имя бэкенда платформы двери или None (ОС без бэкенда)."""
    return BACKEND_OF.get(platform)


def _backend(name):
    """Модуль бэкенда — лениво: файл внешней среды грузится только здесь и только нужный."""
    if name == "d3d11":
        from . import d3d11 as mod
    elif name == "gl":
        from . import gl as mod
    elif name == "metal":
        from . import metal as mod
    else:
        return None
    return mod


def gpu_open(prefer="hardware", process=None):
    """Открыть устройство: `hardware` — видеокарта, нет её — программный режим того же API;
    `software` — только программный (проверка запасного пути). None — открыть нечего (дверь
    запретила, ОС без бэкенда, ни видеокарты, ни программного запаса).

    `process`: True — драйвер в отдельном процессе GPU (`gpu.process`, АРХ §4): его падение или
    зависание — `GpuLostError`, процесс вызывающего цел; False — в этом процессе; None (умолчание) —
    отдельный, если вызывающий не сидит уже в песочнице (`gpu_isolated()`)."""
    if prefer not in ("hardware", "software"):
        raise MalformedError("gpu_open: prefer — hardware | software")
    if process not in (None, True, False):
        raise MalformedError("gpu_open: process — None | True | False")
    if not host_call("gpu_allowed", default=True):
        return None
    platform = host_call("platform", default=None)
    mod = _backend(backend_name(platform))
    if mod is None:
        return None
    if process is None:
        process = not gpu_isolated()
    timeout = gpu_limits()["timeout"]
    for software in ((False, True) if prefer == "hardware" else (True,)):
        if process:
            from . import process as remote
            impl = remote.open_remote(platform, software, timeout)
        else:
            impl = mod.open_device(platform, software)
        if impl is not None:
            return Device(impl)
    return None


def gpu_limits():
    """Потолки GPU от двери (`gpu_limits()` → {"max_bytes": …, "timeout": …}), иначе умолчания слоя:
    память устройства в байтах и срок ответа процесса GPU на одну команду в секундах (АРХ §5)."""
    got = host_call("gpu_limits", default=None) or {}
    mb = got.get("max_bytes", DEFAULT_MAX_BYTES)
    if not isinstance(mb, int) or isinstance(mb, bool) or mb <= 0:
        raise MalformedError("gpu_limits: max_bytes — an integer > 0")
    to = got.get("timeout", DEFAULT_TIMEOUT)
    if isinstance(to, bool) or not isinstance(to, (int, float)) or not 0 < to <= 3600:
        raise MalformedError("gpu_limits: timeout — seconds, 0 < t ≤ 3600")
    return {"max_bytes": mb, "timeout": float(to)}


def gpu_isolated():
    """Вызывающий уже сидит в песочнице (дверь `gpu_isolated()`) — GPU работает в этом процессе."""
    return bool(host_call("gpu_isolated", default=False))
