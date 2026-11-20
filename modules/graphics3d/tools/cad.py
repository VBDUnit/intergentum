# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Параметрическое моделирование через штатный эффектор правок (арх §7.3)."""
from kernel.tools import ToolArgument
from modules.graphics3d.tools.common import descriptor, refusing, vector
from modules.graphics3d.tools.mesh import SCENE_HELP, apply_steps

CAD_TIMEOUT = 600  # APPENDIX_tool_timeouts, graphics3d
CREATE_PART = {
    'ru': 'Создать пустое CAD-тело с базовыми плоскостями XY, XZ и YZ. '
          'Возвращает имя тела и новую версию сцены.',
    'en': 'Create an empty CAD part with the XY, XZ, and YZ base planes. '
          'Returns the part name and a new version of the scene.',
}


@refusing
async def cad_create_part(scene, name=None, location=None, rotation=None):
    step = {'op': 'cad_create_part', 'name': (name or '').strip()}
    for key, value in (('location', location), ('rotation', rotation)):
        if value is not None and value.strip():
            step[key] = vector(value, key)
    return await apply_steps(scene, [step])


def tools(settings):
    return [(descriptor('cad_create_part', CREATE_PART, [
        ToolArgument('scene', 'text', SCENE_HELP),
        ToolArgument('name', 'text', {'ru': 'имя детали (без имени — part)',
                                      'en': 'part name (defaults to part)'}, optional=True),
        ToolArgument('location', 'text', {'ru': 'место [x, y, z] в единицах сцены',
                                          'en': 'location [x, y, z] in scene units'}, optional=True),
        ToolArgument('rotation', 'text', {'ru': 'углы Эйлера XYZ [x, y, z] в радианах',
                                          'en': 'Euler XYZ rotation [x, y, z] in radians'}, optional=True),
    ], group='scene_cad', timeout=CAD_TIMEOUT), cad_create_part)]
