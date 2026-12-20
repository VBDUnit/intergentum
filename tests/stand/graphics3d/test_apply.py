# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Правка сцены и диагностика на стенде (ТЗ захода 2 v2 §2.1): `processor_model_apply` — шаги по коротким именам
граней, отчёт с дельтой граней и находками смысла операций, касания изменённых тел, новая версия; отказ шага по вине
входа — словами масок с номером шага, версия не пишется; `analyzer_model_check` — меры тел, касания, проверка.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib

from kernel.multimodal import EffectorInputError
from tests._support.waiting import within
from tests.stand.graphics3d._support import MODULE, Graphics3dStandCase

REPORT_KEY = 'graphics3d.report'


class ApplyStand(Graphics3dStandCase):
    def two_boxes(self):
        """Сцена масок: куб `box` 2×2×2 на полу и куб `lid` 1×1×1 стоит на нём (касание гранью)."""
        masks = importlib.import_module(f'modules.{MODULE}.lib.micro3d_masks')
        scene = self.m3d.Scene()
        masks.container(scene)
        masks.set_units(scene, 'bpy')
        masks.blender.create_object(scene, 'CUBE', name='box', size=2, location=(0, 0, 1))
        masks.blender.create_object(scene, 'CUBE', name='lid', size=1, location=(0, 0, 2.5))
        return self.chunk(self.m3d.encode_m3d(scene), 'model/x-m3d', 'm3d')

    async def apply(self, chunk, *steps):
        return await within(self.effector('processor_model_apply').invoke_async(chunk, {'steps': list(steps)}),
                            300)

    def report(self, chunk):
        found, value = chunk.meta.find_visible(REPORT_KEY)
        self.assertTrue(found, 'отчёт действия — в мете результата')
        return value['text']

    async def test_extrude_by_face_name_reports_and_writes_a_new_version(self):
        source = self.two_boxes()
        made = await self.apply(source, {'op': 'extrude', 'object': 'box', 'faces': ['1'], 'amount': 0.5})
        self.assertEqual(made.type_hint, 'model/x-m3d')
        text = self.report(made)
        self.assertIn('collapsed to an editable mesh', text, text)
        self.assertIn('contacts of the changed objects', text, text)
        scene = await self.decoded(made)
        box = next(node for node in scene.iter_nodes() if node.name == 'box')
        self.assertGreater(scene.measure(box).volume, 8.0, 'выдавливание прибавило объём')
        self.assertEqual(bytes(await source.read_all_async())[:4], bytes(await source.read_all_async())[:4])

    async def test_difference_of_touching_bodies_is_a_finding_not_a_silence(self):
        made = await self.apply(self.two_boxes(), {'op': 'boolean', 'object': 'box', 'target': 'lid',
                                                   'operation': 'DIFFERENCE'})
        text = self.report(made)
        self.assertIn('TOUCH_ONLY', text, text)
        self.assertIn('nothing was cut', text, text)
        self.assertNotIn('None', text, 'события смысла — словами либы, не «None»')

    async def test_a_big_report_is_shortened_with_volumes_and_its_end(self):
        """Решение владельца 13.11: строк о гранях больше порога — грани сводкой по объекту, объём изменённых тел
        «было → стало», последние строки полного отчёта; меньше порога — отчёт целиком."""
        steps = [{'op': 'create', 'type': 'CYLINDER', 'name': 'hole', 'location': [0, 0, 1],
                  'params': {'radius': 0.4, 'depth': 4, 'vertices': 16}},
                 {'op': 'boolean', 'object': 'box', 'target': 'hole', 'operation': 'DIFFERENCE'}]
        made = await within(self.effector('processor_model_apply').invoke_async(
            self.two_boxes(), {'steps': steps, 'compact_faces': 5, 'compact_tail': 4}), 300)
        text = self.report(made)
        self.assertIn('the report is shortened', text)
        self.assertRegex(text, r'volume, scene units³: box 8 → 7\.0\d+')
        self.assertIn('  faces: + ', text)
        self.assertIn('the last 4 lines of the full report:', text)
        face_lines = [line for line in text.splitlines() if line.lstrip().startswith(('+ ', '~ ', '− ', '÷ '))]
        self.assertLessEqual(len(face_lines), 4, 'отдельные строки граней — только в конце полного отчёта')
        whole = self.report(await within(self.effector('processor_model_apply').invoke_async(
            self.two_boxes(), {'steps': steps, 'compact_faces': 0}), 300))
        self.assertNotIn('shortened', whole)
        self.assertGreater(len(whole.splitlines()), len(text.splitlines()))

    async def test_open_surface_is_present_and_volume_is_unavailable(self):
        made = await within(self.effector('processor_model_apply').invoke_async(self.two_boxes(), {
            'steps': [{'op': 'create', 'type': 'GRID', 'name': 'cloth', 'params': {'size': 3}}],
            'compact_faces': 1}), 300)
        report = self.report(made)
        self.assertRegex(report, r'cloth absent → unavailable \(\d+ open edges, 0 non-manifold edges\)')
        self.assertNotIn('lines of the full report:', report)
        self.assertIn('get_object_info', report)

    async def test_a_bad_step_is_an_input_refusal_with_its_number(self):
        source = self.two_boxes()
        cases = (({'op': 'extrude', 'object': 'box', 'faces': ['ZZ'], 'amount': 1}, 'step 1 (extrude)'),
                 ({'op': 'spin', 'object': 'box'}, 'op is one of'),
                 ({'op': 'boolean', 'object': 'box', 'target': 'ghost', 'operation': 'UNION'}, "no object named 'ghost'"))
        for step, words in cases:
            with self.subTest(step=step):
                with self.assertRaises(EffectorInputError) as caught:
                    await self.apply(source, step)
                self.assertIn(words, caught.exception.text)
        self.assert_no_warnings(self.kernel)

    async def test_batch_has_one_budget_including_load_and_publication(self):
        masks = importlib.import_module(f'modules.{MODULE}.lib.micro3d_masks')
        m = self.m3d
        scene = m.Scene()
        container = masks.container(scene)
        masks.set_units(scene, 'bpy')
        steps = []
        for i in range(4):
            for x, label in ((0, 'main'), (3, 'peer')):
                profile = m.SketchFeature('outline', entities=m.rect(x, 15 * i, 8, 7))
                part = m.CADBody(stack=[profile, m.Extrude(5, name='stock')])
                scene.add_body(part, name=f'{label}{i}', parent=container)
            steps.append(dict(op='boolean', object=f'main{i}', target=f'peer{i}', operation='UNION', as_mesh=False))
        data = m.encode_m3d(scene)
        source = self.chunk(data, 'model/x-m3d', 'm3d')

        async def run(batch, multiplier):
            args = dict(steps=batch, multiplier=multiplier)
            result = await within(self.effector('processor_model_apply').invoke_async(source, args), 300)
            return {n.name for n in (await self.decoded(result)).iter_nodes()}

        for step in steps:
            self.assertNotIn(step['target'], await run([step], 0.004))
        with self.assertRaises(EffectorInputError) as caught:
            await run(steps, 0.004)
        self.assertIn('effort exhausted', caught.exception.text)
        self.assertEqual(bytes(await source.read_all_async()), data)
        names = await run(steps, 1.0)
        for step in steps:
            self.assertIn(step['object'], names)
            self.assertNotIn(step['target'], names)
        self.assert_no_warnings(self.kernel)

    async def test_delete_keeps_the_scene_readable(self):
        made = await self.apply(self.two_boxes(), {'op': 'delete', 'object': 'lid'})
        names = {node.name for node in (await self.decoded(made)).iter_nodes()}
        self.assertNotIn('lid', names)
        self.assertIn('box', names)

    async def test_check_tells_who_touches_whom(self):
        answer = await within(self.effector('analyzer_model_check').invoke_async(self.two_boxes()), 300)
        self.assertEqual((answer['bodies'], answer['contacts']), (2, 1), answer['text'])
        self.assertIn('touches', answer['text'])
        self.assertIn('by face', answer['text'])
        self.assertIn('volume 8', answer['text'])
        only = await within(self.effector('analyzer_model_check').invoke_async(self.two_boxes(), {'object': 'lid'}),
                            300)
        self.assertEqual(only['bodies'], 1)

    async def test_measures_of_the_scene_and_one_body(self):
        answer = await within(self.effector('analyzer_model_measure').invoke_async(self.two_boxes()), 300)
        self.assertEqual((answer['bodies'], answer['triangles'], answer['vertices'], answer['faces']), (2, 24, 16, 12))
        self.assertAlmostEqual(answer['volume'], 9.0)
        self.assertAlmostEqual(answer['height'], 3.0)
        self.assertTrue(answer['closed'])
        only = await within(self.effector('analyzer_model_measure').invoke_async(self.two_boxes(), {'object': 'lid'}),
                            300)
        self.assertEqual((only['bodies'], only['volume']), (1, 1.0))

    async def test_no_partial_volume_when_the_scene_contains_an_open_surface(self):
        masks = importlib.import_module(f'modules.{MODULE}.lib.micro3d_masks')
        scene = self.m3d.Scene()
        masks.container(scene)
        masks.set_units(scene, 'bpy')
        masks.blender.create_object(scene, 'CUBE', name='block', size=2)
        masks.blender.create_object(scene, 'PLANE', name='sheet', size=2)
        chunk = self.chunk(self.m3d.encode_m3d(scene), 'model/x-m3d', 'm3d')
        report = await within(self.effector('analyzer_model_measure').invoke_async(chunk), 300)
        self.assertFalse(report['volume_available'])
        self.assertIsNone(report['volume'])
        self.assertEqual(report['measured_by_mesh'], 2)
        self.assertEqual(report['cad_bodies'], 0)
        self.assertAlmostEqual(report['area'], 28)
        one = await within(self.effector('analyzer_model_measure').invoke_async(chunk, {'object': 'block'}), 300)
        self.assertTrue(one['volume_available'])
        self.assertEqual(one['volume'], 8)

    async def test_measure_and_check_clean_assertions(self):
        from kernel.rules import CheckContext

        async def check(spec, argument):
            tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(spec, format='structure', strict=True)
            self.assertFalse(tree.is_sync_allowed, 'сцена считается в пуле — только асинхронно')
            return await within(tree.check_async(argument, CheckContext(reason_depth=-1, language='en')), 300)

        scene = self.two_boxes()
        spec = {'assert': 'scene.measure', 'name': 'triangles', 'inner': {'assert': 'num.in_range', 'min': 1,
                                                                          'max': 100}}
        self.assertIs(await check(spec, scene), True)
        spec['inner'] = {'assert': 'num.in_range', 'min': 1, 'max': 10}
        self.assertIsNot(await check(spec, scene), True)
        self.assertIs(await check({'assert': 'scene.check_clean', 'kinds': ['INSIDE_OUT']}, scene), True)
        self.assertIs(await check({'assert': 'scene.check_clean'}, scene), True)
