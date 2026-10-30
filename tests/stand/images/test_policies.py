# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дополнения модуля к политикам инференса и сжатия (арх §6; навык content-modules §7): файлы разбираются, каждый
эффектор, названный в них, зарегистрирован, каждое дерево утверждений разбирается движком. Потребителей (модуль
сжатия) в системе пока нет — стенд проверяет то, что от модуля зависит: имена и деревья.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import tomllib

from tests.stand.images._support import ImagesStandCase, module_set

class PoliciesStand(ImagesStandCase):
    def load(self, *parts):
        with open(os.path.join(module_set(), 'images', *parts), 'rb') as stream:
            return tomllib.load(stream)

    def known(self, name):
        return self.kernel.multimodal.kernel_get_effector_atomic(name) is not None

    def parses(self, tree):
        self.kernel.rules.kernel_parse_assertion_tree_non_atomic(tree, format='structure', strict=True)

    async def test_inference_rules_name_registered_effectors(self):
        """Формат инференса (ТЗ 2.2г) и цепочка правил арх §6 (v26.150): `when` — дерево движка, `action` — строка
        или таблица; восемь правил по порядку."""
        rules = self.load('.inference_politics', 'images.toml')['conversion']
        self.assertEqual(len(rules), 8)
        self.assertEqual([rule['action'] if isinstance(rule['action'], str) else rule['action'].get('effector') or
                          rule['action']['target'] for rule in rules],
                         ['pass_through_as_text', 'stub', 'image/bgra8', 'processor_image_storyboard', 'text/plain',
                          'image/bgra8', 'processor_image_fit', 'encoder_image_png'])
        for rule in rules:
            self.parses(rule['when'])
        for rule in rules:
            if isinstance(rule['action'], dict) and rule['action']['kind'] == 'convert_direct':
                self.assertTrue(self.known(rule['action']['effector']), rule['action'])

    def tree(self, rule):
        return self.kernel.rules.kernel_parse_assertion_tree_non_atomic(rule['when'], format='structure', strict=True)

    async def decoded(self, chunk, name):
        return await self.effector(f'decoder_image_{name}').invoke_async(chunk)

    async def test_chain_walks_an_encoded_animation_to_a_still_png(self):
        """Худший случай — четыре прогона (арх §6): закодированная анимация → сырьё → раскадровка → доводчик → png.
        Здесь — какие правила срабатывают на каждом состоянии чанка (первое подходящее по порядку)."""
        rules = self.load('.inference_politics', 'images.toml')['conversion']
        trees = [self.tree(rule) for rule in rules]
        check = self.kernel.rules.kernel_check_assertion_tree_async
        model = {'modalities': ['text', 'image'], 'limits': {'image': {'max_side': 40}}}

        async def first(chunk, hint):
            for number, tree in enumerate(trees):
                if await check(tree, {'chunk': chunk, 'type': hint, 'model': model}) is True:
                    return number
            return None
        frames = [self.lib.make_frame(80, 60, 'bgra8', bytes((index * 50, 0, 0, 255)) * 4800, duration_ms=100)
                  for index in range(3)]
        gif = self.chunk(self.lib.encode_gif(self.lib.build_animation(frames)), 'image/gif', 'gif')
        self.assertEqual(await first(gif, 'image/gif'), 2, 'закодированная анимация — в сырьё')
        raw_animation = await self.decoded(gif, 'gif')
        self.assertEqual(await first(raw_animation, raw_animation.type_hint), 3, 'анимация в сырье — раскадровка')
        still = await self.decoded(self.png(80, 60), 'png')
        self.assertEqual(await first(still, still.type_hint), 6, 'сырьё не в пределах — доводчик')
        small = await self.decoded(self.png(30, 20), 'png')
        self.assertEqual(await first(small, small.type_hint), 7, 'сырьё в пределах — png')
        self.assertEqual(await first(self.png(80, 60), 'image/png'), 5, 'png не в пределах — в сырьё')
        self.assertIsNone(await first(self.png(30, 20), 'image/png'), 'png в пределах — стоковый финал')
        blind = {'modalities': ['text'], 'limits': {}}
        self.assertIs(await check(trees[4], {'chunk': self.png(), 'type': 'image/png', 'model': blind}), True)

    async def test_within_model_limits_counts_raw_weight(self):
        """Утверждение над словарём политики (арх §11): у сырья байты — вес сырья, у закодированного — размер файла;
        пусто — умолчания `[limits_image]`."""
        check = self.kernel.rules.kernel_check_assertion_tree_async
        tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(
            {'assert': 'image.within_model_limits'}, format='structure', strict=True)
        raw_chunk = await self.decoded(self.png(100, 50), 'png')
        weight = 100 * 50 * self.lib.bytes_per_pixel(self.raw.info(raw_chunk)['pixel_format'])
        within = lambda limits: check(tree, {'chunk': raw_chunk, 'model': {'limits': {'image': limits}}})
        self.assertIs(await within({'max_bytes': weight}), True)
        self.assertIsNot(await within({'max_bytes': weight - 1}), True)
        self.assertIsNot(await within({'max_side': 99}), True)
        self.assertIs(await check(tree, {'chunk': raw_chunk, 'model': {}}), True, 'умолчания модуля')
        png = self.png(100, 50)
        self.assertIsNot(await check(tree, {'chunk': png, 'model': {'limits': {'image': {'max_bytes': png.size - 1}}}}),
                         True)

    async def test_compress_contributions_name_registered_effectors_and_trees(self):
        """Цепочки действий (арх §6 «.compress», v26.150): в каждой фазе декоды (300) → операция (200) → кодирование
        (100)."""
        contributions = self.load('.compress', 'images.compress.toml')['contributions']
        for phase, operation, kind in ((1, 'processor_image_fit', 'REPLACE_EACH'),
                                       (2, 'processor_image_collage', 'MERGE_TO_ONE')):
            actions = [item['action'] for item in contributions if item['phase'] == phase]
            by_priority = {}
            for action in actions:
                by_priority.setdefault(action['priority'], []).append(action)
            self.assertEqual(sorted(by_priority), [100.0, 200.0, 300.0])
            self.assertTrue(all(action['effector'].startswith('decoder_image_') for action in by_priority[300.0]))
            self.assertEqual([(action['effector'], action['kind']) for action in by_priority[200.0]],
                             [(operation, kind)])
            self.assertEqual({action['effector'] for action in by_priority[100.0]},
                             {'encoder_image_png', 'encoder_image_apng'})
        for item in contributions:
            action = item['action']
            self.assertTrue(self.known(action['effector']), action['effector'])
            self.assertNotIn('meta', action, 'параметры эффектора — в поле parameters действия (v26.113)')
            accepted = {field.name for field in self.effector(action['effector']).parameters.fields}
            self.assertLessEqual(set(action.get('parameters', {})), accepted, 'ключи — по паспорту эффектора')
            self.parses(action['chunk_assertion'])
            self.assertTrue(action['batch_limits'], 'хотя бы один триплет пачки')
            for limit in action['batch_limits']:
                self.assertTrue(self.known(limit['analyzer']), limit['analyzer'])
                self.parses(limit['overflow_assertion'])
