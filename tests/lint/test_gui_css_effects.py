# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Контракт запрета CSS-теней и фильтров в GUI."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.lint import core, rules_gui_css as rules, run


class GuiCssEffectsTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def write(self, rel, text):
        target = self.root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding='utf-8')

    def test_stylesheets_and_inline_styles_report_diagnostics(self):
        self.write('modules/gui/frontend/app.css', '''
/* Our CSS must never use box-shadow: 0 2px black. */
.panel {
  box-shadow:
    0 4px 12px black;
  text-shadow: 0 0 2px black;
  -webkit-backdrop-filter: blur(12px);
}
@media (prefers-reduced-motion: no-preference) {
  .content { filter: url("filters.svg#draw"); }
}
''')
        self.write('modules/demo/.gui/viewers/card/index.html', '''<html>
<style>.panel { backdrop-filter: blur(2px) }</style>
<div title="box-shadow: something" style="
  filter: drop-shadow(1px 1px black);">Content</div>
</html>''')
        result = rules.check(self.root, ())
        self.assertEqual([(Path(x.rel).name, x.line, x.detail) for x in result],
                         [('app.css', 4, 'box-shadow'), ('app.css', 6, 'text-shadow'),
                          ('app.css', 7, '-webkit-backdrop-filter'), ('app.css', 10, 'filter'),
                          ('index.html', 2, 'backdrop-filter'), ('index.html', 4, 'filter')])
        self.assertTrue(all(x.rule.level == core.LEVEL_ERROR for x in result))
        self.assertIn((rules.RULE, rules.check), run.REPO_RULES)

    def test_sprites_comments_strings_and_explicit_resets_are_allowed(self):
        self.write('modules/gui/frontend/app.css', '''
.box-shadow::before {
  content: "box-shadow: something";
  background-image: url("sprite.png");
  box-shadow: none !important;
  filter: /* restore defaults */ initial;
  transform: translateX(30px);
}
@supports (filter: blur(1px)) { .panel { opacity: .8; } }
''')
        self.write('modules/gui/frontend/demo.html', '''<script>
const documentation = '<p style="text-shadow: 1px 1px black">';
</script><div style="box-shadow: unset"></div>''')
        self.write('modules/demo/manual.css', '.demo { filter: blur(2px); }')
        self.assertEqual(rules.check(self.root, ()), [])
