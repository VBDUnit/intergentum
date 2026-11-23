# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Глаза агента (арх §6.1, §7.5, группа `scene_view`): первый заход — `get_viewport_screenshot`.

Тестовый рендер — разметка теми же цветами и подписями, что в отчётах действий (один реестр имён), проекцией и
стандартным светом: секунды. Работа — конвертером модуля `converter_model_render` в пуле (тело либу не зовёт, арх
§7.0). Ответ — текст (короткое имя → объект, цвет, пиксели, подписано ли; предупреждения либы) и кадр сырьём картинок
(`image/bgra8`; кодирование и доводка под модель — у модуля картинок). Снапшот-контракт — РЕСТАРТ, только чтение."""
from kernel.entities.message import Message
from kernel.entities.chunks import TextChunk
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.tools import ToolArgument
from kernel.multimodal import EffectorExecutionError, EffectorInputError
from kernel.workers.errors import (RemoteLeaseExpiredError, RemoteTaskError, RemoteTaskTimeoutError, RemoteWorkerDiedError,
                                   RemoteWorkerPoolClosedError)
from modules.graphics3d import limits, rawimage, state, texts
from modules.graphics3d.effectors.live import (ENCODE_PNG, LIMIT_PREFIX, PREPARE_SCENE, PROGRESS_KEY, RENDER_FRAME,
                                               RENDER_QUEUE)
from modules.graphics3d.effectors.scene import ENGINES as RENDER_ENGINES
from modules.graphics3d.effectors.scene import (LEGEND_LIMIT_EXCEEDED, LEVELS, RENDER_ENGINES_KEY, SAMPLED_ENGINES,
                                               WARNINGS_KEY)
from modules.graphics3d.effectors.scene import view_names as masks_view_names
from modules.graphics3d.effectors.views import ASCII_MODES, MANIFEST_KEY
from modules.graphics3d.lib import micro3d_masks as masks
from modules.graphics3d.lib.micro3d.core.errors import WorkerLostError
from modules.graphics3d.tools.common import (GROUP_VIEW, Refusal, choice, descriptor, effector, effector_failure, named,
                                             refusing, scene_chunk, stem, visible)

GROUP_RENDER = 'scene_render'
DESCRIPTION = {
    'ru': 'Тестовый рендер сцены — посмотреть после правки. С разметкой (по умолчанию) грани, поверхности, детали или '
          'материалы раскрашены и подписаны теми же короткими именами и цветами, что в отчётах тулов: сверьте отчёт с '
          'картинкой и берите имя с картинки в следующее действие. Без разметки (markup=false) — нормальное качество: '
          'материалы, лампы и мир сцены. Несколько ракурсов — один коллаж с подписями видов: без ракурсов — '
          'front, right, top, iso; свои — через запятую; sides — 6 сторон, sides_and_corners — 14 видов. camera — кадр '
          'камерой сцены. hardware включает GPU-рендерер с резервом на сканлайне. Отвечает '
          'картинкой и списком: короткое имя — объект, цвет, пиксели. Финальный кадр — render_scene.',
    'en': 'A test render of the scene — a look after an edit. With markup (the default) faces, surfaces, parts or '
          'materials are coloured and labelled with the same short names and colours as in tool reports: check the '
          'report against the picture and take a name from the picture into the next action. Without markup '
          '(markup=false) — normal quality: the scene materials, lamps and world. Several angles make one collage with '
          'view labels: with no angles — front, right, top, iso; your own — through commas; sides — 6 sides, '
          'sides_and_corners — 14 views. camera — a frame by a scene camera. hardware enables the GPU renderer with '
          'scanline fallback. Answers with the picture and a list: short name — '
          'object, colour, pixels. A final frame — render_scene.',
}
SCENE_HELP = {'ru': 'какая сцена: имя вложения (как имя файла) или путь к файлу',
              'en': 'which scene: an attachment name (like a file name) or a file path'}
LEVEL_HELP = {'ru': 'что размечать: SURFACE (поверхности), POLYGON (каждый полигон), OBJECT (детали — для стыков), '
                    'MATERIAL (материалы)',
              'en': 'what to mark: SURFACE (surfaces), POLYGON (every polygon), OBJECT (parts — for joints), MATERIAL '
                    '(materials)'}
VIEWS_HELP = {'ru': 'ракурсы через запятую, как в Blender: front, back, left, right, top, bottom, iso, '
                    'iso_<front|back>_<left|right>_<top|bottom>; или sides (6), sides_and_corners (14)',
              'en': 'angles through commas as in Blender: front, back, left, right, top, bottom, iso, '
                    'iso_<front|back>_<left|right>_<top|bottom>; or sides (6), sides_and_corners (14)'}
MARKUP_HELP = {'ru': 'true — разметка с подписями (по умолчанию); false — нормальное качество',
               'en': 'true — markup with labels (the default); false — normal quality'}
HARDWARE_HELP = {'ru': 'true — GPU-рендерер с резервом на сканлайне, false — сканлайн',
                 'en': 'true — GPU renderer with scanline fallback, false — scanline'}
CAMERA_HELP = {'ru': 'снять камерой сцены с этим именем', 'en': 'shoot with the scene camera of this name'}
SIZE_HELP = {'ru': 'наибольшая сторона картинки, пикселей', 'en': 'the largest side of the picture, pixels'}

RENDER_PATH_TEXTS = {
    'native': 'engine_card',
    'native_software': 'engine_software_gpu',
    'projection': 'engine_scanline',
}


def render_paths(engines):
    return ', '.join(texts.text(RENDER_PATH_TEXTS[name]) for name in engines)


def _size(text):
    try:
        value = int(str(text).strip())
    except ValueError:
        raise Refusal(texts.text('bad_argument', error=f'max_size: a whole number of pixels, got {text!r}')) from None
    low, high = limits.VIEWPORT_SIDE
    if not low <= value <= high:
        raise Refusal(texts.text('bad_argument', error=f'max_size: from {low} to {high}, got {value}'))
    return value


def _frame(max_size, square, settings):
    """Размер кадра: вид — квадрат; камера — пропорция кадра рендера по умолчанию (`[render].resolution_*`)."""
    if square:
        return max_size, max_size
    rx, ry = settings.render.resolution_x, settings.render.resolution_y
    if rx >= ry:
        return max_size, max(1, round(max_size * ry / rx))
    return max(1, round(max_size * rx / ry)), max_size


def flag(text, argument, default):
    """Флаг словами `true` / `false`; пусто — умолчание."""
    word = str(text if text is not None else '').strip().lower()
    if not word:
        return default
    if word not in ('true', 'false'):
        raise Refusal(texts.text('bad_argument', error=f'{argument}: true or false, got {text!r}'))
    return word == 'true'


def legend(manifest):
    """Список разметки словами: по убыванию пикселей; `*` — подпись на картинке не поместилась."""
    if not manifest:
        return [texts.text('nothing')]
    unlabeled = any(not entry.get('labeled') for entry in manifest.values())
    lines = [texts.text('legend', labeled=texts.text('labeled_note') if unlabeled else '')]
    for short, entry in sorted(manifest.items(), key=lambda item: (-item[1].get('pixels', 0), item[0])):
        mark = '' if entry.get('labeled') else '*'
        owner = entry.get('node') or entry.get('name') or ''
        what = owner if not entry.get('name') or entry.get('name') == owner else f'{owner} ({entry.get("name")})'
        lines.append(f'  {short}{mark} — {what}, {entry.get("color") or "?"}, {entry.get("pixels", 0)}')
    return lines


@refusing
async def get_viewport_screenshot(scene, level, max_size, views=None, camera=None, markup=None, hardware=None):
    marking = choice(level, LEVELS, 'level')
    views = (views or '').strip()
    camera = (camera or '').strip()
    if views and camera:
        raise Refusal(texts.text('bad_argument', error='give views or camera, not both'))
    settings = state.SETTINGS
    with_markup = flag(markup, 'markup', True)
    on_card = flag(hardware, 'hardware', bool(settings.viewport.hardware))
    width, height = _frame(_size(max_size), not camera, settings)
    chunk, fmt = await scene_chunk(scene)
    frame = await effector('converter_model_render').invoke_async(
        chunk, {'level': marking, 'views': views, 'camera': camera, 'width': width, 'height': height,
                'markup': with_markup, 'hardware': on_card})
    result = named(frame, f'{stem(chunk, scene)}_viewport')
    image = rawimage.metadata(result)
    found, manifest = result.meta.find_visible(MANIFEST_KEY)
    found_warnings, warnings = result.meta.find_visible(WARNINGS_KEY)
    _, engines = result.meta.find_visible(RENDER_ENGINES_KEY)
    where = (texts.text('shot_view', view=views) if views else texts.text('shot_camera', camera=camera) if camera
             else texts.text('shot_default'))
    lines = [texts.text('shot' if with_markup else 'shot_plain', scene=visible(chunk) or scene, level=marking,
                        where=where, width=image['width_px'], height=image['height_px'],
                        engine=render_paths(engines))]
    if with_markup:
        lines += legend(manifest if found else {})
    if found_warnings and warnings:
        lines.append(texts.text('warnings'))
        lines += [f'  {line}' for line in warnings]
    return '\n'.join(lines), result


PREVIEW_DESCRIPTION = {
    'ru': 'Проверка видами — рассмотреть сцену или одну деталь со всех сторон, ничего не меняя. Коллаж видов с '
          'подписями, разметка теми же именами и цветами, что в отчётах (по умолчанию OBJECT — детали, видно стыки и '
          'зазоры). objects — имя одного объекта: виды кадрируются на нём, крупно (мелкая деталь, узкое место, угол '
          'рамы); без него — вся сцена. views: SIDES (6 сторон, по умолчанию), SIDES_AND_CORNERS (14) или ракурсы '
          'через запятую (front, top, iso_front_right_top …). projection: ORTHO (без искажений — размеры и стыки) '
          'или PERSP (объём). Перед финалом и когда картинка после правки непонятна.',
    'en': 'A views check — look at the scene or one part from every side without changing anything. A collage of '
          'labelled views, marked with the same names and colours as in reports (OBJECT — parts — by default: joints '
          'and gaps show). objects — the name of one object: the views frame it, close up (a small part, a narrow '
          'place, a frame corner); without it — the whole scene. views: SIDES (6 sides, the default), '
          'SIDES_AND_CORNERS (14) or angles through commas (front, top, iso_front_right_top …). projection: ORTHO (no '
          'distortion — sizes and joints) or PERSP (volume). Before the final and whenever the picture after an edit '
          'is unclear.',
}
PREVIEW_VIEWS_HELP = {'ru': 'SIDES (6), SIDES_AND_CORNERS (14) или ракурсы через запятую',
                      'en': 'SIDES (6), SIDES_AND_CORNERS (14) or angles through commas'}
OBJECTS_HELP = {'ru': 'имя одного объекта — кадрировать виды на нём; пусто — вся сцена',
                'en': 'the name of one object — frame the views on it; empty — the whole scene'}
PROJECTION_HELP = {'ru': 'ORTHO или PERSP', 'en': 'ORTHO or PERSP'}
VIEW_SIDE_HELP = {'ru': 'сторона одного вида, пикселей', 'en': 'the side of one view, pixels'}


@refusing
async def render_preview(scene, views, level, projection, size, objects=None):
    """Проверка видами (арх §7.5): тот же конвертер, что у тестового рендера, с кадрированием на объекте."""
    marking = choice(level, LEVELS, 'level')
    look = choice(projection, ('ORTHO', 'PERSP'), 'projection')
    words = (views or '').strip()
    preset = words.upper()
    angles = 'sides' if preset in ('', 'SIDES') else ('sides_and_corners' if preset == 'SIDES_AND_CORNERS'
                                                      else words)
    count = len(masks_view_names(angles, ()))
    columns = 1 if count == 1 else (2 if count <= 4 else (3 if count <= 9 else 4))
    rows = -(-count // columns)
    side = _whole(size, state.SETTINGS.views.size, 'size', 64, limits.VIEWPORT_SIDE[1] // columns)
    target = (objects or '').strip()
    if ',' in target:
        raise Refusal(texts.text('bad_argument', error='objects: one object (group several first)'))
    chunk, fmt = await scene_chunk(scene)
    limit = state.SETTINGS.views.preview_legend_limit
    try:
        frame = await effector('converter_model_render').invoke_async(
            chunk, {'level': marking, 'views': angles, 'camera': '', 'width': side * columns, 'height': side * rows,
                    'markup': True, 'hardware': bool(state.SETTINGS.viewport.hardware), 'focus': target,
                    'projection': look, 'manifest_limit': limit})
    except EffectorInputError as error:
        if error.text != LEGEND_LIMIT_EXCEEDED:
            raise
        raise Refusal(texts.text('preview_legend_limit', level=marking, limit=limit)) from None
    result = named(frame, f'{stem(chunk, scene)}_preview')
    image = rawimage.metadata(result)
    found, manifest = result.meta.find_visible(MANIFEST_KEY)
    found_warnings, warnings = result.meta.find_visible(WARNINGS_KEY)
    lines = [texts.text('preview', scene=visible(chunk) or scene, views=angles, projection=look, level=marking,
                        target=target or texts.text('preview_all'), width=image['width_px'], height=image['height_px'])]
    lines += legend(manifest if found else {})
    if found_warnings and warnings:
        lines.append(texts.text('warnings'))
        lines += [f'  {line}' for line in warnings]
    return '\n'.join(lines), result


RENDER_DESCRIPTION = {
    'ru': 'Финальный рендер сцены — когда нужен итог или пользователь просит качество. engine (имена Blender): '
          'WORKBENCH — сканлайн стандартным светом (секунды). EEVEE — GPU-рендерер с резервом на сканлайне. '
          'CYCLES — трассировка путей: реальный свет, тени, стекло — минуты, samples — сэмплов на сторону пикселя; '
          'RAYCAST, RAYTRACE — между ними; PROGRESSIVE — трассировка путей проходами (samples — число проходов), только '
          'кадр камерой. Свет, материалы и мир — сцены. Ракурс — камера сцены (по умолчанию — '
          'активная) или виды коллажом, как у get_viewport_screenshot. Для взгляда по ходу работы берите '
          'get_viewport_screenshot — он быстрее.',
    'en': 'A final render of the scene — when a result is needed or the user asks for quality. engine (Blender '
          'names): WORKBENCH — scanline with the default light (seconds). EEVEE — GPU renderer with scanline '
          'fallback. CYCLES — path tracing: real light, shadows, glass — minutes, samples — samples per pixel '
          'side; RAYCAST, RAYTRACE — in between; PROGRESSIVE — path tracing in passes (samples is the number of passes), '
          'a camera frame only. Light, materials and world come from the scene. The angle is a scene '
          'camera (the active one by default) or views as a collage, as in get_viewport_screenshot. For a look while '
          'working take get_viewport_screenshot — it is faster.',
}
ENGINE_HELP = {'ru': 'WORKBENCH, EEVEE, CYCLES, RAYCAST, RAYTRACE или PROGRESSIVE',
               'en': 'WORKBENCH, EEVEE, CYCLES, RAYCAST, RAYTRACE or PROGRESSIVE'}
SAMPLES_HELP = {'ru': 'сэмплов на сторону пикселя (CYCLES, RAYTRACE); проходов по одному пути на пиксель (PROGRESSIVE)',
                'en': 'samples per pixel side (CYCLES, RAYTRACE); passes with one path per pixel (PROGRESSIVE)'}
WIDTH_HELP = {'ru': 'ширина кадра, пикселей', 'en': 'frame width, pixels'}
HEIGHT_HELP = {'ru': 'высота кадра, пикселей', 'en': 'frame height, pixels'}
#: Таймаут финала по умолчанию, секунды: час — как предел времени эффектора рендера по ходу (решение владельца 12.11).
RENDER_TIMEOUT = 3600
#: Полный срок диагностического тула включает подготовку и доставку результата после задачи воркера.
PREVIEW_TIMEOUT = 660


def _whole(text, default, argument, low, high):
    if text is None or str(text).strip() == '':
        value = int(default)
    else:
        try:
            value = int(str(text).strip())
        except ValueError:
            raise Refusal(texts.text('bad_argument', error=f'{argument}: a whole number, got {text!r}')) from None
    if not low <= value <= high:
        raise Refusal(texts.text('bad_argument', error=f'{argument}: from {low} to {high}, got {value}'))
    return value


@refusing
async def render_scene(scene, engine=None, resolution_x=None, resolution_y=None, samples=None, camera=None,
                       views=None):
    settings = state.SETTINGS
    engine_name = choice(engine or settings.render.engine, RENDER_ENGINES, 'engine')
    width = _whole(resolution_x, settings.render.resolution_x, 'resolution_x', *limits.RENDER_SIDE)
    height = _whole(resolution_y, settings.render.resolution_y, 'resolution_y', *limits.RENDER_SIDE)
    count = _whole(samples, settings.render.samples, 'samples', 1, limits.MAX_SAMPLES)
    views = (views or '').strip()
    camera = (camera or '').strip()
    if views and camera:
        raise Refusal(texts.text('bad_argument', error='give views or camera, not both'))
    chunk, fmt = await scene_chunk(scene)
    frame = await live_render(chunk, {'level': 'SURFACE', 'views': views, 'camera': camera, 'width': width,
                                      'height': height, 'markup': False, 'hardware': engine_name == 'EEVEE',
                                      'engine': engine_name, 'samples': count,
                                      'progress': bool(settings.render.show_progress),
                                      'progress_every': float(settings.render.progress_every)})
    result = named(frame, f'{stem(chunk, scene)}_render')
    found_warnings, warnings = result.meta.find_visible(WARNINGS_KEY)
    _, progress = result.meta.find_visible(PROGRESS_KEY)
    _, engines = result.meta.find_visible(RENDER_ENGINES_KEY)
    camera = progress['camera']
    where = (texts.text('shot_view', view=views) if views else texts.text('shot_camera', camera=camera) if camera
             else texts.text('shot_auto'))
    engine = engine_name
    if engine_name == 'EEVEE':
        engine = texts.text('engine_with_paths', engine=engine, paths=render_paths(engines))
    lines = [texts.text('rendered', scene=visible(chunk) or scene, engine=engine, where=where,
                        width=progress['width_px'], height=progress['height_px'])]
    lines.extend(render_sampling(engine_name, count))
    if found_warnings and warnings:
        lines.append(texts.text('warnings'))
        lines += [f'  {line}' for line in warnings]
    return '\n'.join(lines), result


async def live_render(chunk, parameters):
    """Финал потоком (`converter_model_render_live`): каждое обновление хода — новое сообщение в ленте тула (строка
    хода, опорный кадр целиком или новые тайлы кусками; мета хода с рамками кусков `boxes` — их рисует вид ноды
    `render`), итоговый кадр — результат тула. Оборвётся тул до итога — последним в ленте останется сообщение хода, по
    нему видно, где рендер встал. Сеанс закрывается и при отмене тула: рендер в воркере прерывается."""
    ctx = state.CTX
    activity = ctx.kernel_get_current_activity_atomic()
    parts, boxes = [], []
    last_progress = None
    try:
        async with effector('converter_model_render_live').session_async(chunk, parameters) as session:
            async for frame in session:
                found, progress = frame.meta.find_visible(PROGRESS_KEY)
                progress = progress if found else {}
                if progress.get('final'):
                    return frame
                parts.append(frame)
                boxes.append(progress.get('box'))
                if not progress.get('last', True):
                    continue
                message = Message((TextChunk(progress_line(progress)), *parts), author=activity.id)
                message.meta.set(AREA_SEMILOCAL, PROGRESS_KEY,
                                 dict(progress, boxes=boxes, layer=progress.get('layer', 'key')))
                ctx.kernel_add_message_atomic(activity.id, message)
                last_progress = progress
                parts, boxes = [], []
    except EffectorExecutionError as error:
        raise Refusal(render_failure(chunk, parameters, error, last_progress)) from error
    raise RuntimeError('converter_model_render_live: the stream ended without the final frame')


def render_sampling(engine, count):
    if engine in SAMPLED_ENGINES:
        unit = 'render_initial_paths' if engine == 'CYCLES' else 'render_initial_rays'
        return texts.text('rendered_samples', count=count), texts.text(unit, count=count * count)
    if engine == 'PROGRESSIVE':
        return (texts.text('rendered_passes', count=count),)
    return ()


RENDER_PHASES = {
    PREPARE_SCENE: 'render_prepare', RENDER_QUEUE: 'render_queue', RENDER_FRAME: 'render_frame',
    ENCODE_PNG: 'render_encode_png',
}
RENDER_FAILURES = {
    'work': 'render_work_budget', 'memory': 'render_memory_budget', 'limit': 'render_other_limit',
}
RENDER_TIMEOUT_TEXT = {
    'ru': 'Истёк общий срок вызова render_scene. Последнее опубликованное обновление хода доступно в ленте вызова, '
          'если рендер успел отправить его.',
    'en': "The overall time limit for render_scene expired. If the render published a progress update, "
          "the last one is available in the tool's feed.",
}


def render_failure(chunk, parameters, error, last_progress):
    """Сохраняет причину отказа сквозь поток и последний опубликованный ход, если он был."""
    engine, count = parameters['engine'], parameters['samples']
    reason, phase, hint = None, None, None
    if isinstance(error, EffectorInputError) and error.text.startswith(LIMIT_PREFIX):
        header, _, detail = error.text[len(LIMIT_PREFIX):].partition('\n')
        kind, _, phase = header.partition(' ')
        if kind in RENDER_FAILURES:
            reason = texts.text(RENDER_FAILURES[kind], detail=detail)
        if kind == 'work':
            can_reduce_samples = engine in (*SAMPLED_ENGINES, 'PROGRESSIVE') and count > 1
            hint = 'render_reduce_samples' if can_reduce_samples else 'render_reduce_work'
        elif kind == 'memory':
            hint = 'render_reduce_memory'
    else:
        cause = error.__cause__
        phase = getattr(cause, 'last_mark', None)
        if isinstance(cause, RemoteTaskTimeoutError):
            reason = texts.text('render_queue_timeout' if phase == RENDER_QUEUE else 'render_worker_timeout')
        elif isinstance(cause, RemoteLeaseExpiredError):
            reason = texts.text('render_lease_expired')
        elif isinstance(cause, RemoteWorkerDiedError):
            reason = texts.text('render_worker_lost', code=cause.exit_code)
        elif isinstance(cause, RemoteTaskError) and cause.type_name == WorkerLostError.__name__:
            reason = texts.text('render_process_lost', detail=cause.text)
        elif isinstance(cause, RemoteWorkerPoolClosedError):
            reason = texts.text('render_pool_closed')
    if reason is None and not last_progress:
        return effector_failure(error)
    lines = [texts.text('render_request', scene=visible(chunk), engine=engine, width=parameters['width'],
                        height=parameters['height']), reason or effector_failure(error)]
    lines.extend(render_sampling(engine, count))
    if phase in RENDER_PHASES:
        lines.append(texts.text('render_last_stage', stage=texts.text(RENDER_PHASES[phase])))
    if last_progress:
        lines.append(texts.text('render_last_progress', progress=progress_line(last_progress)))
    if hint:
        lines.append(texts.text(hint))
    return '\n'.join(lines)


def progress_line(progress):
    """Строка хода словами: доля и счёт единиц (тайлы, проходы, виды)."""
    fraction = progress.get('fraction', -1.0)
    share = f'{round(100 * fraction)}%' if isinstance(fraction, float) and fraction >= 0 else '…'
    done, total, unit = progress.get('done', 0), progress.get('total', 0), progress.get('unit') or 'steps'
    return texts.text('rendering', share=share, done=done, total=total, unit=unit)


ASCII_DESCRIPTION = {
    'ru': 'Текстовый рендер сцены знаками — для того, кто не видит картинок, или для быстрого взгляда текстом. '
          'Ракурс — камера сцены (по умолчанию — активная) или виды через запятую (front, iso, sides…; без камеры '
          'в сцене — виды по умолчанию), над каждым — подпись. mode: BRIGHTNESS — яркость знаками палитры, BLOCK / '
          'BLOCK5 / BLOCK3 — блочные знаки (чётче силуэт). ramp — своя палитра от тёмного к светлому, invert — '
          'наоборот.',
    'en': 'A text render of the scene with characters — for one who cannot see pictures, or a quick look as text. '
          'The angle is a scene camera (the active one by default) or views through commas (front, iso, sides…; '
          'with no camera in the scene — the default views), each with a caption above. mode: BRIGHTNESS — '
          'brightness by the ramp characters, BLOCK / BLOCK5 / BLOCK3 — block characters (a sharper outline). ramp '
          '— your own ramp from dark to light, invert — the other way round.',
}
COLS_HELP = {'ru': 'ширина одного вида, знаков', 'en': 'width of one view, characters'}
ROWS_HELP = {'ru': 'высота одного вида, строк', 'en': 'height of one view, lines'}
MODE_HELP = {'ru': 'BRIGHTNESS, BLOCK, BLOCK5 или BLOCK3', 'en': 'BRIGHTNESS, BLOCK, BLOCK5 or BLOCK3'}
RAMP_HELP = {'ru': 'палитра знаков от тёмного к светлому', 'en': 'the character ramp from dark to light'}
INVERT_HELP = {'ru': 'true — светлое тёмными знаками', 'en': 'true — light with dark characters'}


@refusing
async def render_ascii(scene, cols=None, rows=None, mode=None, ramp=None, invert=None, views=None, camera=None):
    settings = state.SETTINGS
    width = _whole(cols, settings.ascii_views.cols, 'cols', *limits.ASCII_COLS)
    height = _whole(rows, settings.ascii_views.rows, 'rows', *limits.ASCII_ROWS)
    kind = choice(mode or 'BRIGHTNESS', ASCII_MODES, 'mode')
    palette = str(ramp or '')
    if len(palette) == 1 or len(palette) > limits.MAX_RAMP:
        raise Refusal(texts.text('bad_argument', error=f'ramp: from 2 to {limits.MAX_RAMP} characters'))
    views = (views or '').strip()
    camera = (camera or '').strip()
    if views and camera:
        raise Refusal(texts.text('bad_argument', error='give views or camera, not both'))
    chunk, fmt = await scene_chunk(scene)
    text = await effector('converter_model_ascii').invoke_async(
        chunk, {'views': views, 'camera': camera, 'cols': width, 'rows': height, 'mode': kind, 'ramp': palette,
                'invert': flag(invert, 'invert', False)})
    return '\n'.join([texts.text('ascii', scene=visible(chunk) or scene), text.text])


def tools(settings):
    return [
        (descriptor('get_viewport_screenshot', DESCRIPTION,
                    [ToolArgument('scene', 'text', SCENE_HELP),
                     ToolArgument('level', 'text', LEVEL_HELP, optional=True, default='SURFACE'),
                     ToolArgument('views', 'text', VIEWS_HELP, optional=True),
                     ToolArgument('camera', 'text', CAMERA_HELP, optional=True),
                     ToolArgument('markup', 'text', MARKUP_HELP, optional=True, default='true'),
                     ToolArgument('hardware', 'text', HARDWARE_HELP, optional=True,
                                  default='true' if settings.viewport.hardware else 'false'),
                     ToolArgument('max_size', 'text', SIZE_HELP, optional=True,
                                  default=str(settings.viewport.max_size))],
                    group=GROUP_VIEW, timeout=PREVIEW_TIMEOUT), get_viewport_screenshot),
        (descriptor('render_preview', PREVIEW_DESCRIPTION,
                    [ToolArgument('scene', 'text', SCENE_HELP),
                     ToolArgument('objects', 'text', OBJECTS_HELP, optional=True),
                     ToolArgument('views', 'text', PREVIEW_VIEWS_HELP, optional=True, default='SIDES'),
                     ToolArgument('level', 'text', LEVEL_HELP, optional=True, default='OBJECT'),
                     ToolArgument('projection', 'text', PROJECTION_HELP, optional=True, default='ORTHO'),
                     ToolArgument('size', 'text', VIEW_SIDE_HELP, optional=True, default=str(settings.views.size))],
                    group=GROUP_VIEW, timeout=PREVIEW_TIMEOUT), render_preview),
        (dict(descriptor(
            'render_scene', RENDER_DESCRIPTION,
            [ToolArgument('scene', 'text', SCENE_HELP),
             ToolArgument('engine', 'text', ENGINE_HELP, optional=True, default=settings.render.engine),
             ToolArgument('resolution_x', 'text', WIDTH_HELP, optional=True,
                          default=str(settings.render.resolution_x)),
             ToolArgument('resolution_y', 'text', HEIGHT_HELP, optional=True,
                          default=str(settings.render.resolution_y)),
             ToolArgument('samples', 'text', SAMPLES_HELP, optional=True, default=str(settings.render.samples)),
             ToolArgument('camera', 'text', CAMERA_HELP, optional=True),
             ToolArgument('views', 'text', VIEWS_HELP, optional=True)],
            group=GROUP_RENDER, timeout=RENDER_TIMEOUT), timeout_text=RENDER_TIMEOUT_TEXT), render_scene),
        (descriptor('render_ascii', ASCII_DESCRIPTION,
                    [ToolArgument('scene', 'text', SCENE_HELP),
                     ToolArgument('cols', 'text', COLS_HELP, optional=True, default=str(settings.ascii_views.cols)),
                     ToolArgument('rows', 'text', ROWS_HELP, optional=True, default=str(settings.ascii_views.rows)),
                     ToolArgument('mode', 'text', MODE_HELP, optional=True, default='BRIGHTNESS'),
                     ToolArgument('ramp', 'text', RAMP_HELP, optional=True),
                     ToolArgument('invert', 'text', INVERT_HELP, optional=True, default='false'),
                     ToolArgument('views', 'text', VIEWS_HELP, optional=True),
                     ToolArgument('camera', 'text', CAMERA_HELP, optional=True)],
                    group=GROUP_RENDER, timeout=PREVIEW_TIMEOUT), render_ascii),
    ]
