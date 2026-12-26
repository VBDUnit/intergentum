# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы форматов (арх §7.7, группа `scene_io`): `import_model` и `export_model`.

Оси файлов — общей либой масок (`micro3d_masks.files`), её зовут декодеры и кодеры модуля в пуле (тело тула либу не
зовёт, арх §7.0): glb / gltf / 3mf читаются под обёрткой с поворотом из осей файла и пишутся с контейнером, повёрнутым
в оси файла, — тот же файл тулом и скриптом фасада ложится одинаково; STL, PLY, OBJ, DXF, 3DS — как есть.

Соседи многофайловых форматов (`.bin` и картинки у glTF JSON, `.mtl` и карты у OBJ) тул собирает сам — у файла по пути:
какие нужны, говорит кодек либы (анализатор модуля `analyzer_model_references` в пуле: чужой файл в процессе системы
не разбирается), сами файлы тул берёт из той же папки. Ссылка, уходящая из папки главного файла (`..`, абсолютный путь, диск), — не читается: путь соседа права
роли не проверяют, проверен только `filepath`. У вложения соседей нет — чего нет, кодек называет в отчёте пропущенным.

Чего нет (STEP, FBX, USD, blend, …) — отказ с рецептом словами либы масок (`MISSING_FORMATS`). Снапшот-контракт обоих —
РЕСТАРТ: тот же файл и та же сцена дают тот же результат."""
import posixpath
from urllib.parse import unquote

from kernel.tools import ToolArgument
from modules.graphics3d import formats, limits, texts
from modules.graphics3d.lib import micro3d_masks as masks
from modules.graphics3d.tools.common import (GROUP_IO, Refusal, file_chunk, is_path, descriptor, effector, key_values,
                                             m3d_of, named, editing, refusing, report_text, scene_chunk, stem, vector, visible)
from modules.graphics3d.tools.common import changed_text

#: Ключ меты кодера: имя файла соседа (`effectors.codecs.FILE_NAME_KEY`) и имя прочитанного (`ROOT_KEY`).
FILE_NAME_KEY = 'graphics3d.file_name'
ROOT_KEY = 'graphics3d.root'
BY_LIB = {fmt.lib: fmt for fmt in formats.MODELS}
IMPORT_DESCRIPTION = {
    'ru': 'Прочитать файл 3D-модели (m3d, glb, gltf, obj, stl, ply, 3mf, 3ds, dxf, sat) в сцену .m3d — новую или в '
          'существующую (scene): прочитанное ложится объектом, оси файла переводятся в оси Blender (Z вверх). '
          'Отвечает отчётом чтения — что прочитано и что пропущено (анимации, скины и т. п.) — и файлом сцены. '
          'SAT 7.0 читает поддерживаемые тела как редактируемые основания CAD. Для просмотра и правок используйте '
          'полученную .m3d. Соседние файлы gltf и obj (.bin, .mtl, текстуры) берутся из '
          'той же папки, если файл указан путём.',
    'en': 'Read a 3D model file (m3d, glb, gltf, obj, stl, ply, 3mf, 3ds, dxf, sat) into a .m3d scene — a new one or an '
          'existing one (scene): what is read lands as an object, the file axes become Blender\'s (Z up). Answers '
          'with a read report — what was read and what was skipped (animations, skins and so on) — and the scene '
          'file. SAT 7.0 imports supported solids as editable CAD bases. Use the resulting .m3d for viewing and '
          'editing. Neighbour files of gltf and obj (.bin, .mtl, textures) come from the same folder when the '
          'file is given by path.',
}
EXPORT_DESCRIPTION = {
    'ru': 'Записать сцену или один объект в формат: m3d, glb, gltf (+ .bin и текстуры), obj (+ .mtl и текстуры), stl, '
          'ply, 3mf, dxf, sat. SAT 7.0 переносит в миллиметрах замкнутые тела с плоскими, цилиндрическими и '
          'полными круговыми коническими гранями. Отчёт указывает пропущенные тела и причины. Историю '
          'построений сохраняет .m3d. Отвечает отчётом записи и файлом (у gltf и obj — несколькими). 3DS '
          'только читается; STEP, FBX, USD, blend здесь нет — отказ подскажет, чем заменить. Плоские форматы (stl, '
          'ply, 3mf, dxf) теряют материалы и иерархию. Для линейного SVG используйте m3d.svg() в пакете ThreeD.',
    'en': 'Write the scene or one object to a format: m3d, glb, gltf (+ .bin and textures), obj (+ .mtl and '
          'textures), stl, ply, 3mf, dxf, sat. SAT 7.0 exchanges closed solids in millimetres, with planes, '
          'cylinders and full circular conical bands. The report names skipped bodies and gives reasons. '
          '.m3d retains the construction history. Answers with a write report and the file (several for '
          'gltf and obj). 3DS is read only; STEP, FBX, USD, blend are not available here — the refusal says what to '
          'use instead. Flat formats (stl, ply, 3mf, dxf) lose materials and hierarchy. '
          'For SVG line art, use m3d.svg() in the ThreeD package.',
}
FILEPATH_HELP = {'ru': 'что читать: полный ID вложения или путь к файлу', 'en': 'what to read: a full attachment ID or a file path'}
INTO_HELP = {'ru': 'влить в эту сцену (полный ID вложения или путь .m3d); не задано — новая сцена',
             'en': 'merge into this scene (an attachment name or a .m3d path); not given — a new scene'}
NAME_HELP = {'ru': 'имя прочитанного объекта (и новой сцены)', 'en': 'the name of the read object (and of a new scene)'}
LOCATION_HELP = {'ru': 'куда поставить прочитанное, [x, y, z]', 'en': 'where to put what is read, [x, y, z]'}
ROTATION_HELP = {'ru': 'поворот прочитанного, Эйлер XYZ в радианах [x, y, z]',
                 'en': 'rotation of what is read, Euler XYZ in radians [x, y, z]'}
SCENE_HELP = {'ru': 'какая сцена: полный ID вложения или путь', 'en': 'which scene: a full attachment ID or a path'}
FORMAT_HELP = {'ru': 'во что: m3d, glb, gltf, obj, stl, ply, 3mf, dxf, sat',
               'en': 'into what: m3d, glb, gltf, obj, stl, ply, 3mf, dxf, sat'}
OBJECT_HELP = {'ru': 'записать только этот объект (с потомками)', 'en': 'write only this object (with its children)'}
FILE_HELP = {'ru': 'имя файла без расширения; деф. — имя сцены', 'en': 'file name without extension; default — the '
                                                                       'scene name'}
SMOOTHING_HELP = {'ru': 'только OBJ, number для номеров и имён (по умолчанию), mask для масок 32 бит',
                  'en': 'OBJ only, number for group numbers or labels (default), mask for 32-bit masks'}
PARAMETERS_HELP = {
    'ru': 'по одной строке «ключ: значение». PLY binary (true), triangles (false сохраняет многоугольники). '
          'glTF/OBJ bake_size в px. 3MF unit (millimeter, meter, …). OBJ smoothing (number или mask)',
    'en': 'one key: value per line. PLY binary (true), triangles (false preserves polygons). '
          'glTF/OBJ bake_size in px. 3MF unit (millimeter, meter, …). OBJ smoothing (number or mask)'}


def _safe(reference):
    """Ссылка на соседа → относительный путь внутри папки главного файла; уходящая из неё — `None`."""
    path = unquote(str(reference)).replace('\\', '/')
    if not path or path.startswith('/') or ':' in path:
        return None
    path = posixpath.normpath(path)
    if path == '.' or path == '..' or path.startswith('../'):
        return None
    return path


async def neighbours(path, fmt, chunk):
    """Соседи файла по пути: `{относительный путь: байты}` — какие нужны, спрашивает анализатор модуля
    (`analyzer_model_references`, кодек либы в пуле); тул берёт их из папки главного файла, пока список растёт."""
    if not fmt.files or not is_path(path):
        return {}
    separator = '/' if '/' in path else '\\'
    folder = path.rsplit(separator, 1)[0]
    budget = limits.NEIGHBOURS_BYTES
    found, missing = {}, set()
    for _ in range(limits.NEIGHBOUR_ROUNDS):
        asked = await effector('analyzer_model_references').invoke_async(chunk, {'resources': found})
        fresh = [str(item) for item in asked.get('value') or () if str(item) not in found and str(item) not in missing]
        if not fresh:
            break
        for reference in fresh:
            relative = _safe(reference)
            try:
                if relative is None:
                    raise Refusal(reference)
                neighbour = await file_chunk(folder + separator + relative.replace('/', separator))
            except Refusal:
                missing.add(reference)       # нет файла или вне папки — кодек назовёт его пропущенным
                continue
            if neighbour.size > budget:
                missing.add(reference)
                continue
            budget -= neighbour.size
            found[reference] = bytes(await neighbour.read_all_async())
    return found


@editing
async def import_model(filepath, scene=None, name=None, location=None, rotation=None, smoothing=None):
    chunk, fmt = await scene_chunk(filepath, allow_exchange=True)
    if smoothing is not None and (fmt is not formats.OBJ or smoothing not in ('number', 'mask')):
        raise Refusal(texts.text('bad_argument', error='smoothing is for OBJ only (number or mask)'))
    place = {}
    if location:
        place['location'] = vector(location, 'location')
    if rotation:
        place['rotation'] = vector(rotation, 'rotation')
    object_name = (name or '').strip() or stem(chunk, filepath)
    target, target_name = None, None
    if scene and scene.strip():
        target, target_fmt = await scene_chunk(scene)
        target = await m3d_of(target, target_fmt)
        target_name = stem(target, scene)
    if fmt is formats.M3D:
        if target is None:
            raise Refusal(texts.text('m3d_import'))
        return await merge_into(target, scene, chunk, object_name, place)
    parameters = dict(place, name=object_name, resources=await neighbours(filepath, fmt, chunk))
    if smoothing is not None:
        parameters['smoothing'] = smoothing
    if target is not None:
        parameters['into'] = bytes(await target.read_all_async())
    made = await effector(f'decoder_model_{fmt.name}').invoke_async(chunk, parameters)
    result = named(made, target_name or object_name, previous=target)
    found, root = made.meta.find_visible(ROOT_KEY)
    lines = [texts.text('imported', file=filepath, object=root if found else object_name)]
    if target is not None:
        lines.append(changed_text(scene))
    return '\n'.join(lines + report_text(made)), result


async def merge_into(target, scene, other, object_name, place):
    """Сцена `.m3d` в другую сцену `.m3d` — шагом `merge` обработчика правки (объекты другой — под узлом с именем)."""
    made = await effector('processor_model_apply').invoke_async(
        target, {'steps': [dict(place, op='merge', data=bytes(await other.read_all_async()), name=object_name)]})
    result = named(made, stem(target, scene), previous=target)
    lines = [changed_text(scene)]
    return '\n'.join(lines + report_text(made)), result


MERGE_DESCRIPTION = {
    'ru': 'Влить другую сцену в эту: объекты другой сцены встают под новый объект с именем name, '
          'его поза — location / rotation. Для SAT используйте import_model с аргументом scene. '
          'Сохраняет настройки сцены назначения и численные координаты без пересчёта единиц. '
          'Отчёт показывает состав, активную камеру и переименования. Возвращает новую версию.',
    'en': 'Merge another scene into this one: the objects of the other scene go under a new object named name, '
          'posed by location / rotation. For SAT, use import_model with its scene argument. '
          'Keeps destination settings and numeric coordinates without unit conversion. Returns the new '
          'scene version and a report of object counts, active camera and renames.'}


@editing
async def merge_scenes(scene, other, name=None, location=None, rotation=None):
    target, target_fmt = await scene_chunk(scene)
    target = await m3d_of(target, target_fmt)
    source, source_fmt = await scene_chunk(other)
    source = await m3d_of(source, source_fmt)
    place = {}
    if location:
        place['location'] = vector(location, 'location')
    if rotation:
        place['rotation'] = vector(rotation, 'rotation')
    return await merge_into(target, scene, source, (name or '').strip() or stem(source, other), place)


def _export_options(text, target):
    allowed = masks.EXPORT_OPTIONS.get(target, ())
    if not allowed and str(text or '').strip():
        raise Refusal(texts.text('bad_argument', error=f'{target}: no export parameters. Got {text!r}'))
    values = key_values(text, allowed, f'{target} parameters')
    options = {}
    for key in ('binary', 'triangles'):
        if key in values:
            word = values[key].lower()
            if word not in ('true', 'false'):
                raise Refusal(texts.text('bad_argument', error=f'{key}: true or false, got {word!r}'))
            options[key] = word == 'true'
    if 'bake_size' in values:
        try:
            options['bake_size'] = int(values['bake_size'])
        except ValueError:
            raise Refusal(texts.text('bad_argument', error='bake_size: a whole number of pixels')) from None
        low, high = limits.BAKE_SIDE
        if not low <= options['bake_size'] <= high:
            raise Refusal(texts.text('bad_argument', error=f'bake_size: from {low} to {high}'))
    for key in ('unit', 'smoothing'):
        if key in values:
            options[key] = values[key]
    return options


@refusing
async def export_model(scene, format, object_name=None, name=None, parameters=None):
    try:
        lib_format = masks.check_format(format, write=True)
    except masks.FormatError as error:
        raise Refusal(str(error)) from error
    target = BY_LIB[lib_format]
    options = _export_options(parameters, lib_format)
    chunk, fmt = await scene_chunk(scene)
    source = await m3d_of(chunk, fmt)
    file_name = (name or '').strip() or stem(chunk, scene)
    node = (object_name or '').strip()
    if target is formats.M3D:
        if node:
            raise Refusal(texts.text('m3d_part'))
        result = (named(source, file_name),)
        lines = [texts.text('exported', scene=visible(chunk) or scene, files=visible(result[0]))]
        return '\n'.join(lines + report_text(source)), result[0]
    made = await effector(f'encoder_model_{target.name}').invoke_async(
        source, dict(options, node=node, name=file_name))
    parts = made if isinstance(made, (list, tuple)) else (made,)
    result = []
    for part in parts:
        found, file = part.meta.find_visible(FILE_NAME_KEY)
        tail = str(file).rsplit('.', 1)[0] if found and file else file_name
        result.append(named(part, tail))
    lines = [texts.text('exported', scene=visible(chunk) or scene,
                        files=', '.join(visible(part) for part in result))]
    if len(result) > 1:
        lines.append(texts.text('neighbours'))
    return '\n'.join(lines + report_text(parts[0])), *result


def tools(settings):
    return [
        (descriptor('import_model', IMPORT_DESCRIPTION,
                    [ToolArgument('filepath', 'text', FILEPATH_HELP),
                     ToolArgument('scene', 'text', INTO_HELP, optional=True),
                     ToolArgument('name', 'text', NAME_HELP, optional=True),
                     ToolArgument('location', 'text', LOCATION_HELP, optional=True),
                     ToolArgument('rotation', 'text', ROTATION_HELP, optional=True),
                     ToolArgument('smoothing', 'text', SMOOTHING_HELP, optional=True)],
                    group=GROUP_IO), import_model),
        (descriptor('export_model', EXPORT_DESCRIPTION,
                    [ToolArgument('scene', 'text', SCENE_HELP),
                     ToolArgument('format', 'text', FORMAT_HELP),
                     ToolArgument('object_name', 'text', OBJECT_HELP, optional=True),
                     ToolArgument('name', 'text', FILE_HELP, optional=True),
                     ToolArgument('parameters', 'text', PARAMETERS_HELP, optional=True)],
                    group=GROUP_IO), export_model),
        (descriptor('merge_scenes', MERGE_DESCRIPTION,
                    [ToolArgument('scene', 'text', SCENE_HELP),
                     ToolArgument('other', 'text', {'ru': 'какую сцену влить: полный ID вложения или путь',
                                                    'en': 'which scene to merge in: a full attachment ID or a path'}),
                     ToolArgument('name', 'text', NAME_HELP, optional=True),
                     ToolArgument('location', 'text', LOCATION_HELP, optional=True),
                     ToolArgument('rotation', 'text', ROTATION_HELP, optional=True)],
                    group=GROUP_IO), merge_scenes),
    ]
