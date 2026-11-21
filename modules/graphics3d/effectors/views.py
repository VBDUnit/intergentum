# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""«Первый взгляд» на сцену для модели (арх §6.2, §9): два маршрутизируемых конвертера — с каждой подсказки 3D.

- `converter_model_views` → `image/bgra8`: шесть ортографических видов и перспектива коллажем, мягкий AO,
  разметка поверхностей или тел (`[views].markup_level`; цвета и
  подписи — те же, что в отчётах и на тестовом рендере), сверху — видимое имя файла; GPU с резервом сканлайна,
  стандартным светом. Дальше
  картинку доводит до модели модуль картинок (повторный прогон политики инференса; этот модуль о нём не знает).
- `converter_model_ascii_views` → `text/plain`: ASCII-виды с ракурсов `[ascii_views].views`, над каждым — подпись
  ракурса, сверху — видимое имя файла.

Почему маршрутизируемые (арх §6.2): без них модель не знает, что в файле, пока не позовёт тул; выход ограничен
независимо от входа (картинка — ограниченная сетка 4×2 с подписями, текст — ракурсы × столбцы × строки), работа растёт с
треугольниками, но её держит вегетативный запас либы (непосильное отказывает до начала).

Оси и виды — общей либой масок (`micro3d_masks`): виды названы и направлены как в Blender; сцена с контейнером масок
(её писали тулы или скрипты фасада, файл чужого формата кладётся под него при чтении) на время рендера
поворачивается в оси либы; `.m3d` без контейнера (её писала голая либа) — уже в осях либы."""
import contextlib
import math

from kernel.entities.chunks import TextChunk
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.multimodal import EXECUTION_POOL_ONLY, Converter, EffectorInputError, Field
from modules.graphics3d import formats, rawimage
from modules.graphics3d.limits import VIEWPORT_SIDE
from modules.graphics3d.effectors.common import CODEC_DURATION, Micro3dSession, body, limits, multiplier_field, renderer
from modules.graphics3d.lib import micro3d
from modules.graphics3d.lib import micro3d_masks as masks
from modules.graphics3d.lib.micro3d.io.m3d import decode_m3d
from modules.graphics3d.lib.micro3d.core.names import MIN_LABEL_CAP
from modules.graphics3d.lib.micro3d.render.labels import LABEL_KEGL
from modules.graphics3d.lib.micro3d.render.overlay import Wire
from modules.graphics3d.lib.micro3d.render.views import VIEW_LABEL_CAP
from modules.graphics3d.lib.micro3d.scene.entity import is_geometry

MANIFEST_KEY = 'graphics3d.manifest'
#: Видимое имя сцены, чью картинку видов несёт чанк (арх §15; сжатие ставит её на место старой версии, §6.3).
VIEWS_OF_KEY = 'graphics3d.views_of'
#: CANON-QUESTION: согласованное ТЗ 18.11: шесть ортографических + перспектива, мягкий AO на всех семи.
PICTURE_VIEWS = masks.SIX
#: Согласованная обычная сетка из восьми одинаковых ячеек, последняя пустая.
PICTURE_COLUMNS, PICTURE_ROWS = 4, 2
#: Reference score: six 256 px scanline views without AO (also the unchanged ASCII estimate).
VIEWS_COST = 400


def scene_of(data, hint, parameters, *, scene_limits=None):
    """Байты чанка сцены → сцена либы: `.m3d` — без потерь, прочие форматы — под контейнер масок (`import_file`, оси
    файла — как у декодеров модуля)."""
    ceiling = limits(parameters) if scene_limits is None else scene_limits
    fmt = formats.BY_HINT.get(hint)
    if fmt is None or fmt is formats.M3D:
        return decode_m3d(data, limits=ceiling).scene
    scene = micro3d.Scene(limits=ceiling)
    masks.import_file(scene, data, fmt.lib, container=masks.container(scene))
    return scene


def lib_axes(scene):
    """Контекст осей либы на время рендера: у сцены с контейнером масок — поворот контейнера, у прочих — ничего."""
    cont = masks.container(scene, create=False)
    return masks.in_lib_axes(scene, cont) if cont is not None else contextlib.nullcontext()


def caption(chunk):
    """Видимое имя файла для подписи (у чанка без имени — пусто)."""
    return str(getattr(chunk, 'visible_name', '') or '')


def picture_size(side, titled=True):
    """Actual canvas, including empty cell, view labels and optional title (for token estimates)."""
    band = 2 * VIEW_LABEL_CAP
    return PICTURE_COLUMNS * side, PICTURE_ROWS * (side + band) + (band if titled else 0)


def picture_views():
    """Mixed projections through the existing masks; call inside lib_axes."""
    return micro3d.ViewSet(list(masks.view_set(list(PICTURE_VIEWS))) + [
        masks.make_view('perspective', 'iso_front_right_top', projection='persp')])


def picture_cost(settings):
    """Estimate from the selected path, configured area and existing SSAO sample count.

    Calibration: 6 scanline views 3.9 s; 7 views + 16-sample AO 8.9 s scanline / 7.0 s native
    (Linux llvmpipe, 256 px, 512-triangle tube). GPU accelerates shading, not the Python SSAO.
    No device discovery in init; a recovered device failure may cost the slower scanline path.
    """
    shading = 0.6 if settings.viewport.hardware else 1.0
    ao = settings.views.ao_samples / 16.0 if settings.views.ao_strength else 0.0
    width, height = picture_size(settings.views.size)
    # Charge the whole eight-cell canvas, not just the seven rendered rectangles. Reference:
    # the former 3×2 layout at 256 px with the same library labels and title.
    band = 2 * VIEW_LABEL_CAP
    reference = 3 * 256 * (2 * (256 + band) + band)
    return max(1, math.ceil(VIEWS_COST * width * height / reference * (shading + ao)))


def markup_mode(scene, parameters):
    """Режим разметки картинки видов (решение владельца 13.11): поверхности — каждая своим цветом и именем, так
    одинаковые детали различимы (STL с четырьмя дисками — одно тело, раскраска телами давала один цвет на всё, и
    модель насчитала восемь); тел больше порога — тела целиком: подписи поверхностей сборки сливаются. Сетка
    треугольников поверх — флагом."""
    level = str(parameters['markup_level'])
    limit = int(parameters['node_level_bodies'])
    if level != 'node' and limit > 0:
        bodies = sum(1 for node in scene.iter_nodes() if is_geometry(node.payload))
        if bodies > limit:
            level = 'node'
    ao = {}
    strength = float(parameters['ao_strength'])
    if strength:
        radius = micro3d.bounding_sphere(scene)[1] * float(parameters['ao_radius_ratio'])
        ao = {'ao_radius': radius, 'ao_radius_px': int(parameters['ao_radius_px']),
              'ao_samples': int(parameters['ao_samples']), 'ao_strength': strength}
    minimum = int(parameters['label_min_cap'])
    if not MIN_LABEL_CAP <= minimum <= VIEWPORT_SIDE[1]:
        raise EffectorInputError(f'label_min_cap: {MIN_LABEL_CAP}–{VIEWPORT_SIDE[1]} pixels')
    kegl = tuple(math.ceil(cap * minimum / MIN_LABEL_CAP) for cap in LABEL_KEGL)
    mode = micro3d.face_markup(level=level, kegl=kegl, **ao)
    if parameters['wireframe']:
        mode.overlays = mode.overlays + (Wire(),)
    return mode


class ViewsSession(Micro3dSession):
    """Сцена → семь размеченных видов с AO (`image/bgra8`), манифест — в мете результата."""

    async def run(self, input, parameters, caught):
        side = int(parameters['size'])
        if not VIEWPORT_SIDE[0] <= side <= VIEWPORT_SIDE[1]:
            raise EffectorInputError(f'size: {VIEWPORT_SIDE[0]}–{VIEWPORT_SIDE[1]} pixels per view')
        scene = scene_of(await body(input), input.type_hint, parameters)
        with lib_axes(scene):
            result = micro3d.render_views(scene, views=picture_views(),
                                          mode=markup_mode(scene, parameters), width=side, height=side,
                                          renderer=renderer(bool(parameters['hardware'])), lighting='default',
                                          columns=PICTURE_COLUMNS, title=caption(input))
        frame = result.collage
        chunk = rawimage.bgra8_chunk(frame.width, frame.height, frame.to_bgra8(), source_format='views')
        chunk.meta.set(AREA_SEMILOCAL, MANIFEST_KEY, manifest_value(result.manifest))
        if caption(input):
            chunk.meta.set(AREA_SEMILOCAL, VIEWS_OF_KEY, caption(input))
        if caught.texts():
            chunk.meta.set(AREA_SEMILOCAL, 'graphics3d.warnings', caught.texts())
        return chunk


class AsciiViewsSession(Micro3dSession):
    """Сцена → ASCII-виды с подписями ракурсов (`text/plain`)."""

    async def run(self, input, parameters, caught):
        scene = scene_of(await body(input), input.type_hint, parameters)
        cols, rows = int(parameters['cols']), int(parameters['rows'])
        parts = []
        name = caption(input)
        if name:
            parts.append(f'[3D scene {name}: ASCII views]')
        with lib_axes(scene):
            for view in parameters['views']:
                camera = masks.view_camera(scene, view, aspect=cols * 4 / float(rows * 8), projection='ortho')
                text = micro3d.render_ascii(scene, camera, cols=cols, rows=rows, mode='brightness',
                                            renderer=micro3d.ProjectionRenderer(), lighting='default')
                parts.append(f'[{view}]\n{text.rstrip()}')
        return TextChunk('\n\n'.join(parts), type_hint='text/plain')


#: Режимы ASCII-рендера (имена тула — заглавными; режимы microimg либы).
ASCII_MODES = ('BRIGHTNESS', 'BLOCK', 'BLOCK5', 'BLOCK3')


class AsciiSession(Micro3dSession):
    """Сцена → ASCII-рендер по параметрам (`text/plain`): камера сцены (по имени, иначе активная) или виды масок
    по очереди с подписями; режим, палитра знаков, инверсия, размер."""

    async def run(self, input, parameters, caught):
        from modules.graphics3d.effectors.scene import find_camera, view_names
        mode = str(parameters['mode']).upper()
        if mode not in ASCII_MODES:
            raise EffectorInputError(f'mode is one of {", ".join(ASCII_MODES)}; got {parameters["mode"]!r}')
        scene = scene_of(await body(input), input.type_hint, parameters)
        cols, rows = int(parameters['cols']), int(parameters['rows'])
        views, camera = str(parameters['views'] or ''), str(parameters['camera'] or '')
        options = {'cols': cols, 'rows': rows, 'mode': mode.lower(), 'invert': bool(parameters['invert']),
                   'renderer': micro3d.ProjectionRenderer(), 'lighting': 'default'}
        if parameters['ramp']:
            options['ramp'] = str(parameters['ramp'])
        parts = []
        with lib_axes(scene):
            node = find_camera(scene, camera) if camera else (None if views else scene.active_camera())
            if node is not None:
                parts.append(f'[camera {node.name}]\n{micro3d.render_ascii(scene, node, **options).rstrip()}')
            else:
                for view in view_names(views, parameters['default_views']):
                    shot = masks.view_camera(scene, view, aspect=cols * 4 / float(rows * 8), projection='ortho')
                    parts.append(f'[{view}]\n{micro3d.render_ascii(scene, shot, **options).rstrip()}')
        parts += [f'warning: {line}' for line in caught.texts()]
        return TextChunk('\n\n'.join(parts), type_hint='text/plain')


def manifest_value(manifest):
    """Манифест разметки либы — значением меты (набор 078): короткое имя → имя, узел, пиксели по видам."""
    out = {}
    for short, entry in (manifest or {}).items():
        node = entry.get('node')
        out[str(short)] = {'name': str(entry.get('name', '')),
                           'node': None if node is None else str(getattr(node, 'name', node)),
                           'views': {str(view): int(px) for view, px in entry.get('views', {}).items()}}
    return out


def effectors(settings):
    """Паспорта конвертеров «первого взгляда» (маршрутизируемые: у каждого входа один выход)."""
    multiplier = multiplier_field(settings.limits.multiplier)
    views, ascii_views = settings.views, settings.ascii_views
    return [
        Converter(name='converter_model_views', session=ViewsSession, execution=EXECUTION_POOL_ONLY,
                  pairs=tuple((hint, 'image/bgra8') for hint in formats.MODEL_HINTS),
                  parameters=(Field('size', 'int', default=views.size),
                              Field('markup_level', 'str', default=views.markup_level),
                              Field('node_level_bodies', 'int', default=views.node_level_bodies),
                              Field('wireframe', 'bool', default=views.wireframe),
                              Field('hardware', 'bool', default=bool(settings.viewport.hardware)),
                              Field('ao_strength', 'float', default=views.ao_strength),
                              Field('ao_radius_ratio', 'float', default=views.ao_radius_ratio),
                              Field('ao_radius_px', 'int', default=views.ao_radius_px),
                              Field('ao_samples', 'int', default=views.ao_samples),
                              Field('label_min_cap', 'int', default=views.label_min_cap), multiplier),
                  routable=True, lossy=True, cost=picture_cost(settings), max_duration=CODEC_DURATION,
                  worker_task_timeout=CODEC_DURATION),
        Converter(name='converter_model_ascii_views', session=AsciiViewsSession, execution=EXECUTION_POOL_ONLY,
                  pairs=tuple((hint, 'text/plain') for hint in formats.MODEL_HINTS),
                  parameters=(Field('views', 'list', default=list(ascii_views.views)),
                              Field('cols', 'int', default=ascii_views.cols),
                              Field('rows', 'int', default=ascii_views.rows), multiplier),
                  routable=True, lossy=True, cost=VIEWS_COST, max_duration=CODEC_DURATION,
                  worker_task_timeout=CODEC_DURATION),
        Converter(name='converter_model_ascii', session=AsciiSession, execution=EXECUTION_POOL_ONLY,
                  pairs=tuple((hint, 'text/plain') for hint in formats.MODEL_HINTS),
                  parameters=(Field('views', 'str', default=''), Field('camera', 'str', default=''),
                              Field('default_views', 'list', default=list(ascii_views.views)),
                              Field('cols', 'int', default=ascii_views.cols),
                              Field('rows', 'int', default=ascii_views.rows),
                              Field('mode', 'str', default='BRIGHTNESS'), Field('ramp', 'str', default=''),
                              Field('invert', 'bool', default=False), multiplier),
                  routable=False, lossy=True, cost=VIEWS_COST, max_duration=CODEC_DURATION,
                  worker_task_timeout=CODEC_DURATION),
    ]
