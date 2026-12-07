# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты модуля для агента на двух языках (навык tools §9а: тул сам ничего не переводит — словарь и язык системы).
Язык — глобальная переменная `kernel_language`; нет текста на языке — английский. Механизм защиты библиотеки
(вегетативный запас) в текстах не упоминается: «слишком тяжело» — без слов о том, почему."""
from modules.graphics3d import state

LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'

TEXTS = {
    'no_scene': {'ru': 'укажите сцену в scene: полный ID вложения, либо путь к файлу.',
                 'en': 'give the scene in scene: a full attachment ID or a file path.'},
    'missing_id': {'ru': 'вложение с ID {name} не найдено в доступной ленте.',
                   'en': 'attachment ID {name} was not found in the accessible feed.'},
    'ambiguous_id': {'ru': 'ID {name} соответствует нескольким вложениям.',
                     'en': 'attachment ID {name} matches multiple attachments.'},
    'not_found': {'ru': 'вложения {name} нет ни в этой ленте, ни выше; путь к файлу пишется со слешем.',
                  'en': 'there is no attachment {name} in this feed or above it; a file path is written with a slash.'},
    'no_file': {'ru': 'файла {path} нет или он не читается ({error}).',
                'en': 'the file {path} does not exist or cannot be read ({error}).'},
    'not_scene': {'ru': '{name} — не 3D-сцена: по содержимому это не m3d, glTF, OBJ, STL, PLY, 3MF, 3DS, DXF или SAT.',
                  'en': '{name} is not a 3D scene: by its content it is not m3d, glTF, OBJ, STL, PLY, 3MF, 3DS, DXF '
                        'or SAT.'},
    'exchange_scene': {'ru': '{name} — формат обмена {format}. Сначала прочитайте его через import_model, '
                              'затем используйте полученную сцену .m3d.',
                       'en': '{name} is a {format} exchange file. Import it with import_model and use the '
                             'resulting .m3d scene.'},
    'bad_name': {'ru': 'имя сцены {name!r} не годится для имени файла: {error}',
                 'en': 'the scene name {name!r} does not work as a file name: {error}'},
    'bad_argument': {'ru': 'неверный аргумент: {error}', 'en': 'invalid argument: {error}'},
    'one_of': {'ru': 'аргумент {argument}: одно из {choices}, получено {value!r}.',
               'en': 'argument {argument}: one of {choices}, got {value!r}.'},
    'too_heavy': {'ru': 'сцена слишком тяжёлая для этой операции: упростите её (меньше полигонов, деталей, размер '
                        'кадра) и повторите.',
                  'en': 'the scene is too heavy for this operation: simplify it (fewer polygons, parts, a smaller '
                        'frame) and try again.'},
    'failed': {'ru': 'не удалось: {error}', 'en': 'failed: {error}'},
    'created': {'ru': 'Сцена создана: {file} (пустая, {unit} м в единице сцены; ламп и камер нет — рендер возьмёт '
                      'стандартный свет и ракурс 3/4). Для продолжения скопируйте полный ID вложения из этого ответа.',
                'en': 'Scene created: {file} (empty, {unit} m per scene unit; no lights or cameras — a render takes '
                      'the default light and a 3/4 view). Copy the full attachment ID on this reply to continue.'},
    'shot': {'ru': 'Тестовый рендер {scene}: разметка {level}, {where}, {width}x{height}, {engine}.',
             'en': 'Test render of {scene}: {level} markup, {where}, {width}x{height}, {engine}.'},
    'shot_plain': {'ru': 'Тестовый рендер {scene}: нормальное качество, {where}, {width}x{height}, {engine}.',
                   'en': 'Test render of {scene}: normal quality, {where}, {width}x{height}, {engine}.'},
    'shot_default': {'ru': 'виды по умолчанию', 'en': 'the default views'},
    'preview': {'ru': 'Проверка видами {scene}: {views}, {projection}, разметка {level}, кадр — {target}, '
                       '{width}x{height}.',
                'en': 'Views check of {scene}: {views}, {projection}, {level} markup, framing {target}, '
                      '{width}x{height}.'},
    'preview_all': {'ru': 'вся сцена', 'en': 'the whole scene'},
    'preview_legend_limit': {'ru': 'Разметка {level} превысила предел легенды ({limit} видимых позиций). '
                                   'Попробуйте SURFACE или OBJECT либо сузьте объект или набор видов.',
                             'en': '{level} markup exceeded the legend limit ({limit} visible entries). '
                                   'Try SURFACE or OBJECT, or narrow the object or the set of views.'},
    'engine_card': {'ru': 'видеокарта', 'en': 'graphics card'},
    'engine_software_gpu': {'ru': 'программный GPU-драйвер', 'en': 'software GPU driver'},
    'engine_scanline': {'ru': 'сканлайн', 'en': 'scanline'},
    'engine_with_paths': {'ru': '{engine} ({paths})', 'en': '{engine} ({paths})'},
    'ascii': {'ru': 'ASCII-рендер {scene}:', 'en': 'ASCII render of {scene}:'},
    'rendering': {'ru': 'Рендер идёт: {share} ({unit} {done}/{total}).',
                  'en': 'Rendering: {share} ({unit} {done}/{total}).'},
    'render_shot': {'ru': 'Кадр {index}/{total} — {label}.', 'en': 'Frame {index}/{total} — {label}.'},
    'render_frame_details': {'ru': '{width}×{height}, {engine}.', 'en': '{width}×{height}, {engine}.'},
    'render_frame_group': {'ru': 'Готовые кадры', 'en': 'Rendered frames'},
    'render_frames_done': {'ru': 'Сцена {scene}. Готовых кадров: {count}.',
                           'en': 'Scene {scene}. Completed frames: {count}.'},
    'rendered': {'ru': 'Рендер {scene}: {engine}, {where}, {width}x{height}.',
                 'en': 'Render of {scene}: {engine}, {where}, {width}x{height}.'},
    'rendered_samples': {'ru': 'Сэмплов на сторону пикселя: {count}.', 'en': 'Samples per pixel side: {count}.'},
    'rendered_passes': {'ru': 'Проходов по одному пути на пиксель: {count}.',
                       'en': 'Passes with one path per pixel: {count}.'},
    'rendered_seed': {'ru': 'Зерно выборок: {seed}.', 'en': 'Sampling seed: {seed}.'},
    'render_seed_engine': {'ru': 'seed поддерживается движками {engines}.',
                           'en': 'seed is supported by {engines}.'},
    'render_initial_paths': {'ru': 'Начальных путей на пиксель: {count}.', 'en': 'Initial paths per pixel: {count}.'},
    'render_initial_rays': {'ru': 'Начальных лучей на пиксель: {count}.', 'en': 'Initial rays per pixel: {count}.'},
    'render_request': {'ru': 'Запрос рендера {scene}: {engine}, {width}x{height}.',
                       'en': 'Render request for {scene}: {engine}, {width}x{height}.'},
    'render_work_budget': {'ru': 'Исчерпан бюджет вычислений рендера. {detail}',
                           'en': 'Render work budget exceeded. {detail}'},
    'render_memory_budget': {'ru': 'Исчерпан бюджет памяти рендера. {detail}',
                             'en': 'Render memory budget exceeded. {detail}'},
    'render_other_limit': {'ru': 'Достигнут предел рендера. {detail}', 'en': 'Render limit reached. {detail}'},
    'render_process_lost': {'ru': 'Потерян процесс трассировки. {detail}', 'en': 'Render process lost. {detail}'},
    'render_queue_timeout': {'ru': 'Истёк срок ожидания очереди на рендер.',
                             'en': 'Timed out while waiting in the render queue.'},
    'render_worker_timeout': {'ru': 'Истёк срок задачи воркера рендера.',
                              'en': 'The render worker task timed out.'},
    'render_lease_expired': {'ru': 'Истёк срок аренды воркера рендера.', 'en': 'The render worker lease expired.'},
    'render_worker_lost': {'ru': 'Воркер рендера завершился досрочно (код выхода {code}).',
                           'en': 'The render worker exited early (exit code {code}).'},
    'render_pool_closed': {'ru': 'Пул воркеров рендера закрыт.', 'en': 'The render worker pool closed.'},
    'render_last_stage': {'ru': 'Последний известный этап — {stage}.', 'en': 'Last known stage: {stage}.'},
    'render_prepare': {'ru': 'подготовка сцены', 'en': 'scene preparation'},
    'render_queue': {'ru': 'ожидание очереди', 'en': 'waiting in the render queue'},
    'render_frame': {'ru': 'расчёт кадра', 'en': 'rendering the frame'},
    'render_encode_png': {'ru': 'запись PNG', 'en': 'encoding the PNG'},
    'render_last_progress': {'ru': 'Последнее обновление хода — {progress}',
                             'en': 'Last progress update: {progress}'},
    'render_reduce_samples': {'ru': 'Сначала уменьшите samples, сохранив размер кадра.',
                              'en': 'Try fewer samples first at the same frame size.'},
    'render_reduce_work': {'ru': 'Уменьшите размер кадра или число ракурсов.',
                           'en': 'Try a smaller frame or fewer views.'},
    'render_reduce_memory': {'ru': 'Попробуйте уменьшить размер кадра, геометрию или текстуры с учётом этапа отказа.',
                             'en': 'Try reducing frame size, geometry or textures depending on the stage.'},
    'shot_auto': {'ru': 'автоматический ракурс', 'en': 'automatic framing'},
    'shot_view': {'ru': 'виды {view}', 'en': 'views {view}'},
    'shot_camera': {'ru': 'камера {camera}', 'en': 'camera {camera}'},
    'legend': {'ru': 'На картинке (короткое имя — объект, цвет, пикселей{labeled}):',
               'en': 'In the picture (short name — object, colour, pixels{labeled}):'},
    'labeled_note': {'ru': '; * — подпись не поместилась', 'en': '; * — no room for the label'},
    'nothing': {'ru': 'В кадре ничего нет: сцена пуста или всё вне кадра.',
                'en': 'Nothing is in the frame: the scene is empty or everything is off the frame.'},
    'warnings': {'ru': 'Предупреждения:', 'en': 'Warnings:'},
    'imported': {'ru': 'Прочитано: {file} → объект {object}. Сцена приложена к этому ответу.',
                 'en': 'Read: {file} → object {object}. The scene is attached to this reply.'},
    'm3d_import': {'ru': 'это уже сцена .m3d: передавайте её в scene других тулов как есть; влить её в другую сцену '
                         '— import_model со scene или merge_scenes.',
                   'en': 'this is already a .m3d scene: pass it in scene of other tools as is; to merge it into another '
                         'scene — import_model with scene, or merge_scenes.'},
    'm3d_part': {'ru': 'один объект в .m3d не записывается: возьмите glb (без потерь для мешей и материалов) или '
                       'запишите сцену целиком.',
                 'en': 'one object is not written to .m3d: take glb (lossless for meshes and materials) or write the '
                       'whole scene.'},
    # Имя новой версии в ленте агента тул не знает: занятое имя ядро продолжает припиской « (2)», « (3)»… (арх 005).
    'edit_deadline': {'ru': 'Истёк срок выполнения. {detail}\nПроверьте входную версию перед повтором.',
                      'en': 'Execution deadline expired. {detail}\nCheck the input revision before retrying.'},
    'edit_refused': {'ru': 'Вход: {scene}. Новая версия сцены не приложена.\n{reason}',
                     'en': 'Input: {scene}. No new scene revision attached.\n{reason}'},
    'changed': {'ru': 'Изменено: {scene} (вход). Для следующего шага возьмите полный ID вложения '
                      'новой сцены из этого ответа в вашей ленте.',
                'en': 'Changed: {scene} (input). For the next step use the full attachment ID '
                      'of the updated scene on this reply in your feed.'},
    'analyzed': {'ru': 'Проверка и меры сцены {scene}:', 'en': 'Checks and measures of the scene {scene}:'},
    'exported': {'ru': 'Записано: {scene} → {files}.', 'en': 'Written: {scene} → {files}.'},
    'neighbours': {'ru': 'Главный файл ссылается на соседей по их именам: сохраняйте их в одну папку под этими '
                         'именами.',
                   'en': 'The main file refers to its neighbours by these names: save them into one folder under '
                         'these names.'},
}


def language():
    found, value = state.CTX.kernel_global_try_get_atomic(LANGUAGE_VARIABLE)
    return value if found and value in ('ru', 'en') else DEFAULT_LANGUAGE


def text(key, **values):
    entry = TEXTS[key]
    return entry.get(language(), entry[DEFAULT_LANGUAGE]).format(**values)
