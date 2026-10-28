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
        """Формат инференса (ТЗ 2.2г): `when` — дерево движка, `action` — строка или таблица."""
        rules = self.load('.inference_politics', 'images.toml')['conversion']
        self.assertEqual(rules[0]['action'], 'pass_through_as_text')         # вектор — раньше общих правил
        for rule in rules:
            self.parses(rule['when'])
        named = [rule['action']['effector'] for rule in rules
                 if isinstance(rule['action'], dict) and rule['action']['kind'] == 'convert_direct']
        self.assertEqual(named, ['processor_image_storyboard', 'encoder_image_png', 'processor_image_fit'])
        for name in named:
            self.assertTrue(self.known(name), name)

    async def test_inference_parser_accepts_the_file(self):
        """Тем же разборщиком, что инференс при старте: старый псевдосинтаксис он отвергал (`RuleError`)."""
        rules = __import__('modules.inference.conversion.rules', fromlist=['parse_addition'])
        parsed = rules.parse_addition(self.kernel.rules, self.load('.inference_politics', 'images.toml'), 'images')
        self.assertEqual(len(parsed), 6)

    async def test_animation_goes_to_the_storyboard_before_fitting(self):
        """Письмо головной 28.10: анимация (кадров больше одного) — правилом в раскадровку, раньше сырья и доводки;
        неподвижная картинка правило проходит мимо."""
        rules = self.load('.inference_politics', 'images.toml')['conversion']
        (index,) = [number for number, rule in enumerate(rules)
                    if isinstance(rule['action'], dict) and rule['action'].get('effector') == 'processor_image_storyboard']
        self.assertLess(index, len(rules) - 3, 'раньше сырья, слепой и зрячей модели')
        tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(rules[index]['when'], format='structure',
                                                                         strict=True)
        frames = [self.lib.make_frame(20, 10, 'bgra8', bytes((index * 50, 0, 0, 255)) * 200, duration_ms=100)
                  for index in range(3)]
        gif = self.chunk(self.lib.encode_gif(self.lib.build_animation(frames)), 'image/gif', 'gif')
        model = {'modalities': ['text', 'image'], 'limits': {}}
        check = self.kernel.rules.kernel_check_assertion_tree_async
        self.assertIs(await check(tree, {'chunk': gif, 'type': 'image/gif', 'model': model}), True)
        self.assertIsNot(await check(tree, {'chunk': self.png(), 'type': 'image/png', 'model': model}), True)

    async def test_compress_contributions_name_registered_effectors_and_trees(self):
        contributions = self.load('.compress', 'images.compress.toml')['contributions']
        self.assertEqual([item['phase'] for item in contributions], [1, 2])
        for item in contributions:
            action = item['action']
            self.assertTrue(self.known(action['effector']), action['effector'])
            self.assertNotIn('meta', action, 'параметры эффектора — в поле parameters действия (v26.113)')
            accepted = {field.name for field in self.effector(action['effector']).parameters.fields}
            self.assertLessEqual(set(action['parameters']), accepted, 'ключи — по паспорту эффектора')
            self.parses(action['chunk_assertion'])
            for limit in action['batch_limits']:
                self.assertTrue(self.known(limit['analyzer']), limit['analyzer'])
                self.parses(limit['overflow_assertion'])
