# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дополнения модуля к политикам инференса и сжатия (арх §6; навык content-modules §7): файлы разбираются, каждый
эффектор, названный в них, зарегистрирован, каждое дерево утверждений разбирается движком. Потребителей (модуль
сжатия) в системе пока нет — стенд проверяет то, что от модуля зависит: имена и деревья.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import re
import tomllib

from tests.stand.images._support import ImagesStandCase, module_set

#: Имя эффектора внутри действия политики инференса: `convert_direct(<имя>, …)`.
DIRECT = re.compile(r'convert_direct\(\s*([a-z0-9_]+)')


class PoliciesStand(ImagesStandCase):
    def load(self, *parts):
        with open(os.path.join(module_set(), 'images', *parts), 'rb') as stream:
            return tomllib.load(stream)

    def known(self, name):
        return self.kernel.multimodal.kernel_get_effector_atomic(name) is not None

    def parses(self, tree):
        self.kernel.rules.kernel_parse_assertion_tree_non_atomic(tree, format='structure', strict=True)

    async def test_inference_rules_name_registered_effectors(self):
        rules = self.load('.inference_politics', 'images.toml')['conversion']
        self.assertEqual(rules[0]['action'], 'pass_through_as_text')         # вектор — раньше общих правил
        named = [match.group(1) for rule in rules for match in [DIRECT.search(rule['action'])] if match]
        self.assertEqual(sorted(named), ['encoder_image_png', 'processor_image_fit'])
        for name in named:
            self.assertTrue(self.known(name), name)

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
