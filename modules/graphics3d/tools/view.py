# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Глаза агента (арх §6.1, §7.5, группа `scene_view`): первый заход — `get_viewport_screenshot`.

Тестовый рендер — разметка теми же цветами и подписями, что в отчётах действий (один реестр имён), проекцией и
стандартным светом: секунды. Работа — конвертером модуля `converter_model_render` в пуле (тело либу не зовёт, арх
§7.0). Ответ — текст (короткое имя → объект, цвет, пиксели, подписано ли; предупреждения либы) и кадр сырьём картинок
(`image/bgra8`; кодирование и доводка под модель — у модуля картинок). Снапшот-контракт — РЕСТАРТ, только чтение."""
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.tools import ToolArgument
from modules.graphics3d import limits, state, texts
from modules.graphics3d.effectors.scene import LEVELS, WARNINGS_KEY
from modules.graphics3d.effectors.views import MANIFEST_KEY
from modules.graphics3d.lib import micro3d_masks as masks
from modules.graphics3d.tools.common import (GROUP_VIEW, Refusal, choice, descriptor, effector, named, refusing,
                                             scene_chunk, stem, visible)

DESCRIPTION = {
    'ru': 'Тестовый рендер сцены: грани, поверхности, детали или материалы раскрашены и подписаны теми же короткими '
          'именами и цветами, что в отчётах тулов, — сверьте отчёт с картинкой и берите имя с картинки в следующее '
          'действие. Проекция и стандартный свет: секунды. Ракурс — вид (front, top, iso, …) или камера сцены; без них '
          '— активная камера, а если камер нет — 3/4. Отвечает картинкой и списком: короткое имя — объект, цвет, '
          'пиксели. Это не финальный кадр: материалы и лампы здесь не видны.',
    'en': 'A test render of the scene: faces, surfaces, parts or materials are coloured and labelled with the same '
          'short names and colours as in tool reports — check the report against the picture and take a name from '
          'the picture into the next action. Projection and the default light: seconds. The angle is a view (front, '
          'top, iso, …) or a scene camera; without them, the active camera, and with no cameras a 3/4 view. Answers '
          'with the picture and a list: short name — object, colour, pixels. It is not a final frame: materials and '
          'lamps do not show here.',
}
SCENE_HELP = {'ru': 'какая сцена: имя вложения (как имя файла) или путь к файлу',
              'en': 'which scene: an attachment name (like a file name) or a file path'}
LEVEL_HELP = {'ru': 'что размечать: SURFACE (поверхности), POLYGON (каждый полигон), OBJECT (детали — для стыков), '
                    'MATERIAL (материалы)',
              'en': 'what to mark: SURFACE (surfaces), POLYGON (every polygon), OBJECT (parts — for joints), MATERIAL '
                    '(materials)'}
VIEW_HELP = {'ru': 'вид, как в Blender: front, back, left, right, top, bottom, iso или iso_<front|back>_<left|right>_'
                   '<top|bottom>',
             'en': 'a view as in Blender: front, back, left, right, top, bottom, iso or iso_<front|back>_<left|right>_'
                   '<top|bottom>'}
CAMERA_HELP = {'ru': 'снять камерой сцены с этим именем', 'en': 'shoot with the scene camera of this name'}
SIZE_HELP = {'ru': 'наибольшая сторона картинки, пикселей', 'en': 'the largest side of the picture, pixels'}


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
async def get_viewport_screenshot(scene, level, max_size, view=None, camera=None):
    marking = choice(level, LEVELS, 'level')
    view = (view or '').strip()
    camera = (camera or '').strip()
    if view and camera:
        raise Refusal(texts.text('bad_argument', error='give view or camera, not both'))
    if view and view not in masks.VIEWS:
        raise Refusal(texts.text('one_of', argument='view', choices=', '.join(masks.VIEWS), value=view))
    width, height = _frame(_size(max_size), bool(view), state.SETTINGS)
    chunk, fmt = await scene_chunk(scene)
    frame = await effector('converter_model_render').invoke_async(
        chunk, {'level': marking, 'view': view, 'camera': camera, 'width': width, 'height': height})
    result = named(frame, f'{stem(chunk, scene)}_viewport')
    found, manifest = result.meta.find_visible(MANIFEST_KEY)
    found_warnings, warnings = result.meta.find_visible(WARNINGS_KEY)
    where = (texts.text('shot_view', view=view) if view else texts.text('shot_camera', camera=camera) if camera
             else texts.text('shot_active'))
    lines = [texts.text('shot', scene=visible(chunk) or scene, level=marking, where=where, width=width,
                        height=height)]
    lines += legend(manifest if found else {})
    if found_warnings and warnings:
        lines.append(texts.text('warnings'))
        lines += [f'  {line}' for line in warnings]
    return '\n'.join(lines), result


def tools(settings):
    return [
        (descriptor('get_viewport_screenshot', DESCRIPTION,
                    [ToolArgument('scene', 'text', SCENE_HELP),
                     ToolArgument('level', 'text', LEVEL_HELP, optional=True, default='SURFACE'),
                     ToolArgument('view', 'text', VIEW_HELP, optional=True),
                     ToolArgument('camera', 'text', CAMERA_HELP, optional=True),
                     ToolArgument('max_size', 'text', SIZE_HELP, optional=True,
                                  default=str(settings.viewport.max_size))],
                    group=GROUP_VIEW), get_viewport_screenshot),
    ]
