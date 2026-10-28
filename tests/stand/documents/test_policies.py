# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дополнения модуля к политикам инференса и сжатия (арх §6; навык content-modules §7): файлы разбираются, документ
всегда идёт плашкой, каждое дерево утверждений разбирается движком. Выжимку делает чужой LLM-обработчик
(`processor_any_llm` модуля инференсных эффекторов) — его в системе пока нет, стенд проверяет имя по канону и деревья.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import tomllib

from tests.stand.documents._support import MODULE, DocumentsStandCase, module_set


class PoliciesStand(DocumentsStandCase):
    def load(self, *parts):
        with open(os.path.join(module_set(), MODULE, *parts), 'rb') as stream:
            return tomllib.load(stream)

    async def test_documents_always_reach_the_model_as_a_stub(self):
        rules = self.load('.inference_politics', 'documents.toml')['conversion']
        self.assertEqual([rule['action'] for rule in rules], ['stub'])
        self.assertIn("'application/pdf'", rules[0]['when'])
        self.assertIn("startswith 'application/vnd.openxmlformats'", rules[0]['when'])

    async def test_compress_contributions_parse(self):
        contributions = self.load('.compress', 'documents.compress.toml')['contributions']
        self.assertEqual([item['phase'] for item in contributions], [1, 2])
        for item in contributions:
            action = item['action']
            self.assertEqual(action['effector'], 'processor_any_llm')
            self.kernel.rules.kernel_parse_assertion_tree_non_atomic(action['chunk_assertion'], format='structure',
                                                                     strict=True)
