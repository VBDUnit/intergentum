# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.9 §3 п.10: fuzz парсера деревьев — случайные структуры дают дерево (возможно, с заглушками) или
диагностируемую ошибку загрузки движка, но никогда — падение чужим исключением (записка §6).

Генератор детерминирован (seed), структуры — вперемешку правдоподобные узлы каталога и мусор: неверные виды,
циклическая глубина, чужие ключи, отрицания, случайные строки с `{{`. Загруженное дерево ещё и проверяется на
случайном аргументе: исход — `True`, причина или исключение движка/заглушки, не `TypeError` изнутри движка.
"""
import tomllib

from kernel.rules import AssertionTreeLimitError, RulesEngineError
from tests._support import world
from tests.contract.kernel.rules_engine._support import RulesContractCase

_NAMES = ('bool.all', 'bool.none', 'bool.not', 'bool.at_least_n', 'bool.at_most_n', 'const.true', 'const.false',
          'str.contains', 'str.starts_with', 'str.length_in_range', 'str.norm.cased', 'list.each', 'list.size_in_range',
          'num.in_range', 'dict.has_key', 'any.value_in', 'nomodule.x', '[не]str.contains', '[not]bool.all', '', '[не]')
_KEYS = ('inners', 'inner', 'fragment', 'prefix', 'min', 'max', 'n', 'values', 'mode', 'case_sensitive', 'key',
         'junk', 'assert')


def _scalar(rng):
    return rng.choice((None, True, False, 0, -1, 7, 2 ** 70, 1.5, float('nan'), '', 'a', '{{global.x}}',
                       '{{global.', 'upper', [1, 'a'], [], {}, b'\x00'))


def _spec(rng, depth=0):
    roll = rng.random()
    if roll < 0.08 or depth > 12:
        return _scalar(rng)
    node = {}
    if rng.random() < 0.95:
        node['assert'] = rng.choice(_NAMES)
    for _ in range(rng.randint(0, 4)):
        key = rng.choice(_KEYS)
        choice = rng.random()
        if key in ('inners',) or choice < 0.15:
            node[key] = [_spec(rng, depth + 1) for _ in range(rng.randint(0, 4))]
        elif key == 'inner' or choice < 0.35:
            node[key] = _spec(rng, depth + 1)
        else:
            node[key] = _scalar(rng)
    if rng.random() < 0.02:
        node[rng.choice((1, None, ('t',)))] = 'bad key'
    return node


def _argument(rng):
    return rng.choice((None, '', 'abc', 'Hello World', 42, -3.5, [1, 2, 3], ['a', 'b'], {'k': 1}, b'\x89PNG',
                       [[1], [2]], True))


class ParserFuzzTest(RulesContractCase):
    def test_random_structures_never_crash_the_parser(self):
        kernel = self.make_rules_kernel()
        rules = kernel.rules
        rng = world.seeded_random(20260926)
        loaded = stubbed = 0
        for _ in range(3000):
            spec = _spec(rng)
            try:
                tree = rules.kernel_parse_assertion_tree_non_atomic(spec, format='structure')
            except AssertionTreeLimitError:
                continue
            loaded += 1
            stubbed += bool(tree.issues)
            try:
                tree.check(_argument(rng))                      # True / причина — оба исхода законны
            except RulesEngineError:                            # ошибки движка и заглушек — законный третий исход
                continue
            structure = rules.kernel_serialize_assertion_tree_non_atomic(tree, format='structure')
            self.assertIsInstance(structure, (dict, str, int, float, list, bool, type(None), bytes))
        self.assertGreater(loaded, 2000)
        self.assertGreater(stubbed, 100)

    def test_random_toml_text_never_crashes_the_parser(self):
        kernel = self.make_rules_kernel()
        rules = kernel.rules
        rng = world.seeded_random(7)
        alphabet = 'assert=[]{}"\'.,\n #abc123не_-'
        for _ in range(1500):
            text = ''.join(rng.choice(alphabet) for _ in range(rng.randint(0, 80)))
            tree = rules.kernel_parse_assertion_tree_non_atomic(text, format='toml')
            try:
                tomllib.loads(text)
            except tomllib.TOMLDecodeError:
                self.assertEqual([issue.stage for issue in tree.issues], ['structure'])
