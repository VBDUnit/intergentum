# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""YAML ядра: круговая правка документа (решение Я3) — нетронутый документ пишется байт в байт; правка значения
меняет только его место; новые ключи и элементы встают на отступ соседей; удаление уносит строки пары; правка,
которая задела бы соседей, — ошибка, документ прежний."""

from kernel.lib import yaml
from kernel.lib.yaml import YamlError
from tests.base import FmaosTestCase

COMPOSE = """# docker-compose (вручную набранный похожий)
version: "3.9"

x-defaults: &defaults
  restart: unless-stopped   # всегда
  logging:
    driver: json-file

services:
  web:
    <<: *defaults
    image: nginx:1.25        # закреплено
    ports:
      - "80:80"
      - "443:443"
    environment:
      - MODE=prod
  db:
    <<: *defaults
    image: postgres:16
    volumes: [data:/var/lib/postgresql/data, ./init:/docker-entrypoint-initdb.d]

volumes:
  data: {}
# конец
"""

ACTIONS = """name: CI
on:
  push:
    branches: [main]
  pull_request:

jobs:
  test:
    runs-on: ${{ matrix.os }}
    strategy:
      matrix:
        os: [ubuntu-latest, windows-latest]
    steps:
      - uses: actions/checkout@v4
      - name: Run
        run: |
          python -m tests
          echo done
"""

TEXTS = (
    COMPOSE, ACTIONS,
    '# only a comment\n',
    '',
    'a: 1  # tail\n\n\n# trailing comments\n',
    '--- !shape\n- !circle {r: 7}\n...\n',
    'key:   "quoted"   # spaced\nother: \'single\'\nblock: >-\n  folded\n  text\n\nlist:\n- a\n-   b\n',
    '\ufeffbom: here\r\nwindows: lines\r\n',
)


class UntouchedTest(FmaosTestCase):
    def test_byte_identical(self):
        for text in TEXTS:
            with self.subTest(text=text[:30]):
                document = yaml.load_document(text)
                self.assertEqual(yaml.dump_document(document), text)
                self.assertEqual(document.value, yaml.load(text))

    def test_comments_are_listed(self):
        document = yaml.load_document(COMPOSE)
        self.assertEqual(document.comments[0], (1, 1, '# docker-compose (вручную набранный похожий)'))
        self.assertIn((12, 30, '# закреплено'), document.comments)


class EditTest(FmaosTestCase):
    def changed_lines(self, before, after):
        old, new = before.split('\n'), after.split('\n')
        return [(index, line) for index, line in enumerate(new) if index >= len(old) or old[index] != line]

    def test_set_a_scalar_changes_only_its_line(self):
        document = yaml.load_document(COMPOSE)
        document.set(('services', 'web', 'image'), 'nginx:1.27')
        after = yaml.dump_document(document)
        self.assertEqual(self.changed_lines(COMPOSE, after), [(11, '    image: nginx:1.27        # закреплено')])
        self.assertEqual(document.get(('services', 'web', 'image')), 'nginx:1.27')
        self.assertEqual(document.get(('services', 'web', 'restart')), 'unless-stopped')

    def test_set_inside_flow(self):
        document = yaml.load_document(COMPOSE)
        document.set(('services', 'db', 'volumes', 1), './seed:/seed')
        self.assertIn('    volumes: [data:/var/lib/postgresql/data, ./seed:/seed]\n', document.text)
        document = yaml.load_document(ACTIONS)
        document.set(('jobs', 'test', 'strategy', 'matrix', 'os'), ['ubuntu-latest', 'macos-latest', 'a, b'])
        self.assertIn('        os: [ubuntu-latest, macos-latest, "a, b"]\n', document.text)

    def test_new_key_goes_after_the_last_pair_at_its_indent(self):
        document = yaml.load_document(COMPOSE)
        document.set(('services', 'web', 'healthcheck'), {'test': ['CMD', 'curl', '-f', 'http://localhost'],
                                                           'interval': '30s'})
        after = document.text
        self.assertIn('      - MODE=prod\n    healthcheck:\n      test:\n        - CMD\n', after)
        self.assertIn("      interval: 30s\n  db:\n", after)
        self.assertEqual(after.count('# конец'), 1)

    def test_override_a_merged_key(self):
        document = yaml.load_document(COMPOSE)
        document.set(('services', 'db', 'restart'), 'always')
        self.assertEqual(document.get(('services', 'db', 'restart')), 'always')
        self.assertEqual(document.get(('services', 'web', 'restart')), 'unless-stopped')
        self.assertIn('  restart: unless-stopped   # всегда\n', document.text)

    def test_edit_under_an_anchor_reaches_all_aliases(self):
        document = yaml.load_document(COMPOSE)
        document.set(('x-defaults', 'restart'), 'on-failure')
        self.assertEqual(document.get(('services', 'web', 'restart')), 'on-failure')
        self.assertEqual(document.get(('services', 'db', 'restart')), 'on-failure')

    def test_list_insert_append_and_delete(self):
        document = yaml.load_document(COMPOSE)
        document.insert(('services', 'web', 'ports'), 0, '8080:80')
        document.set(('services', 'web', 'ports', 3), '9000:9000')
        document.delete(('services', 'web', 'ports', 1))
        self.assertEqual(document.get(('services', 'web', 'ports')), ['8080:80', '443:443', '9000:9000'])
        self.assertIn('    ports:\n      - 8080:80\n      - "443:443"\n      - 9000:9000\n    environment:\n',
                      document.text)

    def test_delete_pairs(self):
        document = yaml.load_document(COMPOSE)
        document.delete(('services', 'web', 'environment'))
        document.delete('version')
        after = document.text
        self.assertNotIn('MODE=prod', after)
        self.assertNotIn('version', after)
        self.assertTrue(after.startswith('# docker-compose (вручную набранный похожий)\n\nx-defaults: &defaults\n'))
        self.assertEqual(document.value, {key: value for key, value in yaml.load(COMPOSE).items()
                                          if key != 'version'} | {'services': document.value['services']})

    def test_delete_the_last_pair_leaves_an_empty_mapping(self):
        document = yaml.load_document('outer:\n  only: 1  # c\nnext: 2\n')
        document.delete(('outer', 'only'))
        self.assertEqual(document.value, {'outer': {}, 'next': 2})
        self.assertEqual(document.text, 'outer: {}  # c\nnext: 2\n')

    def test_compact_forms_rewrite_their_collection(self):
        document = yaml.load_document('- a: 1\n  b: 2\n- - x\n  - y\n')
        document.delete((0, 'a'))
        document.insert((1,), 0, 'w')
        self.assertEqual(document.value, [{'b': 2}, ['w', 'x', 'y']])

    def test_replace_block_with_scalar_and_back(self):
        document = yaml.load_document('a:\n  b: 1   # keep me\nc: 3\n')
        document.set('a', 'flat')
        self.assertEqual(document.text, 'a: flat   # keep me\nc: 3\n')
        document.set('a', {'x': [1, 2]})
        self.assertEqual(document.value, {'a': {'x': [1, 2]}, 'c': 3})
        document.set('c', 'multi\nline')
        self.assertEqual(document.get('c'), 'multi\nline')

    def test_root_replacement_keeps_surrounding_comments(self):
        document = yaml.load_document('# head\nold\n# tail\n')
        document.set((), {'new': True})
        self.assertEqual(document.text, '# head\nnew: true\n# tail\n')

    def test_errors(self):
        document = yaml.load_document(COMPOSE)
        with self.assertRaises(KeyError):
            document.delete(('services', 'nope'))
        with self.assertRaises(IndexError):
            document.set(('services', 'web', 'ports', 9), 'x')
        with self.assertRaises(YamlError):
            yaml.load_document('a: 1\n---\nb: 2\n')
        with self.assertRaises(YamlError):
            yaml.load_document('a: 1\n', schema='strict')
        self.assertEqual(document.text, COMPOSE)
