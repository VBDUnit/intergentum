# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Кодеки модуля (арх §6, §9): форматы сцен ↔ рабочая форма `.m3d` и картинки с плавающей точкой EXR / HDR ↔ float-сырьё
картинок. Все — в пуле воркеров (`pool_only`: кодек — самый атакуемый код, в процессе системы ему не место).

- `decoder_model_<fmt>` — файл формата → `model/x-m3d`; отчёт кодека (что прочитано, что пропущено и почему: молчаливых
  пропусков у либы нет) — в мете результата `graphics3d.report` словарём `{'read': [[что, сколько]], 'skipped':
  [[что, почему]], 'warnings': [строки]}`; текст агенту из него собирает тул.
- `encoder_model_<fmt>` — `.m3d` → формат; многофайловые (glTF JSON, OBJ) отдают главный файл первым чанком, соседей
  (`.bin`, `.mtl`, картинки) — следующими чанками того же результата; такие — не рёбра маршрута (выход не один тип).
- `decoder_image_x_exr` / `decoder_image_vnd_radiance` — EXR / HDR → `image/bgra32f` (`gray32f` у одноканального);
  `encoder_image_*` — обратно. Кодеки micro3d до переезда в картинки (решение владельца 03.11).

Оси — общей либой масок (`micro3d_masks.files`): декодер кладёт прочитанное в новую сцену под контейнер масок
(`import_file`: glb / gltf / 3mf — под обёрткой с поворотом из осей файла), поэтому любая `.m3d` модуля — в осях масок,
как у тулов и скриптов фасада; кодер пишет `export_file` (контейнер на время записи повёрнут в оси файла). Сцена без
контейнера (её писала голая либа — уже в осях либы) пишется кодеком либы как есть.

Вход декодера — один чанк своего формата; внешних соседей (`.bin` у glTF JSON, `.mtl` и карты у OBJ) приносит
параметр `resources` (`{относительный путь: байты}`, их собирает тул `import_model`); чего нет, кодек называет в
отчёте пропущенным, встроенное (`data:` URI) читает сам. Параметр `into` — байты `.m3d`, в которую влить прочитанное
(иначе — новая сцена); `name` — имя прочитанного (обёртки) в сцене. Запас работы — у сцены (`Scene(limits=…)`): кодек
либы берёт его у неё."""
from kernel.multimodal import EXECUTION_POOL_ONLY, Decoder, Encoder, Field
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from modules.graphics3d import formats, rawimage
from modules.graphics3d.effectors.common import CODEC_COST, CODEC_DURATION, SCENE_REVISION_KEY, Micro3dSession, body, limits
from modules.graphics3d.effectors.common import find_node, multiplier_field
from modules.graphics3d.lib import micro3d
from modules.graphics3d.lib import micro3d_masks as masks
from modules.graphics3d.lib.micro3d.core.limits import Homeostasis
from modules.graphics3d.lib.micro3d.image import exr, hdr
from modules.graphics3d.lib.micro3d.io import common as io_common
from modules.graphics3d.lib.micro3d.io.m3d import decode_m3d, encode_m3d

REPORT_KEY = 'graphics3d.report'
#: Имя узла, под которым легло прочитанное (обёртка или корень прочитанного) — тулу для позы и ответа.
ROOT_KEY = 'graphics3d.root'
#: Имя файла соседа многофайлового формата, как его назвал кодер (`scene.bin`): главный файл ссылается на него этим
#: именем, тул даёт чанку тот же хвост.
FILE_NAME_KEY = 'graphics3d.file_name'

def report_value(report, caught, action='', path=''):
    """Отчёт кодека либы и предупреждения — значением меты (набор 078); `text` — он же по-английски словами масок
    (`codec_report`: «read …», «skipped: …»), как его видит агент у фасада."""
    value = {'read': [], 'skipped': [], 'warnings': caught.texts(), 'text': ''}
    if report is not None:
        value['read'] = [[str(what), int(count)] for what, count in report.read]
        value['skipped'] = [[str(what), str(why)] for what, why in report.skipped]
        value['text'] = str(masks.codec_report(report, action, path) or '')
    return value


def m3d_chunk(scene, report, caught, action='', path=''):
    chunk = DetachedBinaryChunk(encode_m3d(scene), type_hint=formats.M3D.hint, extension=formats.M3D.extensions[0])
    chunk.meta.set(AREA_SEMILOCAL, REPORT_KEY, report_value(report, caught, action, path))
    return chunk


class DecodeSession(Micro3dSession):
    """Файл формата `format` → `.m3d` в осях масок с отчётом кодека."""

    async def run(self, input, parameters, caught):
        fmt = formats.BY_NAME[parameters['format']]
        into = parameters.get('into') or b''
        scene = (decode_m3d(bytes(into), limits=limits(parameters)).scene if into
                 else micro3d.Scene(limits=limits(parameters)))
        cont = masks.container(scene)
        name = str(parameters.get('name') or '') or stem_of(input) or fmt.name
        root, report = masks.import_file(scene, await body(input), fmt.lib,
                                         resources=dict(parameters.get('resources') or {}), name=name, container=cont,
                                         smoothing=parameters.get('smoothing'))
        if root is not None and (parameters.get('location') or parameters.get('rotation')):
            place(scene, root, parameters.get('location'), parameters.get('rotation'))
        chunk = m3d_chunk(scene, report, caught, 'read', str(getattr(input, 'visible_name', '') or fmt.title))
        if into:
            chunk.meta.set(AREA_SEMILOCAL, SCENE_REVISION_KEY, True)
        if root is not None:
            chunk.meta.set(AREA_SEMILOCAL, ROOT_KEY, str(root.name))
        return chunk


def place(scene, node, location, rotation):
    """Поза прочитанного в осях масок: перенос — на место, поворот (Эйлер XYZ, радианы) — поверх поворота осей
    файла у обёртки."""
    pose = masks.Pose.read(node)
    if location:
        pose.location = tuple(float(value) for value in location)
    if rotation:
        pose.quat = masks.quat_mul(masks.euler_to_quat(tuple(float(value) for value in rotation)),
                                   pose.mask_rotation())
    with scene.edit():
        pose.apply(scene)


def stem_of(chunk):
    """Видимое имя чанка без расширения (`chair.glb` → `chair`); без имени — пусто."""
    name = str(getattr(chunk, 'visible_name', '') or '')
    return name.rsplit('.', 1)[0] if '.' in name else name


class EncodeSession(Micro3dSession):
    """`.m3d` → файл формата `format` (многофайловый — главный первым, соседи следом)."""

    action = 'Export'

    async def run(self, input, parameters, caught):
        fmt = formats.BY_NAME[parameters['format']]
        scene = decode_m3d(await body(input), limits=limits(parameters)).scene
        options = {name: parameters[name] for name in masks.EXPORT_OPTIONS.get(fmt.lib, ())}
        if options.get('unit') == '':
            options['unit'] = None
        cont = masks.container(scene, create=False)
        node_name = str(parameters.get('node') or '')
        node = find_node(scene, cont, node_name) if node_name else None
        if fmt.lib == 'm3d' and node is None:
            return m3d_chunk(scene, None, caught)
        file_name = str(parameters.get('name') or '') or 'scene'
        report = None
        if fmt.lib in ('glb', 'stl', '3mf', 'ply'):
            report = options['report'] = io_common.Report()
        if cont is not None:
            written = masks.export_file(scene, fmt.lib, node=node, name=file_name, container=cont, **options)
        elif fmt.lib == 'm3d':
            written = encode_m3d(scene, node=node)
        else:
            if fmt.lib in ('gltf', 'obj'):
                options['name'] = file_name
            written = io_common.FORMATS[fmt.lib].encode(scene, node=node, **options) if node is not None else \
                io_common.FORMATS[fmt.lib].encode(scene, **options)
        if isinstance(written, (bytes, bytearray)):
            chunk = DetachedBinaryChunk(bytes(written), type_hint=fmt.hint, extension=fmt.extensions[0])
            chunk.meta.set(AREA_SEMILOCAL, REPORT_KEY, report_value(report, caught, 'written', file_name))
            return chunk
        out = []
        for name in [written.main] + sorted(name for name in written.files if name != written.main):
            extension = name.rsplit('.', 1)[-1].lower() if '.' in name else 'bin'
            hint = fmt.hint if name == written.main else formats.NEIGHBOUR_HINTS.get('.' + extension,
                                                                                     'application/octet-stream')
            chunk = DetachedBinaryChunk(bytes(written.files[name]), type_hint=hint, extension=extension)
            if name == written.main:
                chunk.meta.set(AREA_SEMILOCAL, REPORT_KEY, report_value(written.report, caught, 'written', name))
                if not fmt.files and len(written.files) == 1:
                    return chunk
            chunk.meta.set(AREA_SEMILOCAL, FILE_NAME_KEY, str(name))
            out.append(chunk)
        return out


class PictureDecodeSession(Micro3dSession):
    """EXR / HDR → float-сырьё картинок."""

    async def run(self, input, parameters, caught):
        h = Homeostasis(limits(parameters))
        data = await body(input)
        image = exr.decode_exr(data, h) if parameters['format'] == formats.EXR.name else hdr.decode_hdr(data, h)
        return rawimage.to_chunk(image, source_format=formats.BY_NAME[parameters['format']].extensions[0])


class PictureEncodeSession(Micro3dSession):
    """Float-сырьё картинок → EXR (half или float) / HDR."""

    async def run(self, input, parameters, caught):
        h = Homeostasis(limits(parameters))
        width, height, planes = rawimage.planes(input, await body(input))
        if parameters['format'] == formats.EXR.name:
            data = exr.encode_exr(width, height, planes, h, pixel_type=parameters['pixel_type'])
            return DetachedBinaryChunk(data, type_hint=formats.EXR.hint, extension='exr')
        if 'Y' in planes:
            flat = planes['Y']
            channels = 1
        else:
            flat = [0.0] * (width * height * 3)
            flat[0::3], flat[1::3], flat[2::3] = planes['R'], planes['G'], planes['B']
            channels = 3
        return DetachedBinaryChunk(hdr.encode_hdr(width, height, channels, flat, h), type_hint=formats.HDR.hint,
                                   extension='hdr')


def effectors(settings):
    """Паспорта кодеков (порядок канона: декодеры → кодеры)."""
    multiplier = multiplier_field(settings.limits.multiplier)
    made = []
    decoder_fields = (Field('into', 'bytes', default=b''), Field('name', 'str', default=''),
                      Field('resources', 'dict', default={}), Field('location', 'list', default=[]),
                      Field('rotation', 'list', default=[]))
    for fmt in formats.MODELS:
        if fmt is formats.M3D or not fmt.readable:
            continue
        fields = decoder_fields
        if fmt is formats.OBJ:
            fields += (Field('smoothing', 'str', default='number'),)
        made.append(Decoder(name=f'decoder_model_{fmt.name}', session=DecodeSession, input_types=(fmt.hint,),
                            output_types=(formats.M3D.hint,), execution=EXECUTION_POOL_ONLY,
                            parameters=(Field('format', 'str', default=fmt.name), multiplier) + fields,
                            routable=not fmt.exchange_only, lossy=fmt.lossy_read, cost=CODEC_COST,
                            max_duration=CODEC_DURATION))
    encoder_fields = (Field('node', 'str', default=''), Field('name', 'str', default=''))
    options = {
        'bake_size': Field('bake_size', 'int', default=1024),
        'smoothing': Field('smoothing', 'str', default='number'),
        'binary': Field('binary', 'bool', default=True),
        'triangles': Field('triangles', 'bool', default=False),
        'unit': Field('unit', 'str', default=''),
    }
    for fmt in formats.MODELS:
        if fmt is formats.M3D or not fmt.writable:
            continue
        fields = encoder_fields + tuple(options[key] for key in masks.EXPORT_OPTIONS.get(fmt.lib, ()))
        neighbours = tuple(sorted(set(formats.NEIGHBOUR_HINTS.values()))) if fmt.files else ()
        made.append(Encoder(name=f'encoder_model_{fmt.name}', session=EncodeSession, input_types=(formats.M3D.hint,),
                            output_types=(fmt.hint,) + neighbours, execution=EXECUTION_POOL_ONLY,
                            parameters=(Field('format', 'str', default=fmt.name), multiplier) + fields,
                            routable=not (fmt.files or fmt.exchange_only), lossy=True, cost=CODEC_COST,
                            max_duration=CODEC_DURATION,
                            lossless_compression=False, lossy_compression=False))
    for fmt in formats.PICTURES:
        made.append(Decoder(name=f'decoder_image_{fmt.name}', session=PictureDecodeSession, input_types=(fmt.hint,),
                            output_types=rawimage.FLOAT_HINTS, execution=EXECUTION_POOL_ONLY,
                            parameters=(Field('format', 'str', default=fmt.name), multiplier),
                            routable=True, lossy=False, cost=CODEC_COST, max_duration=CODEC_DURATION))
    made.append(Encoder(name='encoder_image_x_exr', session=PictureEncodeSession, input_types=rawimage.FLOAT_HINTS,
                        output_types=(formats.EXR.hint,), execution=EXECUTION_POOL_ONLY,
                        parameters=(Field('format', 'str', default=formats.EXR.name), multiplier,
                                    Field('pixel_type', 'str', default='float')),
                        routable=True, lossy=False, cost=CODEC_COST, max_duration=CODEC_DURATION,
                        lossless_compression=True, lossy_compression=True))
    made.append(Encoder(name='encoder_image_vnd_radiance', session=PictureEncodeSession,
                        input_types=rawimage.FLOAT_HINTS, output_types=(formats.HDR.hint,),
                        execution=EXECUTION_POOL_ONLY,
                        parameters=(Field('format', 'str', default=formats.HDR.name), multiplier),
                        routable=True, lossy=True, cost=CODEC_COST, max_duration=CODEC_DURATION,
                        lossless_compression=False, lossy_compression=True))
    return made
