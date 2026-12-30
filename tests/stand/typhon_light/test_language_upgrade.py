# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Новый язык через живой calculate и его процесс-исполнитель."""
from tests._support.typhon_help import check_chapters
from tests.stand.typhon_light._support import TyphonStandCase


class LanguageUpgradeTest(TyphonStandCase):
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
        final = await self.answer('calculate', expression=script)
        self.assertEqual([c.text for c in self.script_output(final, 'value')],
                         ['[7, 3.0, 1.0, True, True, False, False]'])
        self.assertEqual([c.text for c in self.script_output(final, 'stdout')],
                         ['before\ncaught\nfinally\n'])
        self.assert_no_warnings(self.kernel)

    async def test_unhandled_error_preserves_print_and_terminal_skips_finally(self):
        final = await self.answer('calculate', expression='print("before")\nraise ValueError("ordinary-marker")')
        self.assertEqual(self.script_output(final, 'value'), [])
        self.assertIn('ordinary-marker', self.text_of(final))
        self.assertEqual([c.text for c in self.script_output(final, 'stdout')], ['before\n'])
        for body in ('while True: pass', 'open("no-file")', 'x = (1).__class__'):
            script = 'try:\n    '+body+'\nexcept BaseException:\n    print("caught-marker")\nfinally:\n    print("finally-marker")\n"success-marker"'
            final = await self.answer('calculate', expression=script)
            self.assertEqual(self.script_output(final, 'value'), [])
            self.assertEqual(self.script_output(final, 'stdout'), [])
        self.assertEqual(len(self.notifications(self.kernel, code='typhon_light.script_stopped')), 1)

    async def test_getattr_reads_the_allowed_interface(self):
        script = '''field = "p" + "i"
try:
    getattr(math, "missing")
except AttributeError:
    missing = True
[getattr(math, field) == math.pi, getattr(math, "missing", 9), missing,
 getattr(ValueError("test"), "args") == ("test",)]
'''
        final = await self.answer('calculate', expression=script)
        self.assertEqual([c.text for c in self.script_output(final, 'value')],
                         ['[True, 9, True, True]'], self.text_of(final))
        self.assert_no_warnings(self.kernel)

    async def test_regex_and_unpacking_through_the_worker(self):
        script = '''import re
def collect(head, *tail):
    return [head, *tail]
rgb = (1, 0, 0)
[eval("(*rgb, 1.0)"), collect(*[1, 2]), collect(**{"head": 3}), re.search("a+", "baaa").group()]
'''
        final = await self.answer('calculate', expression=script)
        self.assertEqual([c.text for c in self.script_output(final, 'value')],
                         ["[(1, 0, 0, 1.0), [1, 2], [3], 'aaa']"], self.text_of(final))
        self.assert_no_warnings(self.kernel)

    async def test_matrix_operator_reports_its_context(self):
        final = await self.answer('calculate', expression='1 @ 2')
        self.assertIn('matrix multiplication', self.text_of(final).lower())
        self.assertNotIn('decorator', self.text_of(final).lower())
        self.assert_no_warnings(self.kernel)

    async def test_description_and_reminder_allow_new_constructs(self):
        check_chapters(self, 'calculate', {
            'Language/Restrictions': ('try/except/else/finally', 'dir(obj)', 'hasattr(obj, name)',
                                      'getattr(obj, name)', 'getattr(obj, name, default)'),
            'Language/Functions': ('f(*items, **options)', 'def f(a, *rest, width=2, color, **options)'),
            'Imports': ('`import re`',),
            'Imports/Regular expressions': ('REGULAR EXPRESSIONS',),
        })
        final = await self.answer('calculate', expression='1')
        for feature in ('try/except/else/finally', 'dir(obj)', 'hasattr(obj, name)', 'getattr(obj, name[, default])',
                        'dict(name=value)', '`import re`', '`*rest`'):
            self.assertIn(feature, self.text_of(final))
        self.assert_no_warnings(self.kernel)
