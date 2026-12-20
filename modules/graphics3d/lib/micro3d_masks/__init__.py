# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""micro3d_masks — общее для фасада ThreeD и кода модуля над той же сценой micro3d.

Обычный Python: только `micro3d` и стандартная библиотека; без TyphonHeavy, без файлов и
шрифтов. Одна правда об осях, позах, видах и тексте отчёта — и для скриптов агента (фасад),
и для тулов, картинок видов и сжатия истории (модуль).

    axes     таблица осей масок ↔ либы (свойство сцены, действует контекстом) и всё, что из
             неё выводится
    pose     поза объекта маски и поправка осей генератора
    views    рендер в осях масок (in_lib_axes) и виды с именами Blender
    report   отчёт действия и текст сцены по-английски
    scene    контейнер масок, единицы, что лежит в .m3d
    files    файлы чужих форматов в осях масок (import_file / export_file)
    blender  правка сцены словами Blender: создать объект по типу, изменить, модификаторы,
             материал Principled, мир, единицы, копия / объединение / родитель, текст отказа
"""

from .axes import (DEFAULT_AXES, LIB_UP, FILE_AXES, file_rotation, file_fix, set_axes, get_axes, matrix, to_lib, from_lib,
                   check_axes, default_axes, prepare, activate, deactivate, using,
                   container_rotation, generator_fix, generator_scale, mask_scale,
                   generator_to_mask, mask_to_generator, euler_to_quat, quat_to_euler,
                   quat_mul, quat_conj, quat_from_matrix, quat_from_axes, IDENTITY)
from .pose import Pose, needs_fix, parent_fix, settle_fix
from .views import (VIEWS, SIX, NINE, CORNERS, PRESETS, in_lib_axes, view_direction,
                    view_up, make_view, view_set, view_camera, MAX_SHOTS, select_shots, shot_label,
                    shot_view_set, shot_views)
from .report import (ReportTextEN, ChangesTextEN, finding_text, warning_text, stack_line,
                     codec_report, colour_name, COLOURS, STACK_CODES, ELEMENT_NAMES,
                     scene_text, scene_text_en, TEXT_WORDS)
from .scene import (CONTAINER_NAME, UNITS, container, mask_nodes, select_named, set_units, unique_name,
                    scene_axes, set_scene_axes, container_axes)
from . import blender
from .files import (EXPORT_OPTIONS, READ_FORMATS, WRITE_FORMATS, Y_UP_FORMATS, MISSING_FORMATS, FormatError,
                    format_of, check_format, import_file, export_file, append_m3d,
                    scene_inventory, assembly_text)

__version__ = "1.2.0"
