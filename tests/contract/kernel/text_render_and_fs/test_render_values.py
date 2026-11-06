# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.12 §4 п.4–5, п.10: значения мира данных — преобразователи, глобальные переменные одним когерентным
снимком, время одним актом местного времени, затенение `known_values` (ТЗ §1 п.12–13; записка §5)."""
import dataclasses
import decimal

from kernel.render import DEFAULT, RenderValueTypeError
from tests.contract.kernel.text_render_and_fs import samples
from tests.contract.kernel.text_render_and_fs._support import (RenderContractCase, as_module, count_act_runs,
                                                                render)

WORLD = dataclasses.replace(DEFAULT, substitute_globals=True, substitute_now=True)


class _Point:
    def __init__(self, x):
        self.x = x


class ConvertersTest(RenderContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_render_kernel()

    def r(self, template, data=None, options=None):
        return render(self.kernel, template, data, options)

    def test_defaults(self):
        data = {'s': 'текст', 'i': 42, 'f': 1.5, 'd': decimal.Decimal('3.14'), 'b': b'abc', 'ba': bytearray(4),
                'l': [1, 2, 3], 't': (1,), 'm': {'a': 1}, 'st': {1, 2}, 'n': None}
        ru = dataclasses.replace(DEFAULT, language='ru')
        self.assertEqual(self.r('{{s}}|{{i}}|{{f}}|{{d}}|{{b}}|{{ba}}|{{l}}|{{t}}|{{m}}|{{st}}|{{n}}', data, ru),
                         'текст|42|1.5|3.14|[3 байт]|[4 байт]|[список 3 элементов]|[кортеж 1 элементов]'
                         '|[словарь 1 элементов]|[множество 2 элементов]|<NONE>')

    def test_bool_by_language_and_not_as_int(self):
        template = '{{yes}} {{no}}'
        data = {'yes': True, 'no': False}
        self.assertEqual(self.r(template, data, dataclasses.replace(DEFAULT, language='ru')), 'да нет')
        self.assertEqual(self.r(template, data, dataclasses.replace(DEFAULT, language='en')), 'yes no')
        ints = dataclasses.replace(DEFAULT, language='en', converters={int: lambda value: 'INT'})
        self.assertEqual(self.r('{{yes}} {{i}}', {'yes': True, 'i': 3}, ints), 'yes INT')   # bool — не int

    def test_custom_converter_shadows_and_adds(self):
        options = dataclasses.replace(DEFAULT, converters={str: str.upper, _Point: lambda p: f'<{p.x}>'})
        self.assertEqual(self.r('{{s}} {{p}}', {'s': 'ab', 'p': _Point(7)}, options), 'AB <7>')

    def test_unknown_type_is_an_error_by_default(self):
        with self.assertRaises(RenderValueTypeError):
            self.r('{{p}}', {'p': _Point(1)})
        options = dataclasses.replace(DEFAULT, fallback_converter=lambda value: type(value).__name__)
        self.assertEqual(self.r('{{p}} {{n}}', {'p': _Point(1), 'n': None}, options), '_Point NoneType')

    def test_converter_output_is_inert(self):
        options = dataclasses.replace(DEFAULT, converters={int: lambda value: '{{x}} {a|b}'})
        self.assertEqual(self.r('{{i}}', {'i': 1, 'x': 'X'}, options), '{{x}} {a|b}')


class GlobalsTest(RenderContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_render_kernel()
        self.set_global(self.kernel, 'root', '/srv')
        self.set_global(self.kernel, 'limit', 5)

    def test_globals_off_by_default(self):
        self.assertEqual(render(self.kernel, '{{global.root}}'), '{{global.root}}')

    def test_one_coherent_snapshot_per_render(self):
        runs = count_act_runs(self.kernel, 'global.var.read_batch')
        text = render(self.kernel, '{{global.root}}/{{global.limit}}/{{global.root}}{{#if x}}{{global.nope}}{{/if}}',
                      {'x': False}, WORLD)
        self.assertEqual(text, '/srv/5//srv')
        self.assertEqual(len(runs), 1)
        self.assertEqual(sorted(runs[0][0]), ['limit', 'nope', 'root'])        # имена — по всем веткам

    def test_missing_global_follows_the_policy(self):
        self.assertEqual(render(self.kernel, '{{global.nope}}', options=WORLD), '{{global.nope}}')

    def test_known_values_shadow_and_spare_the_act(self):
        runs = count_act_runs(self.kernel, 'global.var.read_batch')
        options = dataclasses.replace(WORLD, known_values={'global.root': '/tmp', 'global.limit': 1, 'user.name': 'Ада'})
        self.assertEqual(render(self.kernel, '{{global.root}} {{global.limit}} {{user.name}}', {'user': {}}, options),
                         '/tmp 1 Ада')
        self.assertEqual(runs, [])


class NowTest(RenderContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_render_kernel()
        samples.CALLS.clear()
        with as_module('clock'):
            self.kernel.acts.kernel_shadow_act_atomic('sys.time.local', samples.fixed_local_time)

    def test_now_off_by_default(self):
        self.assertEqual(render(self.kernel, '{{now.date}}'), '{{now.date}}')
        self.assertEqual(samples.CALLS, [])

    def test_fields_from_one_instant(self):
        options = dataclasses.replace(WORLD, language='ru')
        text = render(self.kernel, '{{now.date}}|{{now.time}}|{{now.datetime}}|{{now.iso}}|{{now.weekday}}|'
                                   '{{now.unix}}|{{now.date}}', options=options)
        self.assertEqual(text, '2026-10-06|14:30:05|2026-10-06 14:30:05|2026-10-06T14:30:05.250000+03:00|вторник|'
                               '1791286205|2026-10-06')
        self.assertEqual(samples.CALLS, ['sys.time.local'])

    def test_zone_is_the_utc_offset(self):
        """Пояс — смещение от UTC (решение владельца 06.11: строка пояса в напоминаниях о времени)."""
        self.assertEqual(render(self.kernel, 'UTC{{now.zone}}', options=WORLD), 'UTC+03:00')

    def test_weekday_in_english(self):
        options = dataclasses.replace(WORLD, language='en')
        self.assertEqual(render(self.kernel, '{{now.weekday}}', options=options), 'Tuesday')

    def test_unknown_field_is_missing(self):
        self.assertEqual(render(self.kernel, '{{now.century}}', options=WORLD), '{{now.century}}')

    def test_known_values_spare_the_clock(self):
        options = dataclasses.replace(WORLD, known_values={'now.date': 'вчера'})
        self.assertEqual(render(self.kernel, '{{now.date}}', options=options), 'вчера')
        self.assertEqual(samples.CALLS, [])
