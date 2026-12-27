# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Новый язык через живой run_python, фасад и процесс-исполнитель."""
import dataclasses
import importlib

from kernel.render import TEMPLATE_ONLY
from tests.stand.typhon_heavy._support import HeavyStandCase, MODULE, TOOL


class LanguageUpgradeTest(HeavyStandCase):
    async def test_defaults_introspection_and_recovery(self):
        script = '''def value(x, step=2):
    return dict(result=x + step)
print("before")
try:
    import unavailable_package
except ImportError as error:
    assert isinstance(error, ModuleNotFoundError)
    print("caught")
else:
    print("unexpected")
finally:
    print("finally")
from math import sqrt as root
T = float
[value(step=3, x=4)["result"], root(9), T.fromhex("0x1p0"), "append" in dir([]), hasattr([], "append"), hasattr([], "_private"), hasattr([], "private_")]
'''
        messages, final = await self.call(script=script)
        self.assertEqual(self.script_output(final, 'value'), ['[7, 3.0, 1.0, True, True, False, False]'])
        self.assertEqual([c.text for c in self.local_prints(messages)], ['before\n', 'caught\n', 'finally\n'])
        self.assert_no_warnings(self.kernel)

    async def test_unhandled_error_preserves_print_and_terminal_skips_finally(self):
        messages, final = await self.call(script='print("before")\nraise ValueError("ordinary-marker")')
        self.assertEqual(self.script_output(final, 'value'), [])
        self.assertIn('ordinary-marker', self.text_of(final))
        self.assertEqual([c.text for c in self.local_prints(messages)], ['before\n'])
        self.module_state.SETTINGS.limits.serotonin = 200_000
        for body in ('while True: pass', 'x = (1).__class__'):
            script = 'try:\n    '+body+'\nexcept BaseException:\n    print("caught-marker")\nfinally:\n    print("finally-marker")\n"success-marker"'
            messages, final = await self.call(script=script)
            self.assertEqual(self.script_output(final, 'value'), [])
            self.assertEqual(self.local_prints(messages), [])
        self.assertEqual(len(self.notifications(self.kernel, code='typhon_heavy.script_stopped')), 1)

    async def test_facade_members_and_file_error_through_real_boundary(self):
        await self.catalog_ready()
        root = self.work.replace('\\', '/')
        script = f'''assert "read" in dir(probe)
assert hasattr(probe, "read")
assert not hasattr(probe, "_typhon_handle")
try:
    with open("{root}/missing.txt") as f:
        f.read()
except FileNotFoundError:
    print("missing")
try:
    probe.no_such_member()
except AttributeError:
    print("absent")
"recovered"
'''
        messages, final = await self.call(script=script, packages='FileProbe', paths=f'{self.work} rw')
        self.assertEqual(self.script_output(final, 'value'), ['recovered'])
        self.assertEqual([c.text for c in self.local_prints(messages)], ['missing\n', 'absent\n'])
        self.assert_no_warnings(self.kernel)

    async def test_getattr_reads_a_facade_property(self):
        await self.catalog_ready()
        script = '''from PIL import Image
picture = Image.new("RGB", (7, 5), "white")
field = "wid" + "th"
assert "save" in dir(picture)
assert hasattr(picture, "save")
try:
    getattr(picture, "no_such_property")
except AttributeError:
    missing = True
[getattr(picture, field), getattr(picture, "height"), getattr(picture, "no_such_property", 9),
 missing, getattr(math, "pi") == math.pi]
'''
        messages, final = await self.call(script=script, packages='Pillow')
        self.assertEqual(self.script_output(final, 'value'), ['[7, 5, 9, True, True]'], self.text_of(final))
        self.assert_no_warnings(self.kernel)

    async def test_regex_and_unpacking_through_the_worker(self):
        script = '''import re
def collect(head, *tail):
    return [head, *tail]
rgb = (1, 0, 0)
[f"{(*rgb, 1.0)}", collect(*[1, 2]), collect(**{"head": 3}), re.search("a+", "baaa").group()]
'''
        messages, final = await self.call(script=script)
        self.assertEqual(self.script_output(final, 'value'),
                         ["['(1, 0, 0, 1.0)', [1, 2], [3], 'aaa']"], self.text_of(final))
        self.assert_no_warnings(self.kernel)

    async def test_newline_still_uses_the_declared_file_path(self):
        self.put('source.txt', b'first\r\nlast\r')
        root = self.work.replace('\\', '/')
        script = '''with open(source, **{"newline": ""}) as reader:
    parts = reader.readlines()
with open(target, "w", newline="\\r\\n") as writer:
    writer.write("one\\ntwo\\n")
parts
'''
        messages, final = await self.call(script=script, paths=f'{root} rw',
                                   inputs=f'source: "{root}/source.txt"\ntarget: "{root}/target.txt"')
        self.assertEqual(self.script_output(final, 'value'), [r"['first\r\n', 'last\r']"], self.text_of(final))
        self.assertEqual(self.read('target.txt'), b'one\r\ntwo\r\n')
        self.assert_no_warnings(self.kernel)

    async def test_matrix_operator_uses_only_the_declared_package_protocol(self):
        await self.catalog_ready()
        messages, final = await self.call(script='stamp @ 21', packages='FileProbe')
        self.assertEqual(self.script_output(final, 'value'), ['42'], self.text_of(final))
        messages, final = await self.call(script='1 @ 2')
        self.assertIn('unsupported operand type(s) for @', self.text_of(final))
        self.assertNotIn('decorator', self.text_of(final))
        self.assert_no_warnings(self.kernel)

    async def test_all_description_levels_and_reminder(self):
        await self.catalog_ready()
        api = importlib.import_module(f'modules.{MODULE}.public.api')
        tool = importlib.import_module(f'modules.{MODULE}.tools.run_python')
        for language in ('en', 'ru'):
            for lod in (0.0, 0.5, 1.0):
                options = dataclasses.replace(TEMPLATE_ONLY, lod=lod)
                template = self.kernel.kernel_parse_text_template_non_atomic(tool.DESCRIPTION[language], options)
                keys = self.kernel.kernel_get_template_data_names_non_atomic(template)
                values = api.get_tool_description_variable_value(keys, TOOL, None, None)
                text = await self.kernel.kernel_render_text_async(template, dict(values), options)
                self.assertFalse(values['feed_files'])
                self.assertNotIn('Save deliverables under', text)
                for feature in ('try/except/else/finally', 'dir(obj)', 'hasattr(obj, name)',
                                'getattr(obj, name[, default])', 'dict(name=value)', '`import re`',
                                'f(*items, **options)', 'def draw(*points, color, **options)'):
                    self.assertIn(feature, text)
                for obsolete in ('No try/except', 'Нет try/except', 'no dir()', 'there is no exception handling'):
                    self.assertNotIn(obsolete, text)
        messages, final = await self.call(script='1')
        for feature in ('try/except/else/finally', 'dir(obj)', 'hasattr(obj, name)', 'getattr(obj, name[, default])',
                        '`import re`', '`*rest`'):
            self.assertIn(feature, self.text_of(final))
        self.assert_no_warnings(self.kernel)
