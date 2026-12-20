# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Права тулов в навыках 3D — настоящие ограничения (решение владельца 02.11:
«безобидных аргументов не бывает»; деревья — `tools/rights_trees/skills.py`, `threed_tools`).

Стенд — настоящее ядро с модулем файлов (утверждения `path.*`) и модулем 3D, без подмен:
- права — ровно на тулы, выпущенные в штатных навыках, и ровно на их аргументы;
- каждое ограничение загружается строго (как его загрузит распознаватель), `const.true` нет;
- по каждому виду аргумента не меньше пяти легитимных значений проходят и пяти нелегитимных отвергаются (закрытые
  перечни — весь перечень);
- умолчание необязательного аргумента проходит ограничение (проверяется то, что получит тул).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import sys
import tempfile

from kernel.entities.activity import AgentActivityParams
from kernel.lib.strict_yaml import loads
from kernel.rules import CheckContext
from tests._support.frames import as_activity, as_module
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase

COPIES = ('graphics3d', 'files', 'safe_shell')
DOORS = ('run_python', 'run_python_file', 'run_shell_command', 'describe_package', 'list_dir')
SKILLS = ('threed-modeling', 'threed-cad', 'threed-detailing', 'threed-rendering', 'threed-looking',
          'threed-camera', 'threed-lighting', 'threed-diagnostics', 'threed-materials')
_SET = []


def module_set():
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-graphics3d-rights-')
        atexit.register(shutil.rmtree, folder, True)
        for name in COPIES:
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        workspace = os.path.join(folder, 'workspace')
        os.makedirs(workspace)
        settings = os.path.join(folder, 'files', 'settings.toml')
        with open(settings, encoding='utf-8') as handle:
            text = handle.read()
        with open(settings, 'w', encoding='utf-8') as handle:
            handle.write(text.replace('override = ""', f'override = {workspace!r}', 1))
        _SET.append(folder)
    return _SET[0]


def generator():
    folder = os.path.join(ROOT, 'tools', 'rights_trees')
    if folder not in sys.path:
        sys.path.insert(0, folder)
    return importlib.import_module('skills')


LONG = 'x' * 4400
NAME_OK = ['box', 'Cube.001', 'лампа', 'leg 1', 'top_plate']
NAME_BAD = ['', 'a/b', 'a\\b', 'x\x00', LONG, 'a*b']
VECTOR_OK = ['[0, 0, 1]', '1 2 3', '[-1.5, 2e-3, 0]', '[0,0,0]', '[10, 20, 30]']
VECTOR_BAD = ['', 'up', '[1, 2, x]', '1;2;3', 'x' * 70, '[1, 2]\n']
FLAG_OK = ['true', 'false', 'TRUE', 'False', 'true']
FLAG_BAD = ['yes', '1', '', 'tru', 'false ']
LINES_OK = ['size: 2', 'radius: 0.5\nsegments: 16', 'base_color: [1, 0, 0, 1]', 'light_type: SUN', 'body: Привет']
LINES_BAD = ['', 'a\x00', 'a\x1b[0m', LONG * 50, 'x\x7f']
NAMES_OK = ['1', '1, 2, 3', 'box, lid', '1-4, 2-5', 'H-I-J']
NAMES_BAD = ['', 'a/b', 'x\x00', 'x' * 4001, 'a|b']

#: Вид аргумента → (пропускает, отвергает); строки «@…» — пути в рабочей папке.
CASES = {
    'path': (['@desk.m3d', '/mnt/attachments_in_feed_as_files/agent_fixture/desk.m3d', '@sub/a.glb', '@x.stl', '@picture.png', 'desk.m3d', 'desk (2).m3d',
              'chunk_clerk_0522261432_v8p_keen_harness__U0tJTEw.m3d',
              'attachment id=chunk_clerk_0522261432_v8p_keen_harness__U0tJTEw.m3d'],
             ['', '/etc/passwd', '@../out.m3d', ' /etc/x', 'a\x00b']),
    'name': (NAME_OK, NAME_BAD),
    'vector': (VECTOR_OK, VECTOR_BAD),
    'flag': (FLAG_OK, FLAG_BAD),
    'lines': (LINES_OK, LINES_BAD),
    'names': (NAMES_OK, NAMES_BAD),
    'unit': (['1', '0.001', '0.01', '1000', '0.5'], ['0', '-1', 'inf', '1e3', '5000']),
    'signed': (['0.1', '-0.5', '2', '-1000', '1e-3'], ['', 'nan', 'inf', '1e9', 'one']),
    'share': (['0.1', '0.5', '1', '0', '0.25'], ['-0.1', '1.5', '', 'nan', 'half']),
    'degrees': (['30', '0', '180', '45.5', '90'], ['-1', '181', '', 'nan', '1e9']),
    'positive': (['0', '1', '0.001', '1000', '2.5'], ['-1', '', 'inf', 'abc', '1e99']),
    'tolerance': (['0', '0.001', '1', '0.5', '0.01'], ['2', '-0.1', '', 'nan', 'tiny']),
    'margin': (['1.15', '1', '2', '10', '1.5'], ['0.5', '11', '', 'nan', 'wide']),
    'count': (['1', '2', '10', '256', '100'], ['0', '257', '-1', '1.5', '']),
    'steps': (['1', '8', '16', '64', '32'], ['0', '65', '-1', '2.5', '']),
    'max_size': (['64', '800', '2048', '128', '1024'], ['63', '2049', '', '1e3', '-800']),
    'view_side': (['64', '256', '1024', '96', '512'], ['63', '1025', '', '1e3', '-256']),
    'resolution': (['16', '640', '4096', '480', '1920'], ['15', '4097', '', '1.5', '-640']),
    'samples': (['1', '4', '64', '16', '2'], ['0', '65', '', '1.5', '-4']),
    'seed': (['0', '1', '17', '65536', '2147483647'], ['-1', '2147483648', '', '1.5', '1e3']),
    'cols': (['20', '60', '200', '90', '120'], ['19', '201', '', '1.5', '-60']),
    'rows': (['10', '30', '100', '40', '50'], ['9', '101', '', '2.5', '-30']),
    'ramp': (['.:-=+*#%@', ' #', 'ab', ' .oO@', '01'], ['', 'x', 'x' * 65, 'a\x00', 'b\x1b']),
    'render_selectors': (['', 'front, iso', 'sides, camera:Key view', 'Cam, Back', 'iso_back_left_top'],
                         ['x' * 2049, 'top\nfront', 'a\x00b', 'a\x1b', 'a\x7f']),
    'target': (NAME_OK[:3] + VECTOR_OK[:2], NAME_BAD[1:] + ['']),
    # пусто — законно: в корень / снять наведение
    'name_or_empty': (NAME_OK + [''], NAME_BAD[1:]),
    'target_or_empty': (NAME_OK[:3] + VECTOR_OK[:2] + [''], NAME_BAD[1:]),
    'cad_document': (['base.end', 'surface: plane\nat_max: z', 'normal: [0, 0, 1]', '- type: line', 'name: top'],
                     ['', '\x00', 'x\tz', 'x\x7f', 'x' * 32769]),
    'cad_length': (['0.0001', '1', '+2.5', '1e-5', '1000000'],
                   ['', '0', '-0', '-1', '1e9', 'inf', '2 mm']),
    'cad_points': (['0 0', '-1 1', '0 0\n2 3', '1, -2', '+1e-3 2E2'],
                   ['', '1', 'u v', '1;2', '1\x002', ' ' * 32769]),
    'cad_recess': (['8 90', '6 2', '12.5 10', '4e0 1', '4, 1'],
                   ['', '8', 'D 90', '8\n90', '8\t90', '0' * 65]),
    'cad_contours': (['all', 'only: 0', 'except: 1', 'only: 0,2', 'EXCEPT: 0, 2',
                      'only: ' + ', '.join(map(str, range(256)))],
                     ['', 'only:', 'except: -1', 'only: x', 'everything', 'only: 0:1', 'only: 0,,2']),
}
#: Перечни: значения проверяются целиком по коду тула, мимо — отвергается.
ENUMS = {
    ('create_object', 'type'): None, ('curve_to_mesh', 'operation'): ('EXTRUDE', 'REVOLVE', 'SWEEP', 'LOFT', 'APEX'),
    ('set_material', 'type'): ('STANDARD', 'GLASS', 'SHADOW_CATCHER'),
    ('set_texture', 'texture_type'): ('CHECKER', 'NOISE', 'GRADIENT', 'IMAGE'),
    ('set_texture', 'input'): ('base_color', 'roughness', 'metallic', 'emission_color', 'normal'),
    ('set_texture', 'mapping'): ('UV', 'XYZ', 'PLANAR', 'BOX', 'CYLINDRICAL', 'SPHERICAL', 'SCREEN', 'DIRECTION'),
    ('frame_objects', 'fit'): ('tight', 'box', 'sphere'),
    ('mesh_cleanup', 'operation'): ('MERGE_BY_DISTANCE', 'DISSOLVE_DEGENERATE', 'RECALC_NORMALS', 'AUTO_SMOOTH',
                                    'TO_POLY', 'TO_MESH'),
    ('add_modifier', 'type'): ('BEVEL', 'SIMPLE_DEFORM', 'SMOOTH_BY_ANGLE', 'EDGE_SPLIT'),
    ('boolean_operation', 'operation'): ('UNION', 'DIFFERENCE', 'INTERSECT'),
    ('scene_check_settings', 'rule'): None,
    ('get_viewport_screenshot', 'level'): ('SURFACE', 'POLYGON', 'OBJECT', 'MATERIAL'),
    ('render_preview', 'level'): ('SURFACE', 'POLYGON', 'OBJECT', 'MATERIAL'),
    ('render_preview', 'projection'): ('ORTHO', 'PERSP'),
    ('render_scene', 'engine'): ('WORKBENCH', 'EEVEE', 'CYCLES', 'RAYCAST', 'RAYTRACE', 'PROGRESSIVE'),
    ('render_ascii', 'mode'): ('BRIGHTNESS', 'BLOCK', 'BLOCK5', 'BLOCK3'),
    ('import_model', 'smoothing'): ('number', 'mask'),
    ('export_model', 'format'): ('m3d', 'glb', 'gltf', 'obj', 'stl', 'ply', '3mf', 'dxf', 'sat'),
    ('get_viewport_screenshot', 'layout'): ('frames', 'collage'),
    ('render_preview', 'layout'): ('frames', 'collage'),
    ('render_scene', 'layout'): ('frames', 'collage'),
    ('cad_extrude', 'mode'): ('NEW', 'ADD', 'CUT'),
    ('cad_extrude', 'direction'): ('1', '-1'),
}
KIND = {'scene': 'path', 'filepath': 'path', 'other': 'path', 'image': 'path', 'location': 'vector',
        'rotation': 'vector', 'scale': 'vector', 'offset': 'vector', 'color': 'vector', 'parameters': 'lines',
        'points': 'lines', 'holes': 'lines', 'nodes': 'lines', 'faces': 'names', 'edges': 'names', 'vertices': 'names',
        'objects': 'names', 'ignore': 'names', 'unignore': 'names', 'unit': 'unit', 'count': 'count', 'steps': 'steps',
        'max_size': 'max_size', 'resolution_x': 'resolution', 'resolution_y': 'resolution', 'samples': 'samples',
        'seed': 'seed',
        'cols': 'cols', 'rows': 'rows', 'ramp': 'ramp', 'views': 'render_selectors', 'margin': 'margin',
        'tolerance': 'tolerance', 'threshold': 'positive', 'strength': 'positive', 'angle': 'degrees',
        'surface_angle': 'degrees', 'closed': 'flag', 'markup': 'flag', 'hardware': 'flag', 'invert': 'flag',
        'frame': 'flag', 'visible': 'flag', 'enabled': 'flag', 'surfaces_enabled': 'flag', 'cast_shadows': 'flag',
        'receive_shadows': 'flag', 'as_mesh': 'flag'}
SPECIAL = {('extrude_faces', 'amount'): 'signed', ('bevel_edges', 'amount'): 'signed',
           ('inset_faces', 'amount'): 'share', ('create_object', 'target'): 'target',
           ('get_scene_info', 'faces'): 'flag', ('get_object_info', 'face'): 'cad_document', ('delete_object', 'object_name'): 'names',
           ('frame_objects', 'objects'): 'name', ('modify_object', 'parent'): 'name_or_empty',
           ('modify_object', 'target'): 'target_or_empty', ('render_preview', 'objects'): 'name',
           ('get_viewport_screenshot', 'camera'): 'render_selectors', ('render_preview', 'camera'): 'render_selectors',
           ('render_scene', 'camera'): 'render_selectors', ('render_ascii', 'camera'): 'render_selectors',
           ('render_preview', 'size'): 'view_side',
           ('cad_sketch', 'entities'): 'cad_document', ('cad_sketch', 'face'): 'cad_document',
           ('cad_sketch', 'tolerance'): 'cad_length', ('cad_extrude', 'depth'): 'cad_length',
           ('cad_extrude', 'through'): 'flag', ('cad_extrude', 'contours'): 'cad_contours',
           ('cad_hole', 'face'): 'cad_document', ('cad_hole', 'points'): 'cad_points',
           ('cad_hole', 'diameter'): 'cad_length', ('cad_hole', 'depth'): 'cad_length',
           ('cad_hole', 'counterbore'): 'cad_recess', ('cad_hole', 'countersink'): 'cad_recess'}


def kind_of(tool, argument):
    if (tool, argument) in SPECIAL:
        return SPECIAL[(tool, argument)]
    return KIND.get(argument, 'name')


class Graphics3dRightsStand(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        load_modules(self.kernel, module_set(), {name: {'critical': True} for name in COPIES})
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async)
        self.workdir = importlib.import_module('modules.files.public.api').working_dir()
        with as_module('tester'):
            self.room_id = self.kernel.activities.kernel_create_agent_room_atomic(None, AgentActivityParams())
            self.root = self.kernel.activities.kernel_get_activity_info_atomic(self.room_id).root_activity_id
        with as_activity('tester', self.root, self.room_id):
            created = self.kernel.activities.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams())
        self.caller = getattr(created, 'id', created)

    async def asyncTearDown(self):
        await self.kernel.multimodal.shutdown_pool_async(emergency=True)
        await super().asyncTearDown()

    def rights(self, skill):
        with open(generator().skill_path(skill), encoding='utf-8') as handle:
            block = generator().FENCE.search(handle.read())
        self.assertIsNotNone(block, skill)
        actual = block.group().removeprefix('```tool-grants\n').removesuffix('```\n')
        self.assertEqual(actual, generator().skill_block(skill), skill)
        return loads(actual)[0]['tools']

    def tree(self, right, argument):
        text = right['arguments'][argument]['constraint'].replace('{{global.working_dir}}', self.workdir)
        return self.kernel.rules.kernel_parse_assertion_tree_non_atomic(text, format='yaml', strict=True)

    async def passes(self, tree, value):
        value = value.replace('@', self.workdir + '/', 1) if value.startswith('@') else value
        with as_activity('tester', self.caller, self.room_id):
            return await tree.check_async(value, CheckContext(reason_depth=0, language='en')) is True

    def tools(self):
        """Тулы модуля 3D, как их зарегистрировал модуль (имена — из его групп тулов), со сведениями ядра."""
        snapshot = importlib.import_module('modules.graphics3d.snapshot')
        return {name: self.kernel.tools.kernel_get_tool_info_atomic(name) for name in snapshot.bodies()}

    async def test_rights_cover_exactly_the_tools_and_their_arguments(self):
        tools = self.tools()
        rights = {right['tool']: right for skill in SKILLS for right in self.rights(skill)
                  if right['tool'] not in DOORS}
        module = set(tools)
        self.assertEqual(set(rights), module, 'каждый тул 3D — в одном из навыков 3D')
        modeling = {right['tool'] for right in self.rights('threed-modeling')}
        self.assertLessEqual(len(modeling - set(DOORS)), 20, 'ядро тулов моделирования — не больше двадцати (13.11)')
        for name, right in rights.items():
            with self.subTest(tool=name):
                declared = {argument.name for argument in tools[name].arguments}
                self.assertEqual(set(right['arguments']), declared)
        materials = {right['tool'] for right in self.rights('threed-materials')}
        self.assertEqual(materials - set(DOORS), {'set_material', 'set_material_nodes', 'set_texture',
                                                  'get_object_info', 'get_viewport_screenshot'})
        looking = {right['tool'] for right in self.rights('threed-looking')}
        self.assertTrue(looking <= module | set(DOORS))
        for skill in SKILLS:
            with self.subTest(skill=skill):
                doors = {right['tool']: right for right in self.rights(skill)}
                for tool, argument, value in (('run_python', 'packages', 'ThreeD'),
                                              ('run_python_file', 'packages', 'ThreeD'),
                                              ('describe_package', 'package', 'ThreeD'),
                                              ('run_shell_command', 'commands', 'blender')):
                    self.assertTrue(await self.passes(self.tree(doors[tool], argument), value))
        self.assertNotIn('create_object', looking)
        cad = {name for name, tool in tools.items() if tool.group == 'scene_cad'}
        self.assertTrue(cad <= {right['tool'] for right in self.rights('threed-cad')})
        self.assertFalse(cad & (modeling | looking))

    async def test_saved_threed_script_rights_follow_the_worker_and_package(self):
        for skill in SKILLS:
            right, = (r for r in self.rights(skill) if r['tool'] == 'run_python_file')
            with self.subTest(skill=skill):
                path = self.tree(right, 'path')
                self.assertTrue(await self.passes(path, '@temp/build.py'))
                self.assertFalse(await self.passes(path, '@../outside.py'))
                packages = self.tree(right, 'packages')
                self.assertTrue(await self.passes(packages, 'ThreeD'))
                self.assertFalse(await self.passes(packages, 'Pillow'))

    async def test_each_example_listing_is_scoped_to_its_skill(self):
        for skill in SKILLS:
            right, = (r for r in self.rights(skill) if r['tool'] == 'list_dir')
            arguments = self.kernel.tools.kernel_get_tool_info_atomic('list_dir').arguments
            self.assertEqual(set(right['arguments']), {a.name for a in arguments})
            for arg in arguments:
                if arg.name == 'path':
                    pattern = right['arguments']['path']['constraint'].replace('{{global.kernel_local_launch_dir}}', ROOT)
                    tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(pattern, format='yaml', strict=True)
                    folder = os.path.join(ROOT, 'modules', 'graphics3d', '.skills', skill)
                    self.assertTrue(await self.passes(tree, os.path.join(folder, 'scripts')))
                    self.assertFalse(await self.passes(tree, folder))
                elif arg.default is not None:
                    self.assertTrue(await self.passes(self.tree(right, arg.name), arg.default))

    async def test_every_tree_loads_strictly_and_defaults_pass(self):
        tools = self.tools()
        for right in (right for skill in SKILLS for right in self.rights(skill)):
            if right['tool'] in DOORS:
                continue
            self.assertEqual(set(right['arguments']), {arg.name for arg in tools[right['tool']].arguments})
            for argument in tools[right['tool']].arguments:
                with self.subTest(tool=right['tool'], argument=argument.name):
                    tree = self.tree(right, argument.name)
                    self.assertNotIn('const.true', right['arguments'][argument.name]['constraint'])
                    if argument.optional and argument.default is not None:
                        self.assertTrue(await self.passes(tree, argument.default), argument.default)

    async def test_legitimate_values_pass_and_others_are_refused(self):
        for right in (right for skill in SKILLS for right in self.rights(skill)):
            tool = right['tool']
            if tool in DOORS:
                continue
            for argument in right['arguments']:
                tree = self.tree(right, argument)
                if (tool, argument) in ENUMS:
                    allowed = ENUMS[(tool, argument)]
                    if allowed is None:
                        allowed = tuple(generator().THREED_OBJECT_TYPES if argument == 'type'
                                        else generator().THREED_RULES)
                    good, bad = list(allowed), ['NOPE', '', 'x' * 30, allowed[0] + ' ', allowed[0] + ';']
                else:
                    good, bad = CASES[kind_of(tool, argument)]
                for value in good:
                    with self.subTest(tool=tool, argument=argument, value=value, want=True):
                        self.assertTrue(await self.passes(tree, value))
                for value in bad:
                    with self.subTest(tool=tool, argument=argument, value=value, want=False):
                        self.assertFalse(await self.passes(tree, value))

    async def test_describe_package_is_a_separate_three_d_grant(self):
        rights = [right for right in self.rights('threed-modeling') if right['tool'] == 'describe_package']
        right, = rights
        self.assertEqual(set(right['arguments']), {'package', 'section', 'context'})
        package = self.tree(right, 'package')
        self.assertTrue(await self.passes(package, 'ThreeD'))
        for other in ('Pillow', 'ThreeD; Pillow', ''):
            self.assertFalse(await self.passes(package, other))
        section = self.tree(right, 'section')
        self.assertTrue(await self.passes(section, 'cq_edit'))
        self.assertFalse(await self.passes(section, ''))
        context = self.tree(right, 'context')
        self.assertTrue(await self.passes(context, 'Find the CAD section'))
        self.assertFalse(await self.passes(context, 'x' * 1993))
