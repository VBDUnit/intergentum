# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы сцены (арх §7.1, группа `scene_objects`): первый заход — `scene_new` и `get_scene_info`.

`get_scene_info` — сцена текстом конвертером `converter_model_text` в пуле: тот же текст, что `m3d.text()` фасада
(`micro3d_masks.scene_text`); у файла не `.m3d` — ниже отчёт чтения. Снапшот-контракт — РЕСТАРТ, только чтение.

`scene_new` — пустая сцена генератором модуля `generator_model_scene` в пуле (тело либу не зовёт, арх §7.0): контейнер
масок и единицы — тулы и скрипты фасада видят её одинаково. Ответ — текст и файл `.m3d` с именем `name` (решение
владельца 04.11: новая версия — чанком в сообщении-ответе). Снапшот-контракт — РЕСТАРТ: та же пустая сцена."""
import math

from modules.graphics3d.tools.cad import FACE, face_selector

from kernel.tools import ToolArgument
from modules.graphics3d import formats, texts
from modules.graphics3d.tools.common import (GROUP_OBJECTS, Refusal, descriptor, effector, named, refusing,
                                             scene_chunk, visible)

DESCRIPTION = {
    'ru': 'Создать пустую 3D-сцену — файл .m3d с именем name. Ламп и камер в ней нет: рендер без ламп берёт '
          'стандартный свет, без камеры — ракурс 3/4. Оси — как в Blender: Z вверх. Дальше передавайте этот файл в '
          'аргумент scene других тулов; тул, который меняет сцену, отвечает её новой версией с тем же именем.',
    'en': 'Create an empty 3D scene — a .m3d file named name. It has no lights or cameras: a render without lights '
          'takes the default light, without a camera a 3/4 view. Axes are Blender\'s: Z is up. Pass this file in the '
          'scene argument of other tools from now on; a tool that changes the scene answers with its new version under '
          'the same name.',
}
NAME_HELP = {'ru': 'имя файла сцены без расширения', 'en': 'the scene file name without an extension'}
UNIT_HELP = {'ru': 'сколько метров в одной единице сцены, больше нуля (свету важно: он падает как 1/d²)',
             'en': 'how many metres one scene unit is, above zero (light cares: it falls off as 1/d²)'}


def _unit(text):
    try:
        value = float(str(text).strip())
    except ValueError:
        raise Refusal(texts.text('bad_argument', error=f'unit: a number of metres, got {text!r}')) from None
    if not math.isfinite(value) or value <= 0:
        raise Refusal(texts.text('bad_argument', error=f'unit: above zero, got {text!r}'))
    return value


def _name(text):
    name = (text or '').strip()
    extension = '.' + formats.M3D.extensions[0]
    if name.lower().endswith(extension):
        name = name[:-len(extension)].rstrip()
    if not name:
        raise Refusal(texts.text('bad_argument', error='name: give the scene file name'))
    return name


@refusing
async def scene_new(name, unit):
    value = _unit(unit)
    tail = _name(name)
    made = await effector('generator_model_scene').invoke_async({'unit': value})
    chunk = named(made, tail)
    return texts.text('created', file=visible(chunk), unit=f'{value:g}'), chunk


INFO_DESCRIPTION = {
    'ru': 'Сцена текстом: дерево объектов с типами, позами и материалами; с faces — поверхности и грани под каждым '
          'объектом теми же короткими именами и цветами, что в отчётах и на тестовом рендере; камеры, лампы, '
          'окружение. У файла не .m3d — ещё и что пропущено при чтении. Только чтение.',
    'en': 'The scene as text: the object tree with types, poses and materials; with faces, the surfaces and faces '
          'under each object with the same short names and colours as in reports and on the test render; cameras, '
          'lights, environment. For a file that is not .m3d, also what was skipped on reading. Read only.',
}
SCENE_HELP = {'ru': 'какая сцена: имя вложения (как имя файла) или путь к файлу',
              'en': 'which scene: an attachment name (like a file name) or a file path'}
FACES_HELP = {'ru': 'перечислять грани: true или false', 'en': 'list faces: true or false'}


def _flag(text, argument):
    word = str(text).strip().lower()
    if word not in ('true', 'false'):
        raise Refusal(texts.text('bad_argument', error=f'{argument}: true or false, got {text!r}'))
    return word == 'true'


@refusing
async def get_scene_info(scene, faces):
    listing = _flag(faces, 'faces')
    chunk, fmt = await scene_chunk(scene)
    made = await effector('converter_model_text').invoke_async(chunk, {'faces': listing})
    return f'{visible(chunk) or scene}\n{made.text}'


OBJECT_DESCRIPTION = {
    'ru': 'Один объект сцены: тип и параметры (словами Blender), поза, родитель и дети, материал, тени, стек '
          'модификаторов; габарит, треугольники и вершины; поверхности и грани с короткими именами и цветами — как в '
          'отчётах и на тестовом рендере. С face — базис сверления и диапазоны UV плоской CAD-грани. Только чтение.',
    'en': 'One object of the scene: its type and parameters (in Blender words), pose, parent and children, material, '
          'shadows, modifier stack; size, triangles and vertices; surfaces and faces with short names and colours — '
          'as in reports and on the test render. With face, read the planar CAD drilling frame and UV bounds.',
}
OBJECT_HELP = {'ru': 'имя объекта в сцене', 'en': 'the name of the object in the scene'}


@refusing
async def get_object_info(scene, object_name, face=None):
    name = (object_name or '').strip()
    if not name:
        raise Refusal(texts.text('bad_argument', error='object_name: give the object name'))
    chunk, fmt = await scene_chunk(scene)
    parameters = {'faces': True, 'node': name}
    if face is not None:
        selector = face_selector(face)
        parameters['face'] = {'name': selector} if isinstance(selector, str) else selector
    made = await effector('converter_model_text').invoke_async(chunk, parameters)
    return f'{visible(chunk) or scene}\n{made.text}'


def tools(settings):
    return [
        (descriptor('scene_new', DESCRIPTION,
                    [ToolArgument('name', 'text', NAME_HELP),
                     ToolArgument('unit', 'text', UNIT_HELP, optional=True, default=f'{settings.scene.unit:g}')],
                    group=GROUP_OBJECTS), scene_new),
        (descriptor('get_scene_info', INFO_DESCRIPTION,
                    [ToolArgument('scene', 'text', SCENE_HELP),
                     ToolArgument('faces', 'text', FACES_HELP, optional=True,
                                  default='true' if settings.info.faces else 'false')],
                    group=GROUP_OBJECTS), get_scene_info),
        (descriptor('get_object_info', OBJECT_DESCRIPTION,
                    [ToolArgument('scene', 'text', SCENE_HELP), ToolArgument('object_name', 'text', OBJECT_HELP),
                     ToolArgument('face', 'text', FACE, optional=True)],
                    group=GROUP_OBJECTS), get_object_info),
    ]
