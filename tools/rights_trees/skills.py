#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Генератор блоков прав `tool-grants` навыков модулей контента и базовых дверей ролей `worker` / `reviewer`
(раскладка 05–06.11: роль — «кто ты», навык — «что умеешь»; тулы, фасады и команды модуля приходят навыком).

Деревья тулов модулей — из генераторов модулей (`images.py`, `documents.py`, `archives.py`, `video_audio.py`: одна
правда, таблицы потолков модулей); деревья трёх дверей — здесь: `run_python` (фасады модуля в `packages`, пути
«путь режим» в `paths`), `run_shell_command` (команды модуля в `commands`, те же пути), `calculate`. Права навыка
складываются с правами роли и других навыков по «ИЛИ» (Grant-API): роль даёт двери без фасадов и команд, навыки
расширяют их своим модулем.

    python tools/rights_trees/skills.py             — переписать блоки tool-grants всех навыков таблицы
    python tools/rights_trees/skills.py --check     — только сравнить (код 1, если навык разошёлся)
    python tools/rights_trees/skills.py --print S   — напечатать блок навыка S (или worker-doors / reviewer-doors)

Оснастка разработки: в систему не входит."""
import argparse
import importlib.util
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
HERE = os.path.dirname(os.path.abspath(__file__))

from modules.graphics3d import limits as L3D  # noqa: E402

CTRL = ('\\x00\\x01\\x02\\x03\\x04\\x05\\x06\\x07\\x08\\x09\\x0a\\x0b\\x0c\\x0d\\x0e\\x0f\\x10\\x11\\x12\\x13\\x14'
        '\\x15\\x16\\x17\\x18\\x19\\x1a\\x1b\\x1c\\x1d\\x1e\\x1f\\x7f\\x85\\xa0')
SCRIPT_CHARS, LINE_CHARS, EXPRESSION_CHARS, INPUTS_CHARS, CONTEXT_CHARS = 60000, 4000, 4000, 20000, 1992
PATH_CHARS = 4096

# --- двери модулей: фасады TyphonHeavy (имена `Facade(name=…)` в `.facades/_*.py`) и команды оболочки
# (`@command("…")` в `.safe_shell/*.py`) ---
FACADES = {
    'images': ('Pillow',),
    'video_audio': ('PyAV', 'OpenCV', 'Pydub'),
    'documents': ('Documents', 'Matplotlib', 'Codes'),
    'archives': ('Archives',),
    'graphics3d': ('ThreeD',),
}
DOCUMENT_READ_COMMANDS = ('pdftotext', 'pdfinfo', 'markitdown', 'pdftoppm', 'pdftocairo', 'pdfimages',
                          'zbarimg', 'cat', 'head', 'tail', 'grep', 'wc')
DOCUMENT_MAKE_COMMANDS = ('qrencode', 'pdfunite', 'pdfseparate', 'qpdf', 'pandoc', 'libreoffice', 'soffice')
COMMANDS = {
    'images': ('convert', 'identify', 'compare', 'composite', 'apngasm', 'apngdis', 'jp2a', 'montage', 'rsvg-convert',
               'image-scopes'),
    'video_audio': ('ffmpeg', 'ffprobe', 'sox', 'soxi'),
    'documents': (*DOCUMENT_MAKE_COMMANDS, *DOCUMENT_READ_COMMANDS),
    'archives': ('zip', 'unzip', 'tar', '7z', 'unrar'),
    'graphics3d': ('blender',),
    'safe_shell': ('patch',),
}

# --- навыки: (модуль, источник деревьев тулов, тулы, фасады, команды) ---
IMAGES_OPERATOR_SKIP = {'image_animate', 'image_frames', 'image_render_vector'}
SKILLS = {
    'images-basics': ('images', 'images:change', 'all-except', IMAGES_OPERATOR_SKIP, FACADES['images'],
                      COMMANDS['images']),
    'images-animation': ('images', 'images:change', 'only', {'image_animate', 'image_frames'}, FACADES['images'],
                         ('apngasm', 'apngdis', 'convert')),
    'images-vector': ('images', 'images:change', 'only', {'image_render_vector'}, (), ('rsvg-convert', 'convert')),
    'images-looking': ('images', 'images:look', 'all-except', set(), (), ()),
    'images-color-diagnostics': ('images', 'images:diagnostics', 'all-except', set(), (), ()),
    'archives-basics': ('archives', 'archives:change', 'all-except', set(), FACADES['archives'], COMMANDS['archives']),
    'video-audio-basics': ('video_audio', 'video_audio', 'all-except', {'audio_generate'}, FACADES['video_audio'],
                           COMMANDS['video_audio']),
    'video-audio-synthesis': ('video_audio', 'video_audio', 'only',
                              {'audio_generate', 'audio_measure', 'audio_compare', 'audio_summarize'}, ('Pydub',), ()),
    'documents-reading': ('documents', 'documents:reading', 'only',
                          {'read_document', 'extract_tables', 'get_metadata', 'search_document', 'extract_images',
                           'render_page', 'render_pages', 'render_pages_overview', 'read_qr', 'convert_document', 'find_documents'},
                          ('Documents', 'Codes'), DOCUMENT_READ_COMMANDS),
    'documents-qr': ('documents', 'documents', 'only', {'generate_qr'}, (), ()),
    'documents-making': ('documents', 'documents', 'only',
                         {'create_document', 'create_document_gost', 'convert_document', 'edit_document',
                          'add_office_chart', 'add_office_shape', 'plot_chart', 'plot_3d', 'plot_stat',
                          'render_formula', 'generate_qr', 'generate_barcode', 'merge_pdf', 'split_pdf',
                          'get_metadata', 'read_document', 'search_document', 'render_page', 'render_pages_overview'},
                         FACADES['documents'], DOCUMENT_MAKE_COMMANDS),
    # решение владельца 13.11: навык моделирования — ядро тулов (описания тулов — десятки тысяч токенов контекста
    # агента), прочее — соседними навыками по намерению
    'threed-modeling': ('graphics3d', 'threed', 'only',
                        {'scene_new', 'get_scene_info', 'get_object_info', 'import_model', 'export_model',
                         'create_object', 'modify_object', 'duplicate_object', 'join_objects', 'delete_object',
                         'boolean_operation', 'extrude_faces', 'inset_faces', 'bevel_edges', 'move_vertices',
                         'set_material', 'get_viewport_screenshot', 'render_preview', 'analyze_model'},
                        FACADES['graphics3d'], COMMANDS['graphics3d']),
    'threed-cad': ('graphics3d', 'threed', 'only',
                   {'cad_create_part', 'cad_sketch', 'cad_extrude', 'cad_hole',
                    'scene_new', 'get_object_info', 'analyze_model', 'get_viewport_screenshot', 'export_model'},
                   FACADES['graphics3d'], COMMANDS['graphics3d']),
    'threed-detailing': ('graphics3d', 'threed', 'only',
                         {'create_curve', 'curve_to_mesh', 'add_modifier', 'set_modifier', 'remove_modifier',
                          'apply_modifiers', 'bridge_faces', 'select_edges_by_angle', 'mesh_cleanup',
                          'separate_object', 'group_objects', 'merge_scenes', 'scene_check_settings'}, FACADES['graphics3d'], COMMANDS['graphics3d']),
    'threed-materials': ('graphics3d', 'threed', 'only',
                         {'set_material', 'set_material_nodes', 'set_texture', 'get_object_info',
                          'get_viewport_screenshot'}, FACADES['graphics3d'], COMMANDS['graphics3d']),
    'threed-rendering': ('graphics3d', 'threed', 'only',
                         {'set_material_nodes', 'set_texture', 'set_world', 'set_active_camera', 'frame_objects',
                          'render_scene', 'render_ascii'}, FACADES['graphics3d'], COMMANDS['graphics3d']),
    'threed-looking': ('graphics3d', 'threed', 'only',
                       {'get_scene_info', 'get_object_info', 'get_viewport_screenshot', 'render_preview',
                        'analyze_model', 'select_edges_by_angle', 'render_ascii'}, FACADES['graphics3d'], COMMANDS['graphics3d']),
    'threed-camera': ('graphics3d', 'threed', 'only', set(), FACADES['graphics3d'], COMMANDS['graphics3d']),
    'threed-lighting': ('graphics3d', 'threed', 'only', set(), FACADES['graphics3d'], COMMANDS['graphics3d']),
    'threed-diagnostics': ('graphics3d', 'threed', 'only', set(), FACADES['graphics3d'], COMMANDS['graphics3d']),
}
LADDER = {'get_alive_parent_id', 'send_message', 'finish_task'}


def ind(text, n):
    pad = ' ' * n
    return '\n'.join(pad + line if line else line for line in text.rstrip('\n').split('\n'))


# --- деревья ---

def length(lo, hi):
    return f'assert: str.length_in_range\nmin: {lo}\nmax: {hi}'


def all_(*inners):
    return 'assert: bool.all\ninners:\n' + '\n'.join('  - ' + ind(i, 4).lstrip() for i in inners)


def any_(*inners):
    return 'assert: bool.at_least_n\nn: 1\ninners:\n' + '\n'.join('  - ' + ind(i, 4).lstrip() for i in inners)


def not_(inner):
    return 'assert: bool.not\ninner:\n' + ind(inner, 2)


def values(items, case_sensitive=False):
    quoted = ', '.join(f'"{v}"' for v in items)
    return f'assert: str.value_in\nvalues: [{quoted}]\ncase_sensitive: {"true" if case_sensitive else "false"}'


def flag():
    return values(('true', 'false'))


def no_ctrl():
    return f'assert: str.contains_none_of_chars\nchars: "{CTRL}"'


def inside(directory='{{global.working_dir}}'):
    return any_(f'assert: path.inside\ndir: "{directory}"', 'assert: path.on_virtual')


def path_text():
    """Путь: форма строки — утверждение модуля файлов `path.is_plain_text` (полный набор управляющих и невидимых
    символов; прежде здесь — только управляющие), место — рабочая папка или виртуальный носитель."""
    return all_(f'assert: path.is_plain_text\nmax_length: {PATH_CHARS}', inside())


def integer(lo, hi, digits):
    return all_(length(1, digits), 'assert: str.chars_only_from\nchars: "0123456789"',
                f'assert: str.as_number\ninner:\n  assert: num.in_range\n  min: {lo}\n  max: {hi}')


def decimal(lo, hi, digits=12):
    return all_(length(1, digits), 'assert: str.chars_only_from\nchars: "0123456789."',
                f'assert: str.as_number\ninner:\n  assert: num.is_finite_in_range\n  min: {lo}\n  max: {hi}')


# The package and command arguments use the same two separators. Other lists have their own grammar.
NAME_SEPARATORS = (',', ';')


def listed(separators, items, *, case_sensitive, baseline=False):
    """Имена по одному, пустые элементы разрешены. Базовый набор проверяется для каждого имени."""
    if any(sep in item for item in items for sep in separators):
        raise ValueError(f'expected individual names without list separators: {items!r}')
    quoted = ', '.join(f'"{sep}"' for sep in separators)
    inner = 'assert: str.norm.trimmed\ninner:\n' + ind(values(('', *items), case_sensitive), 2)
    if baseline:
        inner = any_('assert: safe_shell.command_is_baseline', inner)
    return f'assert: str.split_each\nseparators: [{quoted}]\ninner:\n' + ind(inner, 2)


def access_pair(modes, where):
    mode = 'assert: dict.value_asserts\nkey: mode\ninner:\n' + ind(values(modes, case_sensitive=True), 2)
    path = 'assert: dict.value_asserts\nkey: path\ninner:\n' + ind(where, 2)
    return all_(mode, path)


def each_access(inner):
    return 'assert: path.each_access\ninner:\n' + ind(inner, 2)


def paths_lines(modes, module):
    """В каждой декларации `paths` допустимый режим относится к рабочей папке или виртуальному носителю."""
    return each_access(any_(access_pair(modes, inside('.')), f'assert: {module}.system_font_read'))


def door_calculate():
    return ('calculate', {'expression': length(1, EXPRESSION_CHARS), 'inputs': length(0, INPUTS_CHARS),
                          'context': length(1, CONTEXT_CHARS)})


SELECTED_INPUTS = ('assert: chunk.each_asserts\nmin: 1\nmax: 16\ninner:\n'
                   '  assert: chunk.size_in_range\n  min: 0\n  max: 2147483647')


def door_python(facades, modes):
    packages = listed(NAME_SEPARATORS, facades, case_sensitive=False) if facades else 'assert: const.false'
    return ('run_python', {'script': length(1, SCRIPT_CHARS), 'packages': packages,
                           'attachments': SELECTED_INPUTS,
                           'paths': paths_lines(modes, 'typhon_heavy'), 'inputs': length(0, INPUTS_CHARS),
                           'context': length(1, CONTEXT_CHARS)})


def door_python_file(facades, modes):
    _, direct = door_python(facades, modes)
    args = {
        'hidden_script': f'assert: "str.length_in_range"\nmin: 1\nmax: {SCRIPT_CHARS}',
        'path': any_('assert: path.inside\ndir: "{{global.working_dir}}"', 'assert: path.on_virtual'),
    }
    args.update((key, value) for key, value in direct.items() if key != 'script')
    return 'run_python_file', args


def door_package_docs(facades):
    """Справка к тем же пакетам, что у run_python (решение владельца 17.11): обзор и каждый раздел.

    Раздел — имя, не текст промпта: потолок как у короткого запроса context. Его достаточность проверяет линтер
    по настоящему каталогу фасадов. Без пакетов — пустой доступ; навык расширит оба права вместе.
    """
    return ('describe_package', {'package': values(facades) if facades else 'assert: const.false',
                                 'section': length(1, CONTEXT_CHARS), 'context': length(1, CONTEXT_CHARS)})


def door_shell(commands, modes):
    names = listed(NAME_SEPARATORS, ('publish_result', *commands), case_sensitive=True, baseline=True)
    return ('run_shell_command', {'line': length(1, LINE_CHARS), 'commands': names,
                                  'attachments': SELECTED_INPUTS, 'paths': paths_lines(modes, 'safe_shell'),
                                  'context': length(1, CONTEXT_CHARS)})


# --- тулы 3D (генератора у модуля нет: деревья здесь, по телам тулов `modules/graphics3d/tools/*.py`) ---
THREED_OBJECT_TYPES = ('CUBE', 'PLANE', 'GRID', 'UV_SPHERE', 'ICO_SPHERE', 'CYLINDER', 'CONE', 'TORUS', 'CIRCLE',
                       'PYRAMID', 'TUBE', 'CISTERN', 'SPINDLE', 'TORUS_KNOT', 'HEDRA', 'TEAPOT', 'LOGO', 'TEXT', 'EMPTY',
                       'LIGHT', 'CAMERA')
THREED_RULES = ('FLOATING', 'INTERPENETRATION', 'INSIDE_OUT', 'OPEN', 'OFF_FRAME', 'TINY', 'TOUCHING', 'NO_EFFECT',
                'EMPTY_RESULT', 'DEGENERATE', 'NOT_TOUCHING', 'TOUCH_ONLY', 'SELF_INTERSECT', 'INTERSECTS',
                'INSIDE_ANOTHER', 'NEAREST')


def signed(lo, hi, digits=16):
    """Число со знаком (сдвиг, длина): цифры, точка, минус, экспонента — и конечное в диапазоне."""
    return all_(length(1, digits), 'assert: str.chars_only_from\nchars: "0123456789.-+e"',
                f'assert: str.as_number\ninner:\n  assert: num.is_finite_in_range\n  min: {lo}\n  max: {hi}')


def threed_tools():
    scene = path_text()
    name = all_(length(1, 120), no_ctrl(), 'assert: str.contains_none_of_chars\nchars: "/\\\\:*?\\"<>|"')
    vector = all_(length(5, 64), 'assert: str.chars_only_from\nchars: "0123456789.,-+e[] "')
    names = all_(length(1, 4000), no_ctrl(), 'assert: str.contains_none_of_chars\nchars: "/\\\\:*?\\"<>|"')
    lines = lambda n: all_(length(1, n), no_ctrl().replace('\\x0a', ''))
    cad_yaml = lines(L3D.CAD_SPEC_CHARS)
    cad_length = all_(signed(0, L3D.MAX_LENGTH), not_(signed(0, 0)))
    cad_points = all_(length(3, L3D.CAD_SPEC_CHARS),
                      'assert: str.chars_only_from\nchars: "0123456789.,-+eE \\n"')
    cad_recess = all_(length(3, 64), 'assert: str.chars_only_from\nchars: "0123456789.,-+eE "')
    index = 'assert: str.norm.trimmed\ninner:\n' + ind(integer(0, 9999, 4), 2)
    index_list = 'assert: str.split_each\nseparators: [","]\ninner:\n' + ind(index, 2)
    contour_part = 'assert: str.split_nth_asserts\nseparators: [":"]\nn: {n}\ninner:\n'
    contour_indices = all_(length(6, L3D.CAD_SPEC_CHARS),
                           contour_part.format(n=1) + ind(values(('only', 'except')), 2),
                           contour_part.format(n=2) + ind(index_list, 2),
                           not_(contour_part.format(n=3) + ind(length(0, L3D.CAD_SPEC_CHARS), 2)))
    # Камеры разрешаются по именам текущей сцены. Тулы проверяют списки видов и камер.
    render_selectors = all_(length(0, 2048), no_ctrl())
    layout = values(('frames', 'collage'))
    params = lines(4000)
    target = any_(name, vector)
    pose = {'location': vector, 'rotation': vector, 'scale': vector}
    return (
        ('scene_new', {'name': name, 'unit': decimal(0.0001, 1000)}),
        ('get_scene_info', {'scene': scene, 'faces': flag()}),
        ('get_object_info', {'scene': scene, 'object_name': name, 'face': cad_yaml}),
        ('cad_create_part', {'scene': scene, 'name': name, 'location': vector, 'rotation': vector}),
        ('cad_sketch', {'scene': scene, 'part': name, 'name': name, 'entities': cad_yaml, 'plane': name,
                        'face': cad_yaml, 'tolerance': cad_length}),
        ('cad_extrude', {'scene': scene, 'part': name, 'sketch': name, 'depth': cad_length,
                         'mode': values(('NEW', 'ADD', 'CUT')), 'through': flag(),
                         'direction': values(('1', '-1')), 'contours': any_(values(('all',)), contour_indices),
                         'name': name}),
        ('cad_hole', {'scene': scene, 'part': name, 'face': cad_yaml, 'points': cad_points,
                      'diameter': cad_length, 'depth': cad_length, 'counterbore': cad_recess,
                      'countersink': cad_recess, 'name': name}),
        ('create_object', {'scene': scene, 'type': values(THREED_OBJECT_TYPES), 'name': name, **pose, 'parent': name,
                           'target': target, 'parameters': params}),
        ('modify_object', {'scene': scene, 'object_name': name, **pose, 'parent': any_(length(0, 0), name),
                           'target': any_(length(0, 0), target), 'parameters': params, 'cast_shadows': flag(),
                           'receive_shadows': flag(), 'name': name}),
        ('duplicate_object', {'scene': scene, 'object_name': name, 'name': name, **pose,
                              'count': integer(1, 256, 3), 'offset': vector}),
        ('group_objects', {'scene': scene, 'objects': names, 'name': name}),
        ('join_objects', {'scene': scene, 'objects': names, 'name': name}),
        ('separate_object', {'scene': scene, 'object_name': name}),
        ('create_curve', {'scene': scene, 'points': lines(200000), 'closed': flag(), 'holes': lines(200000),
                          'steps': integer(1, 64, 2), 'name': name, 'location': vector, 'rotation': vector}),
        ('curve_to_mesh', {'scene': scene, 'object_name': name,
                           'operation': values(('EXTRUDE', 'REVOLVE', 'SWEEP', 'LOFT', 'APEX')), 'path': name,
                           'second': name, 'parameters': params, 'name': name}),
        ('set_material', {'scene': scene, 'object_name': name, 'material_name': name,
                          'type': values(('STANDARD', 'GLASS', 'SHADOW_CATCHER')), 'parameters': params,
                          'faces': names}),
        ('set_material_nodes', {'scene': scene, 'object_name': name, 'material_name': name,
                                'nodes': lines(INPUTS_CHARS)}),
        ('set_texture', {'scene': scene, 'object_name': name,
                         'texture_type': values(('CHECKER', 'NOISE', 'GRADIENT', 'IMAGE')),
                         'input': values(('base_color', 'roughness', 'metallic', 'emission_color', 'normal')),
                         'image': path_text(),
                         'mapping': values(('UV', 'XYZ', 'PLANAR', 'BOX', 'CYLINDRICAL', 'SPHERICAL', 'SCREEN',
                                            'DIRECTION')),
                         'parameters': params}),
        ('set_world', {'scene': scene, 'color': vector, 'strength': decimal(0, 1000000), 'visible': flag()}),
        ('set_active_camera', {'scene': scene, 'camera': name}),
        ('frame_objects', {'scene': scene, 'camera': name, 'objects': name,
                           'fit': values(('tight', 'box', 'sphere')), 'margin': decimal(1, 10)}),
        ('extrude_faces', {'scene': scene, 'object_name': name, 'faces': names, 'amount': signed(-1e6, 1e6)}),
        ('inset_faces', {'scene': scene, 'object_name': name, 'faces': names, 'amount': decimal(0, 1)}),
        ('bevel_edges', {'scene': scene, 'object_name': name, 'edges': names, 'amount': signed(-1e6, 1e6)}),
        ('bridge_faces', {'scene': scene, 'object_name': name, 'faces': names}),
        ('move_vertices', {'scene': scene, 'object_name': name, 'vertices': names, 'offset': vector}),
        ('select_edges_by_angle', {'scene': scene, 'object_name': name, 'angle': decimal(0, 180)}),
        ('mesh_cleanup', {'scene': scene, 'object_name': name,
                          'operation': values(('MERGE_BY_DISTANCE', 'DISSOLVE_DEGENERATE', 'RECALC_NORMALS',
                                               'AUTO_SMOOTH', 'TO_POLY', 'TO_MESH')),
                          'threshold': decimal(0, 1000000)}),
        ('add_modifier', {'scene': scene, 'object_name': name,
                          'type': values(('BEVEL', 'SIMPLE_DEFORM', 'SMOOTH_BY_ANGLE', 'EDGE_SPLIT')),
                          'parameters': params}),
        ('set_modifier', {'scene': scene, 'object_name': name, 'modifier': name, 'parameters': params}),
        ('remove_modifier', {'scene': scene, 'object_name': name, 'modifier': name}),
        ('apply_modifiers', {'scene': scene, 'object_name': name}),
        ('boolean_operation', {'scene': scene, 'object_name': name, 'target': name,
                               'operation': values(('UNION', 'DIFFERENCE', 'INTERSECT')), 'as_mesh': flag()}),
        ('delete_object', {'scene': scene, 'object_name': names}),
        ('scene_check_settings', {'scene': scene, 'rule': values(THREED_RULES), 'enabled': flag(),
                                  'threshold': decimal(0, 1000000), 'ignore': names, 'unignore': names,
                                  'tolerance': decimal(0, 1), 'surfaces_enabled': flag(),
                                  'surface_angle': decimal(0, 180), 'object_name': name}),
        ('analyze_model', {'scene': scene, 'object_name': name, 'camera': name,
                           'resolution_x': integer(16, 4096, 4), 'resolution_y': integer(16, 4096, 4)}),
        ('get_viewport_screenshot', {'scene': scene, 'level': values(('SURFACE', 'POLYGON', 'OBJECT', 'MATERIAL')),
                                     'views': render_selectors, 'camera': render_selectors,
                                     'resolution_x': integer(16, 4096, 4), 'resolution_y': integer(16, 4096, 4),
                                     'markup': flag(), 'hardware': flag(), 'max_size': integer(64, 2048, 4),
                                     'layout': layout}),
        ('render_preview', {'scene': scene, 'objects': name,
                            'views': render_selectors,
                            'level': values(('SURFACE', 'POLYGON', 'OBJECT', 'MATERIAL')),
                            'projection': values(('ORTHO', 'PERSP')), 'size': integer(64, 1024, 4),
                            'camera': render_selectors, 'layout': layout}),
        ('render_scene', {'scene': scene,
                          'engine': values(('WORKBENCH', 'EEVEE', 'CYCLES', 'RAYCAST', 'RAYTRACE', 'PROGRESSIVE')),
                          'resolution_x': integer(16, 4096, 4), 'resolution_y': integer(16, 4096, 4),
                          'samples': integer(1, 64, 2), 'camera': render_selectors, 'views': render_selectors,
                          'layout': layout, 'seed': integer(*L3D.RENDER_SEED, 10)}),
        ('render_ascii', {'scene': scene, 'cols': integer(20, 200, 3), 'rows': integer(10, 100, 3),
                          'mode': values(('BRIGHTNESS', 'BLOCK', 'BLOCK5', 'BLOCK3')),
                          'ramp': all_(length(2, 64), no_ctrl()), 'invert': flag(),
                          'views': render_selectors, 'camera': render_selectors}),
        ('import_model', {'filepath': path_text(), 'scene': scene, 'name': name, 'location': vector,
                          'rotation': vector, 'smoothing': values(('number', 'mask'), case_sensitive=True)}),
        ('export_model', {'scene': scene,
                          'format': values(('m3d', 'glb', 'gltf', 'obj', 'stl', 'ply', '3mf', 'dxf', 'sat')),
                          'object_name': name, 'name': name,
                          'parameters': all_(length(1, 400), no_ctrl().replace('\\x0a', ''))}),
        ('merge_scenes', {'scene': scene, 'other': path_text(), 'name': name, 'location': vector,
                          'rotation': vector}),
    )


# --- деревья тулов модулей из их генераторов ---

def _load(name):
    spec = importlib.util.spec_from_file_location(f'rights_trees_{name}', os.path.join(HERE, f'{name}.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _section(source):
    if source.startswith('images:'):
        return _load('images').section(source.split(':', 1)[1])
    if source == 'archives:change':
        archives = _load('archives')
        return archives.render(archives.TREES['change'])
    if source == 'video_audio':
        return _load('video_audio').section()
    if source in ('documents', 'documents:reading'):
        return _load('documents').block(text_exports=source == 'documents:reading')
    raise ValueError(source)


def _blocks(section):
    """Текст секции `tools:` → {тул: текст блока `  - tool: …` до следующего тула}."""
    out = {}
    for chunk in re.split(r'\n(?=  - tool: )', section.split('tools:\n', 1)[1].rstrip('\n')):
        out[re.match(r'  - tool: (\S+)', chunk).group(1)] = chunk.rstrip('\n')
    return out


def _file_tools(skill):
    path = os.path.join(ROOT, 'modules', 'files', '.skills', skill, 'SKILL.md')
    with open(path, encoding='utf-8') as stream:
        match = FENCE.search(stream.read())
    if match is None:
        raise ValueError(f'no tool-grants block in {path}')
    section = match.group().removesuffix('```\n').split('\ndeny:', 1)[0]
    return _blocks(section)


def _render(tool, arguments):
    lines = [f'  - tool: {tool}', '    arguments:']
    for name, tree in arguments.items():
        lines += [f'      {name}:', '        constraint: |', ind(tree, 10)]
    return '\n'.join(lines)


def skill_block(skill):
    module, source, mode, names, facades, commands = SKILLS[skill]
    if source == 'threed':
        tools = {tool: _render(tool, args) for tool, args in threed_tools()}
    else:
        tools = _blocks(_section(source))
    chosen = [t for t in tools if t not in LADDER and ((mode == 'only') == (t in names) if mode == 'only'
                                                                            else t not in names)]
    parts = [tools[t] for t in chosen]
    if source == 'threed':
        directory = '{{global.kernel_local_launch_dir}}/modules/graphics3d/.skills/' + skill + '/scripts'
        # Standard installations can enumerate this skill's own scripts; custom installations use INDEX.md.
        parts.append(_render('list_dir', {
            'path': all_('assert: path.is_plain_text\nmax_length: 4096', f'assert: path.inside\ndir: "{directory}"'),
            'filter': values(('*', '*.py')), 'max_depth': values(('1',)), 'max_lines': integer(1, 100, 3),
            'max_line_length': integer(64, 1000000, 7), 'format': values(('text',)),
        }))
    if skill in ('documents-reading', 'documents-making'):
        parts.extend(_file_tools('files-read').values())
        if skill == 'documents-making':
            writable = _file_tools('files')
            parts.extend(writable[name] for name in ('apply_diff', 'write_file'))
    modes = ('r',) if skill == 'documents-reading' else ('r', 'w', 'rw')
    if facades:
        parts.append(_render(*door_python(facades, modes)))
        parts.append(_render(*door_python_file(facades, modes)))
        parts.append(_render(*door_package_docs(facades)))
    if commands:
        parts.append(_render(*door_shell(commands, modes)))
    return 'tools:\n' + '\n'.join(parts) + '\ndeny: []\n'


def role_reading():
    """Generate the stock read grants for the working directory from the files-read skill."""
    grants = '\n'.join(_file_tools('files-read').values())
    folder_or_virtual = (r'(?m)^([ ]*)- assert: bool.at_least_n\n\1  n: 1\n\1  inners:\n'
                         r'\1    - assert: path.inside\n\1      dir: "\{\{global.working_dir\}\}"\n'
                         r'\1    - assert: path.on_virtual')
    grants = re.sub(folder_or_virtual, r'\1- assert: path.inside\n\1  dir: "{{global.working_dir}}"', grants)
    if 'path.on_virtual' in grants:
        raise ValueError('review the files-read path constraints before generating working-folder grants')
    return grants + '\n'


def role_doors(role):
    modes = ('r', 'w', 'rw') if role == 'worker' else ('r',)
    parts = [_render(*door_calculate()), _render(*door_python((), modes)),
             _render(*door_python_file((), modes)), _render(*door_package_docs(()))]
    if role == 'worker':
        parts.append(_render(*door_shell(COMMANDS['safe_shell'], modes)))
    return '\n'.join(parts) + '\n'


# --- запись в SKILL.md ---

def skill_path(skill):
    return os.path.join(ROOT, 'modules', SKILLS[skill][0], '.skills', skill, 'SKILL.md')


FENCE = re.compile(r'```tool-grants\n.*?\n```\n', re.S)


def replaced(text, block):
    fenced = '```tool-grants\n' + block + '```\n'
    if FENCE.search(text):
        return FENCE.sub(lambda _m: fenced, text, count=1)
    anchor = re.search(r'^## Tools(?: you get[^\n]*)?\n(.*?)(?=^## )', text, re.S | re.M)
    if anchor is None:
        raise ValueError('no «## Tools you get» section and no tool-grants block')
    end = anchor.end()
    return text[:end].rstrip('\n') + '\n\n' + fenced + '\n' + text[end:]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--print', dest='show')
    options = parser.parse_args(argv)
    if options.show:
        if options.show == 'role-reading':
            sys.stdout.write(role_reading())
        elif options.show in ('worker-doors', 'reviewer-doors'):
            sys.stdout.write(role_doors(options.show.split('-')[0]))
        else:
            sys.stdout.write(skill_block(options.show))
        return 0
    stale = []
    for skill in SKILLS:
        path = skill_path(skill)
        if not os.path.isfile(path):
            print(f'нет навыка: {path}')
            stale.append(skill)
            continue
        with open(path, encoding='utf-8') as stream:
            text = stream.read()
        fresh = replaced(text, skill_block(skill))
        if fresh == text:
            continue
        stale.append(skill)
        if not options.check:
            with open(path, 'w', encoding='utf-8') as stream:
                stream.write(fresh)
    if stale:
        print(('разошлись: ' if options.check else 'записаны: ') + ', '.join(stale))
    return 1 if options.check and stale else 0


if __name__ == '__main__':
    sys.exit(main())
