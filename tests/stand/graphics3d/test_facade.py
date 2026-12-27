# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дверь скриптов модуля трёхмерной графики (арх §7 `.facades`): фасад ThreeD в настоящей песочнице TyphonHeavy —
каталог его находит, скрипт строит деталь маской CadQuery и читает сцену текстом родным циклом `m3d`; либа в воркере
— пакет модуля под своим именем, с дверью шрифтов.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
from pathlib import Path
import re
import shutil
import tempfile

from kernel.launch_config import LaunchConfiguration
from tests.base import ROOT
from tests._support.module_packages import load_modules
from tests.stand.typhon_heavy._support import MODULE as HEAVY, HeavyStandCase

GRAPHICS = 'graphics3d'
_SET = []
CAMERA_SCENE = '''import bpy
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add()
bpy.ops.object.camera_add(location=(20, 0, 6))
away = bpy.context.object
away.name = "away"
bpy.ops.object.camera_add(location=(0, 0, 6))
chosen = bpy.context.object
chosen.name = "chosen"
'''
# Нативный снимок сохраняет оптику при стандартном аспекте Blender 16:9.
CAMERA_CAPTURES = '''def capture(folder, label, view=None):
    path = folder + "/" + label
    m3d.render(renderer="projection", view=view, size=(64, 36), mode="faces", path=path + ".png")
    m3d.svg(view=view, size=(64, 36), edges="all", path=path + ".svg")
    with open(path + ".txt", "w") as result:
        result.write(m3d.ascii(view=view, cols=32, rows=9))
'''


def module_set():
    """Набор этого стенда: TyphonHeavy и модуль трёхмерной графики (своя папка на процесс тестов)."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-graphics3d-facade-')
        atexit.register(shutil.rmtree, folder, True)
        for name in (HEAVY, GRAPHICS):
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SET.append(folder)
    return _SET[0]


class ThreeDStand(HeavyStandCase):
    async def asyncSetUp(self):
        await super(HeavyStandCase, self).asyncSetUp()
        self.kernel = self.make_tools_kernel(launch=LaunchConfiguration(settings_dir=self.tmp_dir('settings-')))
        load_modules(self.kernel, module_set(), {HEAVY: {'critical': True}, GRAPHICS: {'critical': False}})
        self.room_id, self.root = self.room(self.kernel)
        import importlib
        self.module_state = importlib.import_module(f'modules.{HEAVY}.state')
        self.work = os.path.realpath(self.tmp_dir())


class FacadeStand(ThreeDStand):
    async def test_catalog_has_three_d_with_mask_sections(self):
        catalog = await self.catalog_ready()
        package = catalog.find('ThreeD')
        self.assertIsNotNone(package, catalog.names())
        sections = {name for name, _ in package.groups}
        self.assertTrue({'cq_view', 'cq_edit', 'bpy_view', 'bpy_edit', 'trimesh_view', 'trimesh_edit'} <= sections,
                        sections)

    async def test_describe_package_explains_camera_selection(self):
        await self.catalog_ready()
        _, answer = await self.call('describe_package', package='ThreeD', section='bpy_view')
        text = self.text_of(answer)
        self.assertEqual(text.casefold().count('omit both for the active camera'), 3, text)
        self.assertIn('The native active camera remains available to m3d', text)

    async def test_node_collections_and_saved_appearance(self):
        from modules.graphics3d.lib import micro3d

        await self.catalog_ready()
        path = str(Path(self.work, 'appearance.m3d'))
        script = '''import bpy
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add()
subject = bpy.context.object
finish = bpy.data.materials.new("Finish")
finish.use_nodes = True
tree = finish.node_tree
shader = tree.nodes["Principled BSDF"]
assert shader.type == "BSDF_PRINCIPLED"
assert shader.bl_idname == "ShaderNodeBsdfPrincipled"
assert shader.inputs[7].name == "Subsurface Weight"
assert shader.inputs[-1].name == "Thin Film IOR"
assert shader.inputs.find("Transmission") == 17
assert shader.inputs[28].identifier == shader.inputs["Thin Film Thickness"].identifier
assert shader.inputs.get("absent", 17) == 17
try:
    shader.inputs["absent"]
except Exception as exc:
    assert "available keys" in str(exc)
else:
    assert False, "unknown sockets need a lookup error"
try:
    shader.inputs[6].default_value = 0.25
except Exception as exc:
    assert "Weight" in str(exc)
else:
    assert False, "an unsupported input accepted a change"
shader.inputs[0].default_value = (0.25, 0.35, 0.55, 1)
shader.inputs[2].default_value = 0.6
subject.active_material = finish
world = bpy.data.worlds.new("Studio")
bpy.context.scene.world = world
world.use_nodes = True
bg = world.node_tree.nodes["Background"]
assert bg.type == "BACKGROUND"
bg.inputs[0].default_value = (0.1, 0.2, 0.3, 1)
bg.inputs[1].default_value = 0.8
mix = tree.nodes.new("ShaderNodeMixShader")
assert mix.inputs[1].name == mix.inputs[2].name
assert mix.inputs[1].identifier != mix.inputs[2].identifier
assert mix.inputs["Shader"].identifier == mix.inputs[1].identifier
assert tree.links.new(shader.outputs[0], mix.inputs[1])
try:
    tree.links.new(shader.outputs[0], shader.inputs[18])
except Exception as exc:
    assert "Coat Weight" in str(exc)
else:
    assert False, "an unsupported input accepted a link"
scene = bpy.context.scene
scene.use_nodes = True
comp = scene.node_tree
ex = comp.nodes.new("CompositorNodeExposure")
ex.inputs["Exposure"].default_value = 1.0
comp.links.new(comp.nodes["Render Layers"].outputs[0], ex.inputs["Image"])
comp.links.new(ex.outputs[0], comp.nodes["Composite"].inputs["Image"])
m3d.save(path)
print("saved")
'''
        messages, answer = await self.call(script=script,
                                    inputs=f'path: {path}', packages='ThreeD', paths=f'{self.work} rw')
        self.assertEqual([chunk.text for chunk in self.local_prints(messages)], ['saved\n'], self.text_of(answer))
        scene = micro3d.decode_m3d(Path(path).read_bytes()).scene
        self.assertAlmostEqual(scene.environment.strength, 0.8)
        self.assertEqual(scene.postprocess[0].persist_args()['in_white'], 0.5)

        messages, answer = await self.call(packages='ThreeD', paths=f'{self.work} r', inputs=f'path: {path}',
                                    script='''import bpy
m3d.load(path, replace=True)
obj = bpy.data.objects["Cube"]
finish = obj.active_material
assert finish.name == "Finish"
assert obj.material_slots[0].material.name == finish.name
assert abs(finish.roughness - 0.6) < 0.001
finish.use_nodes = True
assert finish.node_tree.nodes["Principled BSDF"].inputs[0].default_value[2] == 0.55
assert m3d.postprocess()[0]["effect"] == "levels"
print("reopened")
''')
        self.assertEqual([chunk.text for chunk in self.local_prints(messages)], ['reopened\n'], self.text_of(answer))

    async def test_transform_apply_bakes_a_mesh_and_preserves_its_world_positions(self):
        from modules.graphics3d.lib import micro3d

        await self.catalog_ready()
        messages, answer = await self.call(packages='ThreeD', paths=f'{self.work} rw', inputs=f'folder: {self.work}',
                                    script='''import bpy
bpy.ops.wm.read_factory_settings(use_empty=True)
mesh = bpy.data.meshes.new("Mesh")
mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
obj = bpy.data.objects.new("Raw", mesh)
bpy.context.collection.objects.link(obj)
bpy.context.view_layer.objects.active = obj
obj.select_set(True)
obj.location = (1, 2, 3)
obj.rotation_euler = (0.6, 0.1, 0.3)
obj.rotation_mode = "QUATERNION"
assert obj.rotation_mode == "QUATERNION"
obj.scale = (2, 3, 4)
m3d.save(folder + "/before.m3d")
bpy.ops.object.transform_apply(location=False, rotation=True, scale=False)
m3d.save(folder + "/after.m3d")
print("baked")
''')
        self.assertEqual([chunk.text for chunk in self.local_prints(messages)], ['baked\n'], self.text_of(answer))

        def loaded(name):
            scene = micro3d.decode_m3d(Path(self.work, name + '.m3d').read_bytes()).scene
            return next(node for node in scene.iter_nodes() if node.name == 'Raw')

        before, after = loaded('before'), loaded('after')
        self.assertEqual(tuple(before.translation), tuple(after.translation))
        self.assertEqual(tuple(before.scale), tuple(after.scale))
        q = after.rotation
        self.assertEqual((q.x, q.y, q.z, q.w), (0, 0, 0, 1))
        for i in range(0, 9, 3):
            p = before.world_matrix().transform_point(*before.payload.positions[i:i + 3])
            q = after.world_matrix().transform_point(*after.payload.positions[i:i + 3])
            for a, b in zip(p, q):
                self.assertAlmostEqual(a, b, places=5)

    async def test_describe_package_documents_matrix_products(self):
        await self.catalog_ready()
        _, answer = await self.call('describe_package', package='ThreeD', section='bpy_edit')
        text = self.text_of(answer)
        self.assertIn('`obj @ x`', text)
        self.assertIn('obj.matrix_world @ mathutils.Vector(coords)', text)
        self.assertIn('m.matmul(other) computes the same result as m @ other', text)
        self.assertIn('return the 4×4 product', text)

    async def test_matrix_operator_uses_the_facade_point_and_matrix_products(self):
        await self.catalog_ready()
        script = '''import bpy, mathutils
bpy.ops.mesh.primitive_cube_add(location=(5, 0, 0))
obj = bpy.context.object
world = obj.matrix_world
point = mathutils.Vector((1, 2, 3))
assert (world @ point).to_tuple() == world.matmul(point).to_tuple() == (6.0, 2.0, 3.0)
point4 = mathutils.Vector((1, 2, 3, 0))
assert (world @ point4).to_tuple() == (6.0, 2.0, 3.0)

rotation = mathutils.Matrix(((0, -1, 0), (1, 0, 0), (0, 0, 1)))
scale = mathutils.Matrix(((2, 0, 0), (0, 3, 0), (0, 0, 4)))
linear = rotation @ scale
assert len(rotation) == len(scale) == 3
assert len(linear) == 4
assert linear.to_list() == rotation.matmul(scale).to_list()
assert (linear @ point).to_tuple() == (-6.0, 2.0, 12.0)
assert ((world @ linear) @ point).to_tuple() == (-1.0, 2.0, 12.0)
assert obj.matrix_world.to_list() == world.to_list()

try:
    world @ (1, 2, 3)
except TypeError:
    pass
else:
    raise AssertionError("expected an operand type error")
point2 = mathutils.Vector((1, 2))
try:
    world @ point2
except ValueError:
    pass
else:
    raise AssertionError("expected a vector dimension error")
try:
    world.matmul(point2)
except ValueError:
    pass
else:
    raise AssertionError("expected the same error from matmul")
"matrix products verified"
'''
        _, answer = await self.call(script=script, packages='ThreeD')
        self.assertEqual(self.script_output(answer, 'value'), ['matrix products verified'], self.text_of(answer))
        self.assert_no_warnings(self.kernel)

    async def test_script_builds_a_part_and_reads_the_scene(self):
        await self.catalog_ready()
        script = 'import cadquery as cq\npart = cq.Workplane("XY").box(2, 1, 0.5)\nm3d.text()'   # как пишет модель
        _, answer = await self.call(script=script, packages='ThreeD', seconds=300)
        text = self.text_of(answer)
        self.assertNotIn('Error', text.split('\n')[0], text)
        self.assertIn("box", text.lower(), text)

    async def test_single_render_selectors_and_progressive_diagnostics(self):
        await self.catalog_ready()
        script = '''import bpy
from math import pi
bpy.ops.mesh.primitive_cube_add()
bpy.ops.object.camera_add(location=(0, -5, 1), rotation=(pi / 2, 0, 0))
cam = bpy.context.object
cam.name = "Cam"
bpy.context.scene.camera = cam
bpy.ops.object.camera_add(location=(0, 0, 5))
bpy.context.object.name = "front"
before = m3d.snapshot()

def png(view=None, camera=None, renderer="projection"):
    return m3d.render(size=(32, 24), view=view, camera=camera, renderer=renderer)

print("same camera", png() == png(camera="Cam") == png(view="Cam") == png(view="active"))
print("collision", png(camera="front") == png(view="camera:front"), png(view="front") != png(camera="front"))
print("svg", len(m3d.svg(camera="Cam", size=(32, 24))))
print("ascii", m3d.ascii(camera="Cam", cols=12, rows=6) == m3d.ascii(view="camera:Cam", cols=12, rows=6))
print("active", bpy.context.scene.camera.name)
print("same scene", m3d.snapshot() == before)
views = m3d.views(camera="Cam", views=["front", "camera:front"], size=32, layout="frames")
print("views", views["views"], len(views["png"]), len(views["frames"]["camera Cam"]))
print("views kept scene", m3d.snapshot() == before)
try:
    png(view="missing")
except ValueError as error:
    print(error)
try:
    png(renderer="progressive")
except ValueError as error:
    print(error)
m3d.render(renderer="progressive", size=(32, 24), samples=1, passes=2, camera="Cam")
try:
    m3d.render(renderer="progressive", size=(32, 24), samples=1, seconds=5, camera="Cam")
except ValueError as error:
    print(error)
bpy.context.scene.render.engine = "CYCLES"
bpy.context.scene.render.resolution_x = 32
bpy.context.scene.render.resolution_y = 24
bpy.context.scene.cycles.samples = 3
bpy.ops.render.render()
print(m3d.report())
'''
        messages, answer = await self.call(script=script, packages='ThreeD', seconds=60)
        output = self.local_text(messages)
        for line in ('same camera True', 'collision True True', 'svg ', 'ascii True', 'active Cam', 'same scene True',
                     "views ['camera Cam', 'front', 'camera front']", 'views kept scene True',
                     'unknown view', "view='camera:Cam'", 'progressive rendering needs passes= or seconds=',
                     'progressive via pathtrace, 32x24, Cam', '1 initial paths per pixel per pass',
                     '2 completed passes', 'seconds needs a host clock',
                     'pathtrace via pathtrace, 32x24, Cam, 2 samples per pixel side (4 initial paths per pixel)'):
            self.assertIn(line, output, self.text_of(answer))

    async def test_shaded_script_reports_a_missed_emitter(self):
        await self.catalog_ready()
        script = """import bpy
bpy.ops.object.select_all(action="SELECT")
bpy.ops.object.delete()
bpy.ops.mesh.primitive_cube_add(location=(0, 0, -4))
bpy.ops.object.camera_add(location=(0, 0, 0))
bpy.context.scene.camera = bpy.context.object
bpy.ops.object.light_add(type="AREA", location=(0, 0, -8))
bpy.context.object.name = "BackPanel"
m3d.report()
m3d.render(renderer="projection", size=(32, 24))
print(m3d.report())
"""
        messages, answer = await self.call(script=script, packages='ThreeD', seconds=60)
        output = self.local_text(messages)
        self.assertIn('BackPanel: all target bounds are behind the emitting plane', output, self.text_of(answer))

    async def test_saved_exposure_matches_backend_render(self):
        from modules.graphics3d.effectors.scene import draw
        from modules.graphics3d.lib import micro3d
        from modules.graphics3d.lib.micro3d.image.png import decode_png
        from modules.graphics3d.lib.micro3d.core.limits import Homeostasis

        await self.catalog_ready()
        script = f'''import bpy, m3d
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.samples = 1
scene.cycles.max_bounces = 8
scene.cycles.use_denoising = False
scene.render.resolution_x = 32
scene.render.resolution_y = 24
assert scene.view_settings.auto_exposure
for auto, stops, name in [(True, 1, "auto"), (False, -2, "manual")]:
    scene.view_settings.auto_exposure = auto
    scene.view_settings.exposure = stops
    folder = {self.work!r} + "/" + name
    m3d.save(folder + ".m3d")
    m3d.load(folder + ".m3d", replace=True)
    assert bpy.context.scene.view_settings.get("auto_exposure") == auto
    assert bpy.context.scene.view_settings.exposure == stops
    m3d.render(renderer="pathtrace", size=(32,24), samples=1, path=folder + ".png")
print("exposure roundtrip")
'''
        messages, answer = await self.call(script=script, packages='ThreeD', paths=f'{self.work} rw')
        self.assertEqual([chunk.text for chunk in self.local_prints(messages)], ['exposure roundtrip\n'], self.text_of(answer))
        images = []
        for name in ('auto', 'manual'):
            sc = micro3d.decode_m3d(Path(self.work, name + '.m3d').read_bytes()).scene
            picture, _, _ = draw(sc, dict(level='SURFACE', width=32, height=24, markup=False,
                                          engine='CYCLES', samples=1, hardware=False, views='', camera='',
                                          default_views=['iso']))
            image = decode_png(Path(self.work, name + '.png').read_bytes(), Homeostasis())
            self.assertEqual(bytes(image.data), bytes(picture.to_rgba8()))
            images.append(image.data)
        self.assertNotEqual(*images)

    async def test_bpy_and_m3d_use_the_same_cycles_seed(self):
        await self.catalog_ready()
        path = Path(self.work, 'seed.png')
        script = f'''import bpy, m3d
scene = bpy.context.scene
bpy.ops.object.light_add(type="AREA", location=(2, -2, 4))
bpy.context.object.data.energy = 120
scene.render.engine = "CYCLES"
scene.render.resolution_x = 32
scene.render.resolution_y = 24
scene.render.filepath = {str(path)!r}
scene.cycles.samples = 1
scene.cycles.max_bounces = 4
scene.cycles.use_denoising = False
assert scene.cycles.seed == 0

def render(seed):
    return m3d.render(renderer="pathtrace", size=(32, 24), samples=1, max_depth=4, seed=seed)

scene.cycles.seed = 17
assert scene.cycles.get("seed") == 17
expected = render(17)
assert render(17) == expected
assert render(18) != expected
assert render(0) == m3d.render(renderer="pathtrace", size=(32, 24), samples=1, max_depth=4)
bpy.ops.render.render(write_still=True)
with open({str(path)!r}, "rb") as file:
    assert file.read() == expected

try:
    scene.cycles.seed = -1
except ValueError as error:
    assert "seed must be an integer" in str(error)
assert scene.cycles.seed == 17
print("seed agreement")
'''
        messages, answer = await self.call(script=script, packages='ThreeD', paths=f'{self.work} rw')
        self.assertEqual([chunk.text for chunk in self.local_prints(messages)], ['seed agreement\n'], self.text_of(answer))

    async def test_checkpoint_load_replaces_scene_and_preserves_its_settings(self):
        from modules.graphics3d.lib import micro3d

        await self.catalog_ready()
        checkpoint = Path(self.work, 'checkpoint.m3d')
        saved = Path(self.work, 'saved.m3d')
        source = micro3d.Scene(unit=0.001)
        container = source.add_empty(name='world')
        source.add_camera(name='first', parent=container)
        camera = source.add_camera(name='chosen', parent=container)
        source.set_active_camera(camera)
        source.environment = micro3d.Environment(value=(0.1, 0.2, 0.3), strength=0.4)
        source.check.tol_rel = 0.01
        source.surfaces.angle = 47
        removed = source.add_box(name='removed', parent=container)
        source.names.node_names(removed)
        box = source.add_box(name='keep', parent=container)
        face_names = dict(source.names.node_names(box))
        source.remove_node(removed)
        checkpoint.write_bytes(micro3d.encode_m3d(source))

        script = f'''import bpy
old = bpy.data.worlds.new(name="Old world")
old.color = (0.7, 0.3, 0.1)
bpy.context.scene.world = old
try:
    m3d.restore(b"invalid")
except ValueError:
    print(bpy.context.scene.world.name)
print(m3d.load({str(checkpoint)!r}, replace=True))
print(bpy.context.scene.camera.name)
bpy.ops.mesh.primitive_cube_add()
m3d.save({str(saved)!r})
'''
        messages, answer = await self.call(script=script, packages='ThreeD', paths=f'{self.work} rw')
        output = self.local_text(messages)
        self.assertIn('Old world', output, self.text_of(answer))
        self.assertIn('chosen', output, self.text_of(answer))
        self.assertTrue(saved.is_file(), self.text_of(answer))
        result = micro3d.decode_m3d(saved.read_bytes()).scene
        self.assertEqual(result.unit, source.unit)
        self.assertEqual(result.environment.mean, source.environment.mean)
        self.assertEqual(result.active_camera().name, 'chosen')
        self.assertEqual((result.check.tol_rel, result.surfaces.angle), (0.01, 47))
        nodes = {node.name: node for node in result.iter_nodes()}
        self.assertEqual(dict(result.names.node_names(nodes['keep'])), face_names)
        self.assertEqual(len(result.root.children[0].children), 4, nodes)

    async def test_save_updates_only_stale_material_slots(self):
        from modules.graphics3d.lib import micro3d

        await self.catalog_ready()
        before = Path(self.work, 'materials-before.m3d')
        after = Path(self.work, 'materials-after.m3d')
        script = f'''import bpy
bpy.ops.wm.read_factory_settings(use_empty=True)
shared = bpy.data.materials.new("Shared")
shared.use_nodes = True
color = shared.node_tree.nodes.get("Principled BSDF").inputs["Base Color"]
color.default_value = (1, 0, 0, 1)
secondary = bpy.data.materials.new("Secondary")
secondary.diffuse_color = (0, 0, 1, 1)

bpy.ops.mesh.primitive_cube_add()
single = bpy.context.object
single.name = "single"
single.active_material = shared
bpy.ops.mesh.primitive_cube_add(location=(2, 0, 0))
multi = bpy.context.object
multi.name = "multi"
multi.data.materials.append(secondary)
multi.data.materials.append(None)
multi.data.materials.append(shared)
m3d.report()
m3d.save({str(before)!r})
print("initial save:", m3d.report())

shared.name = "Shared updated"
color.default_value = (0, 1, 0, 1)
single.active_material = shared
print("changed before save:", m3d.report())
m3d.save({str(after)!r})
print("changed at save:", m3d.report())
first = m3d.snapshot()
print("same scene:", m3d.snapshot() == first)
print("repeat snapshot:", m3d.report())
'''
        messages, answer = await self.call(script=script, packages='ThreeD', paths=f'{self.work} rw')
        output = self.local_text(messages)
        self.assertIn('initial save: no changes', output)
        self.assertIn('same scene: True', output)
        self.assertIn('repeat snapshot: no changes', output)
        assigned = output.split('changed before save:', 1)[1].split('changed at save:', 1)
        self.assertIn('object "single"', assigned[0])
        self.assertNotIn('object "multi"', assigned[0])
        self.assertIn('object "multi"', assigned[1])
        self.assertNotIn('object "single"', assigned[1])

        for path, name, color in ((before, 'Shared', (1.0, 0.0, 0.0)), (after, 'Shared updated', (0.0, 1.0, 0.0))):
            with self.subTest(path=path.name):
                scene = micro3d.decode_m3d(path.read_bytes()).scene
                mats = {node.name: node.material for node in scene.iter_nodes()}
                common = mats['single']
                self.assertEqual(common.name, name)
                self.assertEqual(common.params['base_color'], color)
                self.assertIs(mats['multi'].submaterials[2], common)
                self.assertEqual([m.name for m in mats['multi'].submaterials], ['Secondary', 'default', name])

    async def test_mapping_uses_the_dimension_of_each_texture_projection(self):
        from types import SimpleNamespace
        from modules.graphics3d.lib import micro3d
        from modules.graphics3d.lib.micro3d.image.png import encode_png

        await self.catalog_ready()
        image = Path(self.work, 'texture.png')
        saved = Path(self.work, 'mapped.m3d')
        with micro3d.Scene()._process() as health:
            image.write_bytes(encode_png(1, 1, 4, bytes((64, 128, 255, 255)), health))
        script = f'''import bpy
from math import pi
bpy.ops.wm.read_factory_settings(use_empty=True)
image = bpy.data.images.load({str(image)!r})

def mapped_texture(tree, source, kind, projection="FLAT"):
    transform = tree.nodes.new("ShaderNodeMapping")
    transform.inputs["Scale"].default_value = (2, 3, 4)
    transform.inputs["Location"].default_value = (0.1, 0.2, 0.3)
    transform.inputs["Rotation"].default_value = (0, pi / 2, pi / 2)
    if source is not None:
        coords = tree.nodes.new("ShaderNodeTexCoord")
        tree.links.new(coords.outputs[source], transform.inputs["Vector"])
    texture = tree.nodes.new(kind)
    if kind == "ShaderNodeTexImage":
        texture.image = image
        texture.projection = projection
    tree.links.new(transform.outputs["Vector"], texture.inputs["Vector"])
    return texture

for i, source in enumerate(["Object", "Generated", None, "UV", "Window", "Box", "Image Object"]):
    name = source or "Unlinked"
    bpy.ops.mesh.primitive_plane_add(location=(i * 3, 0, 0))
    bpy.context.object.name = name
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    tree = material.node_tree
    if source in ("Box", "Image Object"):
        texture = mapped_texture(tree, "Object", "ShaderNodeTexImage", "BOX" if source == "Box" else "FLAT")
    else:
        texture = mapped_texture(tree, source, "ShaderNodeTexGradient")
    tree.links.new(texture.outputs["Color"], tree.nodes.get("Principled BSDF").inputs["Base Color"])
    bpy.context.object.active_material = material

world = bpy.data.worlds.new("Sky")
bpy.context.scene.world = world
world.use_nodes = True
tree = world.node_tree
texture = mapped_texture(tree, "Normal", "ShaderNodeTexImage")
tree.links.new(texture.outputs["Color"], tree.nodes.get("Background").inputs["Color"])
m3d.save({str(saved)!r})
'''
        _, answer = await self.call(script=script, packages='ThreeD', paths=f'{self.work} rw')
        self.assertTrue(saved.exists(), self.text_of(answer))
        scene = micro3d.decode_m3d(saved.read_bytes()).scene
        nodes = {node.name: node for node in scene.iter_nodes()}
        point = SimpleNamespace(object_position=lambda: ((0, 0, 1), None, None))
        for name in ('Object', 'Generated', 'Unlinked', 'Image Object'):
            with self.subTest(source=name):
                mapping = nodes[name].material.base_color.texture.mapping
                self.assertIsInstance(mapping, micro3d.XYZMap)
                self.assertEqual(mapping.tiling, (2, 3, 4))
                self.assertEqual(mapping.offset, (0.1, 0.2, 0.3))
                coords = mapping.compute(SimpleNamespace(inner=point), {}).p
                for actual, expected in zip(coords, (0.1, 4.2, 0.3)):
                    self.assertAlmostEqual(actual, expected)
        for name, kind in (('UV', micro3d.UVMap), ('Window', micro3d.ScreenMap), ('Box', micro3d.BoxMap),
                           ('Sky', micro3d.DirectionMap)):
            with self.subTest(source=name):
                mapping = (scene.environment.node.texture.mapping if name == 'Sky'
                           else nodes[name].material.base_color.texture.mapping)
                self.assertIsInstance(mapping, kind)
                self.assertEqual(mapping.tiling, (2, 3))
                self.assertEqual(mapping.offset, (0.1, 0.2))
                self.assertAlmostEqual(mapping.rotation, 90)
        self.assertEqual(scene.environment.node.texture.mapping.kind, 'latlong')

    def assert_same_camera_capture(self, first, second):
        for suffix in ('png', 'svg', 'txt'):
            with self.subTest(format=suffix, first=first, second=second):
                self.assertEqual(Path(self.work, f'{first}.{suffix}').read_bytes(),
                                 Path(self.work, f'{second}.{suffix}').read_bytes())

    async def test_assigning_bpy_camera_updates_renderers_and_checkpoint(self):
        from modules.graphics3d.lib import micro3d
        from modules.graphics3d.lib.micro3d.core.limits import Homeostasis
        from modules.graphics3d.lib.micro3d.image.png import decode_png

        await self.catalog_ready()
        checkpoint = Path(self.work, 'selected.m3d')
        script = CAMERA_SCENE + CAMERA_CAPTURES + f'''folder = {self.work!r}
capture(folder, "away")
bpy.context.scene.camera = chosen
bpy.ops.object.camera_add(location=(30, 0, 6))
bpy.data.objects.new("extra", bpy.data.cameras.new("Extra optics"))
print(bpy.context.scene.camera.name)
capture(folder, "chosen")
capture(folder, "iso", view="iso")
m3d.save({str(checkpoint)!r})
'''
        messages, answer = await self.call(script=script, packages='ThreeD', paths=f'{self.work} rw')
        self.assertEqual([chunk.text for chunk in self.local_prints(messages)], ['chosen\n'], self.text_of(answer))
        self.assertTrue(checkpoint.is_file(), self.text_of(answer))
        result = micro3d.decode_m3d(checkpoint.read_bytes()).scene
        self.assertEqual(result.active_camera().name, 'chosen')

        away = decode_png(Path(self.work, 'away.png').read_bytes(), Homeostasis())
        chosen = decode_png(Path(self.work, 'chosen.png').read_bytes(), Homeostasis())
        for image, visible in ((away, False), (chosen, True)):
            center = (image.width * (image.height // 2) + image.width // 2) * image.channels
            self.assertEqual(image.data[center:center + image.channels] != image.data[:image.channels], visible)
        for label, visible in (('away', False), ('chosen', True)):
            svg = Path(self.work, f'{label}.svg').read_text(encoding='utf-8')
            xs = [float(x) for x in re.findall(r'[ML](-?\d+(?:\.\d+)?),', svg)]
            self.assertTrue(xs, svg)
            self.assertTrue(all(0 <= x < chosen.width for x in xs) if visible else max(xs) < 0, xs)
        away_ascii = Path(self.work, 'away.txt').read_text(encoding='utf-8')
        chosen_ascii = Path(self.work, 'chosen.txt').read_text(encoding='utf-8')
        self.assertEqual(len(set(''.join(away_ascii.splitlines()))), 1)
        self.assertGreater(len(set(''.join(chosen_ascii.splitlines()))), 1)
        for suffix in ('png', 'svg', 'txt'):
            with self.subTest(format=suffix):
                self.assertNotEqual(Path(self.work, f'chosen.{suffix}').read_bytes(),
                                    Path(self.work, f'iso.{suffix}').read_bytes())

        script = 'import bpy\n' + CAMERA_CAPTURES + f'''m3d.load({str(checkpoint)!r}, replace=True)
print(bpy.context.scene.camera.name)
capture({self.work!r}, "loaded")
capture({self.work!r}, "named", view="camera:chosen")
try:
    m3d.render(view="missing")
except ValueError as error:
    print(str(error))
'''
        messages, answer = await self.call(script=script, packages='ThreeD', paths=f'{self.work} rw')
        output = self.local_text(messages)
        self.assertTrue(output.startswith('chosen\n'), self.text_of(answer))
        self.assertIn("unknown view 'missing'", output)
        self.assertIn('omit both for the active camera', output)
        self.assert_same_camera_capture('chosen', 'loaded')
        self.assert_same_camera_capture('chosen', 'named')

    async def test_clearing_bpy_camera_preserves_native_renderers_and_checkpoint(self):
        from modules.graphics3d.lib import micro3d

        await self.catalog_ready()
        checkpoint = Path(self.work, 'cleared.m3d')
        script = CAMERA_SCENE + CAMERA_CAPTURES + f'''folder = {self.work!r}
bpy.context.scene.camera = chosen
capture(folder, "chosen")
bpy.context.scene.camera = None
print(bpy.context.scene.camera is None)
capture(folder, "cleared")
m3d.save({str(checkpoint)!r})
data = m3d.snapshot()
bpy.context.scene.camera = away
m3d.restore(data, replace=True)
print(bpy.context.scene.camera.name)
capture(folder, "restored")
'''
        messages, answer = await self.call(script=script, packages='ThreeD', paths=f'{self.work} rw')
        self.assertEqual(self.local_text(messages), 'True\nchosen\n', self.text_of(answer))
        self.assert_same_camera_capture('chosen', 'cleared')
        self.assert_same_camera_capture('cleared', 'restored')
        result = micro3d.decode_m3d(checkpoint.read_bytes()).scene
        self.assertEqual(result.active_camera().name, 'chosen')

        script = 'import bpy\n' + CAMERA_CAPTURES + f'''m3d.load({str(checkpoint)!r}, replace=True)
print(bpy.context.scene.camera.name)
capture({self.work!r}, "loaded")
'''
        messages, answer = await self.call(script=script, packages='ThreeD', paths=f'{self.work} rw')
        self.assertEqual([chunk.text for chunk in self.local_prints(messages)], ['chosen\n'], self.text_of(answer))
        self.assert_same_camera_capture('cleared', 'loaded')

    async def test_camera_after_scene_merge_and_deletion(self):
        from modules.graphics3d.lib import micro3d

        await self.catalog_ready()
        incoming = Path(self.work, 'incoming.m3d')
        source = micro3d.Scene()
        source.set_active_camera(source.add_camera(name='incoming'))
        incoming.write_bytes(micro3d.encode_m3d(source))
        script = CAMERA_SCENE + CAMERA_CAPTURES + f'''folder = {self.work!r}
capture(folder, "away")
bpy.context.scene.camera = chosen
capture(folder, "chosen")
m3d.load({str(incoming)!r}, replace=False)
print(bpy.data.objects["incoming"].name, bpy.context.scene.camera.name)
capture(folder, "merged")
bpy.data.objects.remove(bpy.data.objects["incoming"])
try:
    bpy.context.scene.camera = bpy.data.objects["Cube"]
except ValueError as error:
    print(str(error))
bpy.data.objects.remove(chosen)
print(bpy.context.scene.camera is None)
try:
    bpy.context.scene.camera = chosen
except ValueError as error:
    print(str(error))
capture(folder, "deleted")
bpy.data.objects.remove(away)
capture(folder, "camera-less")
capture(folder, "iso", view="iso")
'''
        messages, answer = await self.call(script=script, packages='ThreeD', paths=f'{self.work} rw')
        output = self.local_text(messages)
        self.assertEqual(output, 'incoming chosen\nscene.camera takes a camera object\nTrue\n'
                         'the object "chosen" was deleted\n', self.text_of(answer))
        self.assert_same_camera_capture('chosen', 'merged')
        self.assert_same_camera_capture('away', 'deleted')
        self.assert_same_camera_capture('iso', 'camera-less')

    async def test_world_uses_ray_coordinates_for_procedural_textures(self):
        from modules.graphics3d.lib import micro3d

        await self.catalog_ready()
        script = f'''import bpy
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add()
material = bpy.data.materials.new("Noise material")
material.use_nodes = True
surface = material.node_tree
coords = surface.nodes.new("ShaderNodeTexCoord")
noise = surface.nodes.new("ShaderNodeTexNoise")
surface.links.new(coords.outputs["Generated"], noise.inputs["Vector"])
surface.links.new(noise.outputs["Color"], surface.nodes.get("Principled BSDF").inputs["Base Color"])
bpy.context.object.data.materials.append(material)
world = bpy.data.worlds.new("Sky")
bpy.context.scene.world = world
world.use_nodes = True
tree = world.node_tree
coords = tree.nodes.new("ShaderNodeTexCoord")
noise = tree.nodes.new("ShaderNodeTexNoise")
ramp = tree.nodes.new("ShaderNodeValToRGB")
tree.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
tree.links.new(ramp.outputs["Color"], tree.nodes.get("Background").inputs["Color"])
m3d.save({self.work!r} + "/default.m3d")
mapping = tree.nodes.new("ShaderNodeMapping")
mapping.inputs["Scale"].default_value = (2.0, 3.0, 4.0)
tree.links.new(coords.outputs["Generated"], mapping.inputs["Vector"])
tree.links.new(mapping.outputs["Vector"], noise.inputs["Vector"])
m3d.save({self.work!r} + "/generated.m3d")
tree.links.new(coords.outputs["Window"], noise.inputs["Vector"])
m3d.save({self.work!r} + "/window.m3d")
tree.links.new(coords.outputs["UV"], noise.inputs["Vector"])
try:
    m3d.save({self.work!r} + "/invalid.m3d")
except ValueError as error:
    print(str(error))
'''
        messages, answer = await self.call(script=script, packages='ThreeD', paths=f'{self.work} rw')
        output = self.local_text(messages)
        self.assertIn("World texture coordinates 'UV'", output, self.text_of(answer))
        self.assertFalse(Path(self.work, 'invalid.m3d').exists())
        for name in ('default', 'generated', 'window'):
            with self.subTest(name=name):
                data = Path(self.work, f'{name}.m3d').read_bytes()
                scene = micro3d.decode_m3d(data).scene
                cube = next(node for node in scene.iter_nodes() if node.name == 'Cube')
                self.assertIsInstance(cube.material.base_color.texture.mapping, micro3d.XYZMap)
                mapping = scene.environment.node.texture.mapping
                if name == 'window':
                    self.assertIsInstance(mapping, micro3d.ScreenMap)
                else:
                    self.assertIsInstance(mapping, micro3d.DirectionMap)
                    self.assertEqual(mapping.kind, 'direction')
                    self.assertEqual(mapping.tiling, (2, 3, 4) if name == 'generated' else (1, 1, 1))

    async def test_degenerate_mesh_reports_a_gap_and_saves_in_typhon(self):
        from modules.graphics3d.lib import micro3d

        await self.catalog_ready()
        saved = Path(self.work, 'degenerate.m3d')
        script = f'''import bpy
bpy.ops.wm.read_factory_settings(use_empty=True)
peer = bpy.data.meshes.new("peer")
peer.from_pydata([(0, 1, 1), (1, 1, 1), (0, 2, 1)], [], [(0, 1, 2)])
degenerate = bpy.data.meshes.new("degenerate")
degenerate.from_pydata([(0, 0, 0), (0, 0, 0), (0, 3, 0)], [], [(0, 1, 2)])
bpy.context.collection.objects.link(bpy.data.objects.new("peer", peer))
bpy.context.collection.objects.link(bpy.data.objects.new("degenerate", degenerate))
print(m3d.report(max_bytes=0))
m3d.save({str(saved)!r})
'''
        _, answer = await self.call(script=script, packages='ThreeD', paths=f'{self.work} rw')
        self.assertTrue(saved.is_file(), self.text_of(answer))
        scene = micro3d.decode_m3d(saved.read_bytes()).scene
        mesh = scene.measure('degenerate')
        self.assertEqual(mesh.triangles, 1)
        self.assertEqual(len(mesh.zero_area), 1)
        gap = scene.gap('peer', 'degenerate')
        self.assertEqual(gap.kind, 'separate')
        self.assertAlmostEqual(gap.distance, 1)

    async def test_area_light_power_survives_millimetre_scene_round_trip(self):
        import math

        from modules.graphics3d.lib import micro3d

        await self.catalog_ready()
        first = Path(self.work, 'area-first.m3d')
        saved = Path(self.work, 'area-saved.m3d')
        script = f'''import bpy
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.context.scene.unit_settings.scale_length = 0.001
lamp = bpy.data.lights.new("Softbox", type="AREA")
lamp.shape = "RECTANGLE"
lamp.energy = 6
lamp.size = 40
lamp.size_y = 25
obj = bpy.data.objects.new("Softbox", lamp)
bpy.context.collection.objects.link(obj)
m3d.save({str(first)!r})
m3d.load({str(first)!r}, replace=True)
lamp = bpy.data.objects["Softbox"].data
print("POWER", lamp.energy)
lamp.color = (0.8, 0.9, 1)
m3d.save({str(saved)!r})
'''
        messages, answer = await self.call(script=script, packages='ThreeD', paths=f'{self.work} rw')
        output = self.local_text(messages)
        self.assertIn('POWER', output, self.text_of(answer))
        self.assertAlmostEqual(float(output.split('POWER', 1)[1].split()[0]), 6.0)
        self.assertTrue(saved.is_file(), self.text_of(answer))
        scene = micro3d.decode_m3d(saved.read_bytes()).scene
        lamp = scene.lights()[0].payload
        self.assertAlmostEqual(lamp.luminance(scene.unit), 6 / (math.pi * 0.04 * 0.025))
        self.assertEqual(lamp.color, (0.8, 0.9, 1.0))

    async def test_report_byte_limit_and_full_log(self):
        await self.catalog_ready()
        script = '''import bpy
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add()
bpy.context.object.name = "Опора"
bpy.ops.mesh.primitive_cube_add(location=(0, 0, 3))
print(m3d.report(reset=False, max_bytes=240))
print(len(m3d.report(max_bytes=0)))
print(m3d.report())
'''
        messages, answer = await self.call(script=script, packages='ThreeD')
        output = self.local_text(messages).rstrip()
        preview, total, drained = output.rsplit('\n', 2)
        self.assertTrue(preview.startswith('[Earlier report text omitted]'), preview)
        self.assertLessEqual(len(preview.encode('utf-8')), 240)
        self.assertGreater(int(total), len(preview))
        self.assertEqual(drained, 'no changes')

    async def test_refused_mesh_export_explains_the_failed_feature_and_keeps_file(self):
        import warnings
        from modules.graphics3d.lib import micro3d as m

        await self.catalog_ready()
        source = Path(self.work, 'source.m3d')
        target = Path(self.work, 'previous.stl')
        scene = m.Scene()
        part = m.CADBody(stack=[m.SketchFeature("sk", plane="XY", entities=m.rect(0, 0, 40, 30)),
                                m.Extrude(10, name="base")])
        part.add(m.Hole(m.faces(name='missing'), [(0, 0)], 4))
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', m.StackWarning)
            scene.add_body(part, name='damaged')
            data = m.encode_m3d(scene)
        source.write_bytes(data)
        target.write_bytes(b'previous')
        script = f"""m3d.load({str(source)!r}, replace=True)
try:
    m3d.export({str(target)!r})
except ValueError as exc:
    print('refused', str(exc))
"""
        messages, answer = await self.call(script=script, packages='ThreeD', paths=f'{self.work} rw')
        text = self.local_text(messages)
        for word in ('refused', 'damaged', 'SELECTOR_EMPTY'):
            self.assertIn(word, text)
        self.assertEqual(source.read_bytes(), data)
        self.assertEqual(target.read_bytes(), b'previous')

    async def test_export_scopes_and_options_match_the_selected_api(self):
        await self.catalog_ready()
        messages, answer = await self.call(script="""import trimesh
a = trimesh.creation.box(extents=[1, 2, 3])
b = trimesh.creation.box(extents=[1, 1, 1])
b.apply_translation([10, 0, 0])
s = trimesh.Scene()
s.add_geometry(a)
data = s.export(file_type="stl")
print("selection", len(data))
print("other", round(b.volume))""", packages='ThreeD')
        text = self.local_text(messages)
        self.assertIn("selection 684", text)
        self.assertIn("other 1", text)
        ply = Path(self.work, 'out.ply')
        stl = Path(self.work, 'out.stl')
        messages, answer = await self.call(script=f"""import bpy
import bmesh
bpy.ops.wm.read_homefile(use_empty=True)
bpy.ops.mesh.primitive_cube_add(size=2)
ob = bpy.context.active_object
bm = bmesh.new()
bm.from_mesh(ob.data)
print("mesh", len(bm.verts))
bm.to_mesh(ob.data)
bm.free()
bpy.ops.wm.ply_export(filepath={str(ply)!r}, ascii_format=True)
try:
    bpy.ops.wm.stl_export(filepath={str(stl)!r}, global_scale=2)
except ValueError as exc:
    print("error", str(exc))""", packages='ThreeD', paths=f'{self.work} rw')
        text = self.local_text(messages)
        self.assertIn("mesh 8", text)
        self.assertIn("error global_scale", text)
        self.assertTrue(ply.read_bytes().startswith(b'ply\nformat ascii '))
        self.assertFalse(stl.exists())

    async def test_exchange_options_described_and_honoured(self):
        await self.catalog_ready()
        _, answer = await self.call('describe_package', package='ThreeD', section='files')
        self.assertIn('32-bit', self.text_of(answer))
        src = Path(self.work, 'src.obj')
        src.write_bytes(b'v 0 0 0\nv 1 0 0\nv 0 1 0\ns 5\nf 1 2 3\n')
        out = Path(self.work, 'out.obj')
        asset = Path(self.work, 'model.gltf')
        script = f"""
import cadquery as cq
import trimesh
print(m3d.import_file({str(src)!r}, smoothing='mask'))
print(m3d.export({str(out)!r}, smoothing='mask'))
p = cq.Workplane("XY").box(1,2,3)
print(cq.exporters.export(p, {str(asset)!r}, exportType='GLTF'))
box = trimesh.creation.box(extents=(1,2,3))
print("profile", "ascii" in str(box.export(file_type="ply", binary=False)[:48]))
try:
    box.export(file_type="stl", unit="inch")
except ValueError as exc:
    print("refused", str(exc))
"""
        messages, answer = await self.call(script=script, packages='ThreeD', paths=f'{self.work} rw')
        self.assertIn('profile True', self.local_text(messages), self.text_of(answer))
        self.assertIn('refused stl: unsupported', self.local_text(messages), self.text_of(answer))
        self.assertIn(b'\ns 5\n', out.read_bytes())
        self.assertTrue(asset.is_file() and asset.with_suffix('.bin').is_file())

    async def test_dxf_profiles_keep_units_arcs_layers_and_open_endpoints(self):
        await self.catalog_ready()
        src = Path(self.work, 'drawing.dxf')
        src.write_text("\n".join(map(str, (
            0, 'SECTION', 2, 'HEADER', 9, '$INSUNITS', 70, 5, 0, 'ENDSEC',
            0, 'SECTION', 2, 'ENTITIES', 0, 'CIRCLE', 8, 'Part', 10, 0, 20, 0, 40, .5,
            0, 'LWPOLYLINE', 8, 'Part', 70, 1, 90, 2, 10, -2, 20, 0, 42, 1, 10, 2, 20, 0, 42, 1,
            0, 'LWPOLYLINE', 8, 'Notes', 70, 0, 90, 3, 10, 3, 20, 4, 10, 5, 20, 6, 10, 7, 20, 4,
            0, 'ENDSEC', 0, 'EOF'))), encoding='ascii')
        script = f"""
import cadquery as cq
try:
    cq.importers.importDXF({str(src)!r}, exclude=["PART"])
except ValueError as e:
    print("open", str(e))
p = cq.importers.importDXF({str(src)!r}, include=["part"]).extrude(4)
print("analytic", p.val().isValid(), round(p.val().Volume(), 5))
"""
        messages, answer = await self.call(script=script, packages='ThreeD', paths=f'{self.work} rw')
        output = self.local_text(messages)
        self.assertIn('not closed', output)
        self.assertIn('analytic True 4712.38898', output, self.text_of(answer))

    async def test_sat_import_reports_a_skipped_body_in_typhon(self):
        from modules.graphics3d.lib import micro3d

        await self.catalog_ready()
        scene = micro3d.Scene(unit=0.001)
        scene.add_box(name='good', width=20, height=8, depth=10)
        scene.add_box(name='unsupported', translation=(50, 0, 0))
        encoded = micro3d.encode_sat(scene)
        # Give the second serialized body's first face an unsupported surface.
        data = encoded.files[encoded.main]
        rows = data.splitlines(keepends=True)
        second_lump = int(rows[4].split()[4][1:]) + 3
        shell = int(rows[second_lump].split()[5][1:]) + 3
        face = int(rows[shell].split()[6][1:]) + 3
        surface = int(rows[face].split()[8][1:]) + 3
        self.assertTrue(rows[surface].startswith(b'plane-surface '))
        rows[surface] = rows[surface].replace(b'plane-surface ', b'spline-surface ', 1)
        src = Path(self.work, 'input.sat')
        dst = Path(self.work, 'output.sat')
        src.write_bytes(b''.join(rows))
        script = f'''
print(m3d.import_file({str(src)!r}))
print(m3d.report())
print(m3d.export({str(dst)!r}))
'''
        messages, answer = await self.call(script=script, packages='ThreeD', paths=f'{self.work} rw')
        output = self.local_text(messages)
        self.assertIn("['input']", output)
        self.assertIn('skipped: body #1', output)
        self.assertIn('spline-surface', output)
        self.assertIn('written', output)
        result = micro3d.decode_sat(dst.read_bytes())
        body, = result.root.children
        self.assertTrue(result.scene.measure(body).closed)

    async def test_editable_face_shading_is_local_and_reversible(self):
        await self.catalog_ready()
        script = """import bpy
bpy.ops.wm.read_factory_settings(use_empty=True)
data = bpy.data.meshes.new("hinge")
data.from_pydata([(0,0,0),(1,0,0),(0,1,0),(0,0,1)],[],[(0,1,2),(1,0,3)],shade_flat=False)
ob = bpy.data.objects.new("hinge", data)
bpy.context.collection.objects.link(ob)
p = ob.data.polygons
assert p[0].use_smooth and p[1].use_smooth
p[1].use_smooth = False
assert p[0].use_smooth and not p[1].use_smooth
p[1].use_smooth = True
assert p[1].use_smooth
print("ok")
"""
        messages, answer = await self.call(script=script, packages='ThreeD')
        self.assertEqual([chunk.text for chunk in self.local_prints(messages)], ['ok\n'], self.text_of(answer))

    async def test_cad_stl_tolerances_reach_the_sampler(self):
        await self.catalog_ready()
        coarse = Path(self.work, 'coarse.stl')
        fine = Path(self.work, 'fine.stl')
        blocked = Path(self.work, 'blocked.stl')
        script = """import cadquery as cq
part = cq.Workplane("XY").circle(12).extrude(4)
cq.exporters.export(part, coarse, tolerance=0.3, angularTolerance=0.4)
part.val().exportStl(fine, tolerance=0.01, angularTolerance=0.08)
"""
        _, answer = await self.call(script=script, packages='ThreeD',
                                    inputs=f'coarse: {coarse}\nfine: {fine}', paths=f'{self.work} rw')
        self.assertTrue(coarse.exists() and fine.exists(), self.text_of(answer))
        self.assertGreater(fine.stat().st_size, coarse.stat().st_size)
        _, answer = await self.call(script='import cadquery as cq\ncq.Workplane("XY").circle(3).extrude(1).val().exportStl(path, tolerance=-1)',
                                    packages='ThreeD', inputs=f'path: {blocked}', paths=f'{self.work} rw')
        self.assertIn('tolerance', self.text_of(answer))
        self.assertFalse(blocked.exists())

    async def test_native_revolve_and_nested_cut(self):
        await self.catalog_ready()
        script = '''import cadquery as cq
for angle in (180,360):
    path = cq.Workplane("XY").polyline([(5,-5),(9,-5),(9,5),(5,5)]).close()
    part = path.revolve(angle)
    print(part.history())
    print("tube", abs(part.val().Volume() - 560*3.141593*angle/360) < 14)
plate = cq.Workplane("XY").box(40,30,10).faces(">Z").workplane()
plate = plate.rect(14,12).rect(8,6).cutThruAll()
print("island", round(plate.val().Volume()))
print("cone", round(cq.Workplane("XY").cone(6,0,4).val().Volume()))
'''
        messages, answer = await self.call(script=script, packages='ThreeD')
        text = self.local_text(messages)
        self.assertNotIn('Error while running', self.text_of(answer), text)
        self.assertEqual(text.count('tube True'), 2, text)
        self.assertIn('revolve', text, text)
        self.assertNotIn('bore', text)
        self.assertIn('island 10800', text, text)
        self.assertIn('cone 100', text, text)

    async def test_cad_revolve_examples_and_curve_policy(self):
        await self.catalog_ready()
        folder = Path(ROOT, 'modules', GRAPHICS, '.skills', 'threed-cad', 'scripts')
        for name in ('revolve_stepped_section', 'advanced_sector_with_countersinks'):
            script = (folder / (name + '.py')).read_text(encoding='utf-8')
            messages, answer = await self.call(script=script, packages='ThreeD', inputs=f'destination: {self.work}',
                                        paths=f'{self.work} rw')
            text = self.local_text(messages)
            self.assertNotIn('Error while running', self.text_of(answer), text)
            self.assertTrue(Path(self.work, name + '.m3d').is_file(), text)
            self.assertIn('Countersink seats 2' if name.startswith('advanced') else 'Revolve', text)
        script = '''import cadquery as cq
p = cq.Workplane("XY").pushPoints([(7,0)]).circle(2).revolve(%s)
print(p.history())
'''
        _, denied = await self.call(script=script % '', packages='ThreeD')
        self.assertIn('arcTolerance', self.text_of(denied))
        messages, accepted = await self.call(script=script % 'arcTolerance=0.1', packages='ThreeD')
        self.assertIn('arcs=approximate', self.local_text(messages), self.text_of(accepted))

    async def test_default_countersink_reaches_cad(self):
        await self.catalog_ready()
        script = '''import cadquery as cq
part = cq.Workplane("XY").box(20, 15, 4)
part = part.faces(">Z").workplane().cskHole(2, 4)
print(part.history())
'''
        messages, answer = await self.call(script=script, packages='ThreeD')
        text = self.local_text(messages)
        self.assertIn('csk_hole', text, text)
        self.assertNotIn('Error while running', self.text_of(answer))

    async def test_coincident_union_reports_refusal_and_keeps_both_parts(self):
        await self.catalog_ready()
        script = '''import cadquery as cq
a = cq.Workplane("XY").box(4, 4, 4)
b = cq.Workplane("XY").box(4, 4, 4)
before = m3d.text(faces=False)
try:
    a.union(b)
except ValueError as error:
    print(str(error))
    print(before == m3d.text(faces=False))
'''
        messages, answer = await self.call(script=script, packages='ThreeD')
        output = self.local_text(messages)
        self.assertEqual(output.count('NO_EFFECT'), 1, self.text_of(answer))
        self.assertTrue(output.rstrip().endswith('True'), output)

    async def test_measurement_method_and_fallback(self):
        await self.catalog_ready()
        script = '''import cadquery as cq
import trimesh as tm
p = cq.Workplane("XY").box(8,8,8)
s = p.val()
print("box", m3d.measure(p)["method"], s.measurements()["method"])
tool = cq.Workplane("XY").cone(2,1,2,centered=True)
s = p.cut(tool).val()
r = m3d.measure(s)
print("shell", r["method"], r["by_mesh"], r["integration_delta"], r["closed"])
print("consistent", abs(r["volume"] - s.Volume()) < 1e-8, abs(r["area"] - s.Area()) < 1e-8)
print("volume", abs(r["volume"] - (512-14*3.141592653589793/3)) < 1e-7)
a = tm.creation.box(extents=[4,4,4])
print("primitive", m3d.measure(a)["method"], a.mass_properties["by_mesh"])
raw = tm.Trimesh(vertices=[[0,0,0],[1,0,0],[0,1,0],[0,0,1]],
                  faces=[[0,2,1],[0,1,3],[0,3,2],[1,2,3]])
print("mesh", m3d.measure(raw)["method"], raw.mass_properties["by_mesh"])
sheet = tm.Trimesh(vertices=[[0,0,0],[1,0,0],[0,1,0]], faces=[[0,1,2]])
r = m3d.measure(sheet)
print("open", r["volume"], r["closed"], r["area"])
'''
        messages, answer = await self.call(script=script, packages='ThreeD')
        output = self.local_text(messages)
        for line in ('box formula formula', 'shell boundary False None True', 'consistent True True',
                     'volume True', 'primitive formula False', 'mesh mesh True', 'open None False 0.5'):
            self.assertIn(line, output, self.text_of(answer))

    async def test_cad_two_pockets_and_no_effect_keep_history(self):
        await self.catalog_ready()
        script = '''import cadquery as cq
p = cq.Workplane("XY").box(200, 150, 90)
a = cq.Workplane("XY", origin=(0, 0, 20)).center(-70, 0).rect(10, 30).extrude(30)
b = cq.Workplane("XY", origin=(0, 0, 20)).center(-50, 0).rect(10, 30).extrude(30)
p = p.cut(a)
print(p.val().isValid(), round(p.val().Volume()))
p = p.cut(b)
print(p.val().isValid(), round(p.val().Volume()))
miss = cq.Workplane("XY").center(300, 0).rect(10, 30).extrude(30)
before = m3d.text(faces=False)
try:
    p.cut(miss)
except ValueError as error:
    print("NO_EFFECT" in str(error), before == m3d.text(faces=False), round(p.val().Volume()))
'''
        messages, answer = await self.call(script=script, packages='ThreeD', seconds=30)
        output = self.local_text(messages)
        self.assertIn('True 2692500', output, self.text_of(answer))
        self.assertIn('True 2685000', output, self.text_of(answer))
        self.assertIn('True True 2685000', output)

    async def test_boolean_description_and_union_history(self):
        await self.catalog_ready()
        _, answer = await self.call('describe_package', package='ThreeD', section='cq_edit')
        for method in ('union', 'intersect', 'cut'):
            self.assertIn(method + '(', self.text_of(answer))
        self.assertIn('every part in a list', self.text_of(answer))
        script = """import cadquery as cq
p = cq.Workplane("XY").box(40, 30, 10)
boss = cq.Workplane("XY", origin=(0, 0, 5)).rect(8, 6).extrude(4)
p = p.union(boss)
print(p.history())
print("joined", p.val().isValid(), round(p.val().Volume()))
"""
        messages, answer = await self.call(script=script, packages='ThreeD', seconds=30)
        result = self.local_text(messages)
        self.assertIn('joined True 12192', result, self.text_of(answer))
        self.assertIn('Boolean', result)

    async def test_boolean_groups_publish_one_editable_part(self):
        from modules.graphics3d.lib import micro3d as m
        await self.catalog_ready()
        for method, op, expected in [('union', 'union', 12384), ('cut', 'difference', 11616),
                                     ('intersect', 'intersection', 3840)]:
            with self.subTest(method=method):
                dst = Path(self.work, method + '.m3d')
                if method == 'intersect':
                    operands = 'a = cq.Workplane("XY").box(24,40,14)\nb = cq.Workplane("XY").box(36,16,18)'
                else:
                    z = 5 if method == 'union' else 1
                    depth = 4 if method == 'union' else 5
                    operands = f'''a = cq.Workplane("XY", origin=(0,0,{z})).center(-8,0).rect(8,6).extrude({depth})
b = cq.Workplane("XY", origin=(0,0,{z})).center(8,0).rect(8,6).extrude({depth})'''
                script = f'''import cadquery as cq
p = cq.Workplane("XY").box(40,30,10)
{operands}
p = p.{method}([a, b])
print(p.history())
print("accepted", p.val().isValid(), round(p.val().Volume()))
m3d.save({str(dst)!r})
'''
                messages, answer = await self.call(script=script, packages='ThreeD', paths=f'{self.work} rw', seconds=40)
                body = self.local_text(messages)
                self.assertIn('accepted True ' + str(expected), body, self.text_of(answer))
                self.assertEqual(body.count('Boolean'), 2, body)
                sc = m.decode_m3d(dst.read_bytes()).scene
                nodes = [n for n in sc.iter_nodes() if isinstance(n.payload, m.CADBody)]
                self.assertEqual(len(nodes), 1)
                part = nodes[0].payload
                self.assertEqual([x.op for x in part.stack if isinstance(x, m.Boolean)], [op, op])
                self.assertEqual(m.brep_validate(part.body().brep), [])
                self.assertAlmostEqual(sc.measure(nodes[0]).volume, expected)
                self.assertEqual(len({x.name for x in part.stack if isinstance(x, m.Boolean)}), 2)

    async def test_empty_second_intersection_keeps_the_group_available(self):
        await self.catalog_ready()
        script = '''import cadquery as cq
p = cq.Workplane("XY").box(40, 30, 10)
a = cq.Workplane("XY").box(24, 40, 14)
b = cq.Workplane("XY").center(15, 0).box(4, 16, 18)
before = m3d.text(faces=False)
try:
    p.intersect([a, b])
except ValueError as error:
    print("empty", "BOOLEAN_EMPTY" in str(error), before == m3d.text(faces=False))
    print("volumes", round(p.val().Volume()), round(a.val().Volume()), round(b.val().Volume()))
print("retry", round(p.intersect([a]).val().Volume()))
'''
        messages, answer = await self.call(script=script, packages='ThreeD', seconds=30)
        result = self.local_text(messages)
        for marker in ('empty True True', 'volumes 12000 13440 1152', 'retry 7200'):
            self.assertIn(marker, result, self.text_of(answer))

    async def test_cad_crossing_bores_keep_a_solid(self):
        await self.catalog_ready()
        for radius, expected in ((3, 11411.201652), (2, 11540.011842)):
            with self.subTest(radius=radius):
                await self._crossing_cut(radius, expected)

    async def _crossing_cut(self, radius, expected):
        script = f'''import cadquery as cq
stock = cq.Workplane("XY").box(40, 30, 10)
first = cq.Workplane("XY").circle({radius}).extrude(6, both=True)
second = cq.Workplane("XZ").circle(2).extrude(16, both=True)
part = stock.cut(first).cut(second)
print("solid", part.val().isValid(), abs(part.val().Volume() - {expected}) < 10)
'''
        messages, answer = await self.call(script=script, packages='ThreeD', seconds=30)
        result = self.local_text(messages)
        self.assertIn('solid True True', result, self.text_of(answer))

    async def test_cad_explicit_mesh_and_rollback_of_a_group(self):
        await self.catalog_ready()
        script = '''import cadquery as cq
p = cq.Workplane("XY").box(20, 16, 10)
a = cq.Workplane("XY", origin=(0, 0, 2)).center(-5, 0).rect(2, 4).extrude(5)
b = cq.Workplane("XY", origin=(0, 0, 2)).center(50, 0).rect(2, 4).extrude(5)
before = m3d.text(faces=False)
try:
    p.cut([a, b])
except ValueError as error:
    print("unchanged", "NO_EFFECT" in str(error), before == m3d.text(faces=False))
out = p.cut(a, as_mesh=True)
print(out.val().isValid(), round(out.val().Volume()))
print("PolyMesh" in str(m3d.report()))
'''
        messages, answer = await self.call(script=script, packages='ThreeD', seconds=30)
        output = self.local_text(messages)
        self.assertIn('unchanged True True', output, self.text_of(answer))
        self.assertIn('True 3176', output, self.text_of(answer))
        self.assertTrue(output.rstrip().endswith('True'), output)

    async def test_trimesh_topology_and_boolean(self):
        await self.catalog_ready()
        script = '''import trimesh as tm
a = tm.creation.box(extents=[4, 4, 4])
b = tm.creation.box(extents=[2, 2, 2])
b.apply_translation([2, 0, 0])
print(a.euler_number, a.is_watertight, a.is_winding_consistent, a.is_volume)
result = tm.boolean.union([a,b])
print(round(result.volume), round(a.volume), round(b.volume))
sheet = tm.Trimesh(vertices=[[0,0,0],[1,0,0],[0,1,0]], faces=[[0,1,2]])
print(sheet.is_watertight, sheet.is_volume)
try:
    print(sheet.volume)
except ValueError as error:
    print(str(error))
'''
        messages, answer = await self.call(script=script, packages='ThreeD', seconds=30)
        output = self.local_text(messages)
        self.assertIn('2 True True True', output, self.text_of(answer))
        self.assertIn('68 64 8', output, self.text_of(answer))
        self.assertIn('False False', output, self.text_of(answer))
        self.assertIn('watertight solid', output)

    async def test_cad_intersection_burnout_reaches_typhon(self):
        await self.catalog_ready()
        self.module_state.SETTINGS.limits.serotonin = 200_000
        script = '''import cadquery as cq
body = cq.Workplane("XY").circle(3).circle(2).extrude(12)
cutter = cq.Workplane("YZ").center(0, 5).circle(1.5).circle(1).extrude(8, both=True)
print("before cut")
body.cut(cutter, as_mesh=True)
print("after cut")
'''
        messages, answer = await self.call(script=script, packages='ThreeD', seconds=20)
        self.assertIn('before cut', self.local_text(messages))
        self.assertIs(self.meta_of(answer, 'typhon_heavy.stopped_by_guard'), True, self.text_of(answer))
        notes = self.notifications(self.kernel, code='typhon_heavy.script_stopped')
        self.assertTrue(any(note.payload['kind'] == 'burnout' for note in notes), notes)

    async def test_empty_parts_and_intentional_copies_in_typhon(self):
        await self.catalog_ready()
        script = '''import bpy
parts = []
for k in range(4):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    assert len(bpy.data.objects) == 0
    bpy.ops.mesh.primitive_cube_add(size=1, location=(3*k, 0, 0))
    bpy.context.object.name = "Cube"
    parts.append(m3d.snapshot())
bpy.ops.wm.read_factory_settings(use_empty=True)
for data in parts:
    print(m3d.restore(data,replace=False))
print(m3d.text(faces=False))
print(m3d.report())
print(m3d.restore(parts[0]))
print(len(bpy.data.objects))
print(m3d.report())
'''
        messages, answer = await self.call(script=script, packages='ThreeD', seconds=45)
        text = self.local_text(messages)
        for term in ('Cube.003', 'cameras 0', 'lights 0', 'renamed', 'append (', 'replace ('):
            self.assertIn(term, text, self.text_of(answer))
        self.assertIn("['Cube']\n1\n", text)

    async def test_restore_preserves_independent_roots_beside_a_group_named_world(self):
        from modules.graphics3d.lib import micro3d as m
        await self.catalog_ready()
        scene = m.Scene()
        branch = scene.add_empty(name='world', translation=(12, 0, 0))
        scene.add_box(name='inside', parent=branch, translation=(3, 0, 0))
        scene.add_box(name='outside', translation=(4, 0, 0))
        src, out = (Path(self.work, n + '.m3d') for n in ('forest', 'saved'))
        src.write_bytes(m.encode_m3d(scene))
        script = f'm3d.load({str(src)!r}, replace=True)\nm3d.save({str(out)!r})'
        _, answer = await self.call(script=script, packages='ThreeD', paths=f'{self.work} rw')
        self.assertTrue(out.is_file(), self.text_of(answer))
        saved = m.decode_m3d(out.read_bytes()).scene
        self.assertEqual(saved.measure('inside').box, scene.measure('inside').box)
        self.assertEqual(saved.measure('outside').box, scene.measure('outside').box)

    async def test_restore_with_procedural_field_and_authored_rig(self):
        from modules.graphics3d.lib import micro3d as m
        await self.catalog_ready()
        scene = m.Scene(unit=0.001)
        scene.add_box(name='Cube', material=m.StandardMaterial(roughness=m.Noise(mapping=m.XYZMap())))
        scene.add_camera(name='Camera', translation=(1, 2, 3))
        scene.add_light(name='Light', translation=(2, 1, 4))
        path = Path(self.work, 'part.m3d')
        path.write_bytes(m.encode_m3d(scene))
        script = '''import bpy
m3d.load(path,replace=True)
print(m3d.text(faces=False))
for k in range(3):
    print(m3d.load(path))
print(m3d.report())
try:
    m3d.restore(m3d.snapshot(),replace="append")
except (TypeError, ValueError):
    print("mode rejected")
print(len(bpy.data.objects))
'''
        messages, answer = await self.call(script=script, packages='ThreeD', inputs=f'path: {path}',
                                    paths=f'{self.work} r', seconds=45)
        text = self.local_text(messages)
        for term in ('roughness=Noise XYZMap', 'Camera.003', 'Light.003', 'Cube.003',
                     'cameras 3 → 4', 'lights 3 → 4', 'active camera Camera', 'mode rejected\n12'):
            self.assertIn(term, text, self.text_of(answer))

    async def test_cad_then_bpy_does_not_seed_starter_objects(self):
        await self.catalog_ready()
        script = '''import cadquery as cq
part = cq.Workplane("XY").box(1,2,3)
import bpy
print(len(bpy.data.objects))
print(m3d.text(faces=False))
'''
        messages, answer = await self.call(script=script, packages='ThreeD')
        text = self.local_text(messages)
        self.assertTrue(text.startswith('1\n'), self.text_of(answer))
        self.assertNotIn('Light', text)
        self.assertNotIn('Camera', text)
