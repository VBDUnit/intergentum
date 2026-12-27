# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Снимки ThreeD в лентах и в программном результате настоящего воркера Heavy."""
from unittest.mock import patch
import json
from pathlib import Path
import struct

from kernel.entities.chunks import BinaryChunk
from tests.stand.graphics3d.test_facade import ThreeDStand


_RENDER = '''import bpy
s = bpy.context.scene
s.render.engine = "BLENDER_WORKBENCH"
s.render.resolution_x = 48
s.render.resolution_y = 32
s.render.resolution_percentage = 100
s.render.film_transparent = True
bpy.ops.render.render()
rr = bpy.data.images["Render Result"]
'''


def manifest(data):
    """Проверка содержимого независимо от того, что показал декодер."""
    magic, version, length = struct.unpack_from('<4sII', data)
    assert magic == b'M3D\0' and version
    return json.loads(data[12:12 + length])


def bodies(scene):
    from modules.graphics3d.lib import micro3d as m
    return [n for n in scene.iter_nodes() if not isinstance(n.payload, m.Empty)]


class ReturnableStand(ThreeDStand):
    async def run_script(self, script, **kwargs):
        await self.catalog_ready()
        messages, answer = await self.call(script=script, packages='ThreeD', **kwargs)
        self.assertEqual(self.script_output(answer, 'value'), ['done'], self.text_of(answer)[:650])
        self.local = self.local_prints(messages)
        self.output = self.local_text(messages)
        pub = [c for m in messages if self.meta_of(m, 'forward_group') for c in m.chunks]
        self.data = {c.id: bytes(await c.read_all_async()) for c in [*pub, *self.local]
                     if isinstance(c, BinaryChunk)}
        return pub

    def binary(self, chunk):
        return self.data[chunk.id]

    def scene(self, chunk):
        from modules.graphics3d.lib import micro3d as m
        self.assertIsInstance(chunk, BinaryChunk, getattr(chunk, 'text', ''))
        self.assertEqual((chunk.type_hint, chunk.extension), ('model/x-m3d', 'm3d'))
        return m.decode_m3d(self.binary(chunk)).scene

    def volume(self, chunk):
        scene = self.scene(chunk)
        part, = bodies(scene)
        measure = scene.measure(part)
        self.assertTrue(measure.construction_ok and measure.closed)
        return measure.volume

    async def test_cad_selections_versions_and_later_edits(self):
        chunks = await self.run_script('''import cadquery as cq
p = cq.Workplane("XY").box(1,2,3)
body = p.val()
sel = p.faces(">Z")
face = sel.val()
print(body.BoundingBox().zlen, face.BoundingBox().zlen)
print(p, end="")
publish_result(p, face, sel, sel.findSolid(), p.edges().val(), p.vertices().val(), p.faces(), body, sep="", end="")
publish_result(p.pushPoints([(1,2)]),p.circle(.25),cq.Workplane("XY"),sel.workplane(),sep="",end="")
q = sel.workplane().hole(.5)
print(len(bpy.context.scene.objects))
publish_result(p, q, body, sep="", end="")
print(len(bpy.context.scene.objects))
after = q.translate((1,2,3))
print(after.val().isValid())
"done"''')
        self.assertEqual(self.output, '3.0 0.0\n1\n1\nTrue\n')
        self.assertEqual(len(chunks), 15)
        self.assertIn('argument 2, Shape', chunks[1].text)
        self.assertIn('No solid', chunks[10].text)
        for i in (1, 2, 4, 5, 6, 8, 9, 11):
            self.assertIn('findSolid', chunks[i].text)
        for i in (12, 14):
            self.assertIn('earlier', chunks[i].text)
        for i in (0, 3, 7):
            self.assertAlmostEqual(self.volume(chunks[i]), 6)
        self.assertAlmostEqual(self.volume(chunks[13]), 6 - 3 * 3.141592653589793 / 16, places=5)
        self.assertEqual(self.binary(self.local[1]), self.binary(chunks[0]))
        self.assertEqual(len({c.id for c in [self.local[1], *chunks]}), len(chunks) + 1)

    async def test_png_is_the_saved_frame_and_scene_stays_live(self):
        from modules.graphics3d.lib import micro3d as m
        path = str(Path(self.work, 'frame.png'))
        published = await self.run_script(_RENDER + f'''
rr.save_render({path!r})
print(s, end="")
publish_result(s, rr, sep="", end="")
s.render.resolution_x = 64
s.render.filepath = {str(Path(self.work, "unwritten.png"))!r}
publish_result(rr, end="")
bpy.ops.render.render()
publish_result(bpy.data.images["Render Result"],end="")
other = bpy.data.images.load({path!r})
publish_result(s, other, rr, sep="", end="")
bpy.ops.wm.read_factory_settings(use_empty=True)
publish_result(rr, s, bpy.context.scene, sep="",end="")
"done"''', paths=self.work+' rw')
        self.assertEqual(len(published), 10)
        self.assertEqual([p.name for p in Path(self.work).iterdir()], ['frame.png'])
        self.assertEqual(len(self.local), 1)
        self.assertNotEqual(self.local[0].id, published[0].id)
        self.assertEqual(self.binary(self.local[0]), self.binary(published[0]))
        self.assertEqual(len(bodies(self.scene(published[0]))), 3)
        for idx in (1, 2, 3, 6):
            chunk = published[idx]
            self.assertEqual((chunk.extension, chunk.type_hint), ('png', 'image/png'))
            pixels = m.decode_image(self.binary(chunk))
            self.assertEqual((pixels.width, pixels.height), (48 if idx <= 2 else 64, 32))
        self.assertEqual(self.binary(published[1]), Path(path).read_bytes())
        self.assertEqual(self.binary(published[1]), self.binary(published[2]))
        self.assertEqual(self.binary(published[3]), self.binary(published[6]))
        self.assertIn('argument 2, Image', published[5].text)
        self.assertIn('Render Result', published[7].text)
        self.assertIn('replaced', published[8].text)
        self.assertFalse(bodies(self.scene(published[9])))

    async def test_local_scene_materials_and_snapshot_equivalence(self):
        pub = await self.run_script('''import bpy
bpy.ops.wm.read_factory_settings(use_empty=True)
s = bpy.context.scene
m = bpy.data.materials.new("Coating")
m.use_nodes = True
c = m.node_tree.nodes.get("Principled BSDF").inputs["Base Color"]
c.default_value = (1,0,0,1)
bpy.ops.mesh.primitive_cube_add()
obj = bpy.context.object
obj.active_material = m
print(s, end="")
c.default_value = (0,1,0,1)
m3d.report()
publish_result(s,obj,sep="",end="")
print(m3d.report())
publish_result(m3d.snapshot(),end="")
c.default_value = (0,0,1,1)
publish_result(s,end="")
"done"''')
        self.assertIn('no changes', self.output)
        self.assertEqual(len(pub), 4)
        self.assertEqual(self.binary(pub[0]), self.binary(pub[2]))
        for c, expected in ((self.local[0], (1, 0, 0)), (pub[0], (0, 1, 0)), (pub[1], (0, 1, 0)), (pub[3], (0, 0, 1))):
            obj, = bodies(self.scene(c))
            self.assertEqual(obj.material.params['base_color'], expected)

    async def test_cq_assembly_is_a_subtree(self):
        pub = await self.run_script('''import cadquery as cq
p = cq.Workplane("XY").box(2,3,4)
a = cq.Assembly(name="Outer")
inner = cq.Assembly(name="Inner")
publish_result(a,end="")
print(len(bpy.context.scene.objects))
inner.add(p, name="left")
inner.add(p, name="right",loc=cq.Location((5,0,0)))
a.add(inner, loc=cq.Location((1,2,3)))
n = cq.Workplane("XY").box(7,8,9)
publish_result(a,p,bpy.context.scene,sep="",end="")
"done"''')
        self.assertEqual(self.output, "1\n")
        self.assertIn('Add parts', pub[0].text)
        scene = self.scene(pub[1])
        self.assertEqual(scene.unit, .001)
        self.assertEqual([nd.name for nd in bodies(scene)], ['left', 'right'])
        self.assertEqual([tuple(nd.world_matrix().transform_point(0, 0, 0)) for nd in bodies(scene)],
                         [(1, 2, 3), (6, 2, 3)])
        self.assertAlmostEqual(self.volume(pub[2]), 24)
        self.assertEqual(len(bodies(self.scene(pub[3]))), 3)

    async def test_mesh_collection_and_consumed_operands(self):
        pub = await self.run_script('''import trimesh
a = trimesh.creation.box(extents=(2,3,4))
b = a.copy()
b.apply_translation((6,0,0))
outside = trimesh.creation.box(extents=(7,8,9))
g = trimesh.Scene()
publish_result(g,end="")
g.add_geometry(a,node_name="left")
g.add_geometry(b,node_name="right")
publish_result(g,a,sep="",end="")
b.apply_translation((3,0,0))
publish_result(g,end="")
ab = trimesh.util.concatenate([a,b])
print(len(bpy.context.scene.objects))
publish_result(g,a,b,ab,sep="",end="")
print(len(bpy.context.scene.objects))
"done"''')
        self.assertIn("add_geometry", pub[0].text)
        self.assertAlmostEqual(self.volume(pub[2]), 24)
        for idx, x in ((1, 6), (3, 9)):
            scene = self.scene(pub[idx])
            left, right = bodies(scene)
            self.assertEqual([left.name, right.name], ['left', 'right'])
            self.assertEqual(scene.measure(right).box[0][0], x-1)
        for item in pub[4:7]:
            self.assertIn("operand", item.text)
        self.assertAlmostEqual(self.volume(pub[7]), 48)
        before, after = self.output.splitlines()
        self.assertEqual(before, after)

    async def test_exact_selection_excludes_unrelated_resources(self):
        from array import array
        from modules.graphics3d.lib import micro3d as m
        scene = m.Scene(unit=.001, up='Z')
        outer = scene.add_box(name='Outer', scale=(2, 1, 3), translation=(1, 3, 5))
        chosen = scene.add_box(name='Chosen', parent=outer, translation=(1, 2, 3),
                               material=m.StandardMaterial('SelectedMat'))
        scene.add_box(name='Sibling', parent=outer)
        scene.add_box(name='Child', parent=chosen)
        other = scene.add_box(name='Other')
        image = m.Image(2, 2, 3, array('B', range(12)))
        tex = m.ImageTexture(image, name='ForeignTexture')
        scene.add_box(name='ForeignBox', parent=other, size=7, material=m.StandardMaterial('ForeignMat', base_color=tex))
        scene.names.material_short('ForeignMat')
        scene.environment = m.Environment(value=(.22, .33, .44))
        scene.exposure_compensation = 2
        scene.add_camera(m.PerspectiveCamera(), name='Studio')
        scene.add(m.Spline([(0, 0, 0), (1, 3, 2)]), name='Path')
        font = scene.fonts.face_bytes('sans', 'r')
        scene.fonts.add_bytes(font)
        path = Path(self.work, 'scene.m3d')
        path.write_bytes(m.encode_m3d(scene))
        pub = await self.run_script(f'''import bpy
with open({str(path)!r},'rb') as f:
    data = f.read()
m3d.restore(data)
s = bpy.context.scene
o = bpy.data.objects["Chosen"]
o.parent.rotation_euler = (0.25, 0.1, 0.3)
bpy.ops.object.light_add(type="POINT")
light = bpy.context.object
curve = bpy.data.objects["Path"]
print(curve.type)
publish_result(s, o, o, curve, s.camera, light, sep="", end="")
o.constraints.new(type="TRACK_TO").target = bpy.data.objects["ForeignBox"]
publish_result(s, o, light, sep="", end="")
m3d.restore(data,replace=True)
publish_result(o, s, bpy.data.objects["Chosen"], sep="", end="")
"done"''', paths=self.work+' r')
        self.assertIn('CURVE', self.output)
        self.assertEqual(len(pub), 12)
        self.assertEqual(self.binary(pub[1]), self.binary(pub[2]))
        full = self.scene(pub[0])
        self.assertIn(font, self.binary(pub[0]))
        self.assertIn(b'ForeignTexture', self.binary(pub[0]))
        self.assertEqual(full.up, 'Z')
        self.assertEqual(full.exposure_compensation, 2)
        for i in (1, 3, 4, 5, 8, 11):
            data = self.binary(pub[i])
            self.assertNotIn(font, data)
            self.assertNotIn(b'Foreign', data)
            doc = manifest(data)
            self.assertNotIn('view_exposure', doc)
            self.assertIsNone(doc['environment'])
            self.assertFalse(doc['constraints'])
            self.assertEqual(len(bodies(self.scene(pub[i]))), 1)
        part, = bodies(self.scene(pub[1]))
        self.assertIsInstance(part.parent.payload, m.Empty)
        self.assertEqual(part.material.name, 'SelectedMat')
        ref = next(n for n in bodies(full) if n.name == 'Chosen')
        for p in ((0, 0, 0), (1, 2, -3), (2, -1, 0)):
            self.assertEqual(tuple(part.world_matrix().transform_point(*p)), tuple(ref.world_matrix().transform_point(*p)))
        self.assertIsInstance(bodies(self.scene(pub[3]))[0].payload, m.Spline)
        self.assertIsInstance(bodies(self.scene(pub[4]))[0].payload, m.Camera)
        self.assertIsInstance(bodies(self.scene(pub[5]))[0].payload, m.Light)
        aimed = next(n for n in bodies(self.scene(pub[6])) if n.name == 'Chosen')
        self.assertEqual(aimed._constraint.target.name, 'ForeignBox')
        self.assertIn('constraint', pub[7].text)
        self.assertIn('restore', pub[9].text)
        self.assertIn('replaced', pub[10].text)

    async def test_edit_pending_dependency_removal_font_and_empty(self):
        from modules.graphics3d.lib import micro3d as m
        pub = await self.run_script('''import bpy
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.object.text_add()
label = bpy.context.object
label.data.body = "Selection"
bpy.ops.object.empty_add()
empty = bpy.context.object
bpy.ops.mesh.primitive_cube_add()
obj = bpy.context.object
obj.parent = empty
bpy.ops.object.mode_set(mode="EDIT")
publish_result(obj,label,bpy.context.scene,empty,sep="",end="")
print(bpy.context.mode)
bpy.ops.object.mode_set(mode="OBJECT")
publish_result(obj,end="")
mod = obj.modifiers.new(name="test", type="BOOLEAN")
mod.object = label
publish_result(obj,bpy.context.scene,sep="",end="")
obj.modifiers.remove(mod)
publish_result(obj,end="")
bpy.data.objects.remove(obj)
publish_result(obj,empty,sep="",end="")
"done"''')
        self.assertIn('EDIT', self.output)
        for i in (0, 2):
            self.assertIn('mode_set', pub[i].text)
        self.assertIsInstance(bodies(self.scene(pub[1]))[0].payload, m.Text)
        self.assertIn(b'Selection', self.binary(pub[1]))
        for i in (3, 9):
            self.assertEqual([n["name"] for n in manifest(self.binary(pub[i]))["nodes"]], ["world", "Empty"])
            self.assertFalse(bodies(self.scene(pub[i])))
        self.assertEqual(self.binary(pub[4]), self.binary(pub[7]))
        for i in (5, 6):
            self.assertIn('modifiers', pub[i].text)
        self.assertIn('deletion', pub[8].text)

    async def program(self, script):
        """Смотрим программный результат до превращения в сводку тула."""
        await self.catalog_ready()
        from modules.typhon_heavy.lib import typhon_heavy as lib
        execute = lib.run_async
        results = []

        async def watch(*args, **kwargs):
            result = await execute(*args, **kwargs)
            results.append(result)
            return result

        with patch.object(lib, 'run_async', watch):
            messages, answer = await self.call(script=script, packages='ThreeD')
        result, = results
        self.assertTrue(result.ok, self.text_of(answer)[:450])
        self.assertFalse(any(self.meta_of(m, 'forward_group') for m in messages))
        self.assertFalse(result.files_touched['read'])
        self.assertFalse(result.files_touched['written'])
        return result.value

    async def test_program_recipient_is_independent_of_publication(self):
        from modules.graphics3d.lib import micro3d as m
        data, mime, ext = await self.program("import bpy\nexit(bpy.context.scene)")
        self.assertEqual((mime, ext), ('model/x-m3d', 'm3d'))
        self.assertEqual(len(bodies(m.decode_m3d(data).scene)), 3)
        png = await self.program(_RENDER + 'rr')
        self.assertEqual(png[1:], ('image/png', 'png'))
        self.assertEqual(m.decode_image(png[0]).width, 48)
        common = _RENDER + '''import cadquery as cq
import trimesh
o = bpy.data.objects["Cube"]
p = cq.Workplane("XY").box(1,2,3)
g = cq.Assembly(name="group")
g.add(p,name="member")
a = trimesh.creation.box(extents=(4,2,3))
group = trimesh.Scene([a])
values = [(s,rr), {"cad":[p,p.val(),g]}, [o,a,group]]
'''
        for last in ('exit(values)', 'values'):
            pair, cad, meshes = await self.program(common + last)
            self.assertEqual(pair[1], png)
            cases = [pair[0], *cad['cad'], *meshes]
            for data, mime, ext in cases:
                self.assertEqual((mime, ext), ('model/x-m3d', 'm3d'))
                self.assertGreaterEqual(len(bodies(m.decode_m3d(data).scene)), 1)
            self.assertEqual(cases[1], cases[2])
            self.assertEqual(cases[5], cases[6])

    async def test_text_containers_and_fake_tuple(self):
        pub = await self.run_script('''import bpy
scene = bpy.context.scene
print([scene],str(scene),f"{scene}")
publish_result((b"hello","model/x-m3d","m3d"),[scene],sep="|")
"done"''')
        self.assertTrue(self.local and pub)
        self.assertTrue(all(not isinstance(c, BinaryChunk) for c in [*pub, *self.local]))
        self.assertIn('hello', ''.join(c.text for c in pub))

    async def test_describe_package_includes_the_boundaries_in_each_view(self):
        await self.catalog_ready()
        for mask, detail in (('cq', 'selection.findSolid()'), ('bpy', 'Render Result'), ('trimesh', 'mesh.copy()')):
            for kind in ('view', 'edit'):
                section = mask+'_'+kind
                _, answer = await self.call('describe_package', package='ThreeD', section=section)
                text = self.text_of(answer)
                for phrase in ('publish_result(', 'M3D', detail):
                    self.assertIn(phrase, text, (section, text[:220]))
                self.assertNotIn('TYPHON_RETURNABLE', text)

    async def test_shared_masks_native_coordinates_and_explicit_exchanges(self):
        path = str(Path(self.work, 'triangle.glb'))
        pub = await self.run_script(f'''import trimesh as tm
a = tm.Trimesh(vertices=[[0,0,0],[1,0,0],[0,2,0]], faces=[[0,1,2]])
b = a.copy()
group = tm.Scene()
group.add_geometry(a,node_name="First")
group.add_geometry(b,node_name="Second")
b.apply_translation((7,0,1))
mat = bpy.data.materials.new("Shared")
for name in ("First","Second"):
    bpy.data.objects[name].active_material = mat
publish_result(group,a,sep="",end="")
a.apply_scale([3,4,1])
print(a.vertices)
publish_result(group,end="")
a.export({path!r})
publish_result(a.export(file_type="glb"),end="")
bpy.data.objects.remove(bpy.data.objects["Second"])
publish_result(group,b,a,sep="",end="")
"done"''', paths=self.work+' rw')
        self.assertIn("3.0", self.output)
        self.assertIn("8.0", self.output)
        for i, size in ((0, (1, 2)), (2, (3, 8))):
            scene = self.scene(pub[i])
            first, second = bodies(scene)
            self.assertEqual((first.name, second.name), ('First', 'Second'))
            self.assertEqual(first.material.name, 'Shared')
            self.assertIs(first.material, second.material)
            for obj, offset, dims in ((first, (0, 0, 0), size), (second, (7, 0, 1), (1, 2))):
                points = obj.payload.positions
                self.assertEqual(obj.payload.face_count, 1)
                vertices = [tuple(obj.world_matrix().transform_point(*points[j:j+3])) for j in (0, 3, 6)]
                x, y, z = offset
                self.assertEqual(vertices, [(x, y, z), (x+dims[0], y, z), (x, y+dims[1], z)])
        self.assertEqual(self.binary(pub[3])[:4], b'glTF')
        from modules.graphics3d.lib import micro3d as m
        for data in (self.binary(pub[3]), Path(path).read_bytes()):
            loaded = m.decode_gltf(data).scene
            obj, = bodies(loaded)
            self.assertEqual(obj.payload.triangle_count, 1)
        for i in (4, 5):
            self.assertIn('deletion', pub[i].text)
        self.assertEqual(bodies(self.scene(pub[6]))[0].name, 'First')

    async def test_boolean_consumes_two_operands_without_revival(self):
        pub = await self.run_script('''import trimesh as tm
a = tm.creation.box(extents=[4,4,4])
b = tm.creation.box(extents=[2,2,2])
b.apply_translation([2,0,0])
publish_result(a,b,sep="",end="")
c = tm.boolean.union([a,b])
print(len(bpy.context.scene.objects))
publish_result(c,a,b,c,sep="",end="")
print(len(bpy.context.scene.objects))
c.apply_translation([1,0,0])
publish_result(c,end="")
"done"''')
        self.assertEqual(self.output, '1\n1\n')
        for i, v in ((0, 64), (1, 8), (2, 68), (5, 68), (6, 68)):
            self.assertAlmostEqual(self.volume(pub[i]), v)
        for i in (3, 4):
            self.assertIn('operand', pub[i].text)
        self.assertEqual(self.binary(pub[2]), self.binary(pub[5]))
        self.assertNotEqual(self.binary(pub[5]), self.binary(pub[6]))

    async def test_names_are_not_frame_identity(self):
        from modules.graphics3d.lib import micro3d as m
        path = Path(self.work, 'Render Result')
        script = _RENDER + f'''rr.save_render({str(path)!r})
bpy.ops.wm.read_factory_settings(use_empty=False)
other = bpy.data.images.load({str(path)!r})
print(other.name)
publish_result(other,end="")
''' + _RENDER + '''publish_result(other,rr,sep="",end="")
"done"'''
        pub = await self.run_script(script, paths=self.work+' rw')
        self.assertIn('Render Result', self.output)
        for i in (0, 1):
            self.assertIn('argument 1, Image', pub[i].text)
        self.assertEqual(m.decode_image(self.binary(pub[2])).width, 48)
        self.assertEqual(path.read_bytes(), self.binary(pub[2]))

    async def test_repeated_frame_uses_last_pixels_even_after_material_edits(self):
        from modules.graphics3d.lib import micro3d as m
        pub = await self.run_script('''import bpy
cube = bpy.data.objects["Cube"]
mat = bpy.data.materials.new("Paint")
cube.active_material = mat
mat.diffuse_color = (1,0,0,1)
''' + _RENDER + '''publish_result(rr,end="")
mat.diffuse_color = (0,0,1,1)
publish_result(rr,end="")
bpy.ops.render.render()
publish_result(rr,end="")
"done"''')
        self.assertEqual(self.binary(pub[0]), self.binary(pub[1]))
        pixels = [m.decode_image(self.binary(p)) for p in (pub[0], pub[2])]
        for image in pixels:
            self.assertEqual(image.channels, 4)
            self.assertEqual(min(image.data[3::4]), 0)
            self.assertGreater(max(image.data[3::4]), 0)
        red, blue = pixels
        self.assertGreater(sum(red.data[0::4]), sum(red.data[2::4]))
        self.assertGreater(sum(blue.data[2::4]), sum(blue.data[0::4]))

    async def test_light_links_and_embedded_font_dependencies(self):
        from modules.graphics3d.lib import micro3d as m
        scene = m.Scene()
        box = scene.add_box(name='Receiver')
        scene.add(m.PointLight(include=[box]), name='Linked')
        font = scene.fonts.face_bytes('sans', 'r')
        extra = scene.fonts.face_bytes('serif', 'r')
        family = scene.fonts.add_bytes(font)
        scene.fonts.add_bytes(extra)
        scene.add(m.Text('A', family=family, fonts=scene.fonts), name='Title')
        path = Path(self.work, 'lights.m3d')
        path.write_bytes(m.encode_m3d(scene))
        pub = await self.run_script(f'''import bpy
m3d.load({str(path)!r}, replace=True)
s = bpy.context.scene
publish_result(s, bpy.data.objects["Linked"], bpy.data.objects["Title"], s, sep="", end="")
"done"''', paths=self.work+' r')
        self.assertEqual(self.binary(pub[0]), self.binary(pub[3]))
        receiver, linked, title = bodies(self.scene(pub[0]))
        self.assertEqual(list(linked.payload.include), [receiver.id])
        self.assertIn("reference", pub[1].text)
        self.assertIn(font, self.binary(pub[2]))
        self.assertIn(extra, self.binary(pub[0]))
        self.assertNotIn(extra, self.binary(pub[2]))
        self.assertEqual(bodies(self.scene(pub[2]))[0].payload.family, title.payload.family)

    async def test_control_history_survives_success_and_refusal(self):
        script = '''import cadquery as cq
p = cq.Workplane("XY").box(5,6,7)
s = bpy.context.scene
bpy.ops.object.camera_add(location=(0,0,20))
cam = bpy.context.object
s.camera = cam
bpy.ops.object.light_add(type="AREA",location=(0,1,16))
light = bpy.context.object
light.constraints.new(type="TRACK_TO").target = cam
s.view_settings.auto_exposure = False
s.view_settings.exposure = 0.5
world = bpy.data.worlds.new("Stage")
s.world = world
world.use_nodes = True
bg = world.node_tree.nodes["Background"]
bg.inputs[0].default_value = (.25,.1,.08,1)
m3d.set_postprocess([dict(effect="saturation",s=.5)])
def state():
    print([x.name for x in s.objects], [x.name for x in bpy.context.selected_objects],
        bpy.context.object.name, s.camera.name, bpy.context.mode, p.history())
state()
m3d.report()
# observe
state()
print(m3d.report())
q = p.faces(">Z").workplane().hole(1)
bpy.ops.mesh.primitive_cube_add()
print(bpy.context.object.name, q.val().isValid(), q.val().Volume())
publish_result(s, q, sep="", end="")
"done"'''
        control = await self.run_script(script)
        expected = [self.binary(c) for c in control]
        text = self.output
        result = await self.run_script(script.replace('# observe', 'publish_result(s, light, s, sep="", end="")'))
        self.assertEqual(self.output, text)
        self.assertEqual(self.binary(result[0]), self.binary(result[2]))
        self.assertIn('constraint', result[1].text)
        self.assertEqual([self.binary(c) for c in result[3:]], expected)
        restored = self.scene(result[0])
        self.assertEqual(restored.unit, .001)
        self.assertEqual(restored.up, 'Y')
        self.assertIsNotNone(restored.environment)
        self.assertFalse(restored.auto_exposure)
        self.assertEqual(restored.exposure_compensation, .5)
        self.assertEqual(len(restored.postprocess), 1)
        self.assertEqual(restored.active_camera().name, 'Camera')

    async def test_limits_abort_before_publication(self):
        await self.catalog_ready()
        limits = self.module_state.SETTINGS.limits
        cases = [('serotonin', 90000, '''import bpy
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_grid_add(x_subdivisions=65,y_subdivisions=65)
print("prepared")
publish_result(bpy.context.scene)
'''), ('cortisol_cap_bytes', 230000, _RENDER + 'print("prepared")\npublish_result(rr)')]
        for attr, cap, code in cases:
            with self.subTest(attr=attr), patch.object(limits, attr, cap):
                msgs, answer = await self.call(script=code, packages='ThreeD')
                self.assertIn('prepared', self.local_text(msgs), self.text_of(answer)[:250])
                self.assertIs(self.meta_of(answer, 'typhon_heavy.stopped_by_guard'), True, self.text_of(answer)[:250])
                self.assertFalse(any(isinstance(c, BinaryChunk) for msg in msgs for c in msg.chunks))
        pub = await self.run_script('import bpy\npublish_result(bpy.context.scene,end="")\n"done"')
        self.assertEqual(len(bodies(self.scene(pub[0]))), 3)

    async def test_cancel_after_first_fragment_does_not_publish_a_broken_scene(self):
        import asyncio
        from array import array
        from modules.graphics3d.lib import micro3d as m
        from modules.typhon_heavy.lib import typhon_heavy as lib
        from modules.typhon_heavy.output import OutputReceiver

        await self.catalog_ready()
        scene = m.Scene()
        pixels = m.Image(1024, 768, 3, array('B', range(256)) * (1024*768*3 // 256))
        scene.add_box(name='PREVIOUS', material=m.StandardMaterial('Chart', base_color=m.ImageTexture(pixels)))
        path = Path(self.work, 'source.m3d')
        path.write_bytes(m.encode_m3d(scene))
        script = f'''import bpy
m3d.load({str(path)!r}, replace=True)
print("prepared")
publish_result(bpy.context.scene, end="")
'''
        execute, receive = lib.run_async, OutputReceiver.receive
        running = None
        received = []

        async def watch(*args, **kwargs):
            nonlocal running
            running = asyncio.create_task(execute(*args, **kwargs))
            return await running

        def interrupt(receiver, *args):
            result = receive(receiver, *args)
            if args[0] == 'piece' and not args[-1] and receiver.publish and not received:
                received.append((receiver.expected, receiver.pending.tell()))
                running.cancel()
            return result

        with patch.object(lib, 'run_async', watch), patch.object(OutputReceiver, 'receive', interrupt):
            messages, _ = await self.call(script=script, packages='ThreeD', paths=self.work+' r')
        (size, partial), = received
        self.assertTrue(0 < partial < size)
        self.assertTrue(running.cancelled())
        self.assertFalse(any(isinstance(c, BinaryChunk) for item in messages for c in item.chunks))
        pub = await self.run_script('import bpy\npublish_result(bpy.context.scene, end="")\n"done"')
        self.assertNotIn(b'PREVIOUS', self.binary(pub[0]))
        self.assertIn('Cube', [n.name for n in bodies(self.scene(pub[0]))])

    async def test_compositor_restores_in_a_fresh_worker_and_explicit_hdr_still_works(self):
        from modules.graphics3d.lib import micro3d as m
        folder = Path(self.work)
        linear = _RENDER.replace('s.render.engine = "BLENDER_WORKBENCH"',
                                 's.render.engine = "CYCLES"\ns.cycles.samples = 2')
        pub = await self.run_script(linear + f'''
rr.save_render({str(folder/"frame.exr")!r})
rr.save_render({str(folder/"frame.hdr")!r})
s.use_nodes = True
comp = s.node_tree
ex = comp.nodes.new("CompositorNodeExposure")
ex.inputs["Exposure"].default_value = 1.0
comp.links.new(comp.nodes["Render Layers"].outputs[0], ex.inputs["Image"])
comp.links.new(ex.outputs[0], comp.nodes["Composite"].inputs["Image"])
publish_result(s, bpy.data.objects["Cube"], sep="", end="")
ex.inputs["Exposure"].default_value = 2.0
publish_result(s, end="")
"done"''', paths=self.work+' w')
        self.assertAlmostEqual(self.scene(pub[0]).postprocess[0].persist_args()['in_white'], .5)
        self.assertFalse(self.scene(pub[1]).postprocess)
        self.assertAlmostEqual(self.scene(pub[2]).postprocess[0].persist_args()['in_white'], .25)
        exr, hdr = (m.decode_image((folder / file).read_bytes()) for file in ('frame.exr', 'frame.hdr'))
        for picture, channels in ((exr, 4), (hdr, 3)):
            self.assertEqual((picture.width, picture.height, picture.channels), (48, 32, channels))
            self.assertEqual((picture.colorspace, picture.data.typecode), ('linear', 'f'))
        self.assertIn(0, exr.data[3::4])
        self.assertGreater(max(hdr.data), 0)
        self.assertLess(max(abs(a - b) for c in range(3)
                            for a, b in zip(exr.data[c::4], hdr.data[c::3])), .01 * max(hdr.data))
        path = folder / 'again.m3d'
        path.write_bytes(self.binary(pub[0]))
        replay = await self.run_script(f'''import bpy
with open({str(path)!r},'rb') as f:
    m3d.restore(f.read(),replace=True)
publish_result(bpy.context.scene,end="")
"done"''', paths=self.work+' r')
        self.assertAlmostEqual(self.scene(replay[0]).postprocess[0].persist_args()['in_white'], .5)

    async def test_empty_subgroups_and_reused_mesh_aliases(self):
        pub = await self.run_script('''import cadquery as cq
import trimesh as tm
g = cq.Assembly()
inner = cq.Assembly()
g.add(inner)
publish_result(g,end="")
p = cq.Workplane("XY").box(1,2,3)
inner.add(p)
publish_result(g,end="")
a = tm.creation.box()
group = tm.Scene()
group.add_geometry(a,node_name="one")
group.add_geometry(a,node_name="two")
publish_result(group,a,sep="",end="")
"done"''')
        self.assertIn("empty groups", pub[0].text)
        self.assertAlmostEqual(self.volume(pub[1]), 6)
        self.assertIn("copy", pub[2].text)
        self.assertAlmostEqual(self.volume(pub[3]), 1)
