# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Load the stock diagnostics skill and run its before/after workflow."""

import importlib

from tests.stand.skills._support import COPIES, SkillsStandCase

SKILL = 'images-color-diagnostics'
TOOL = 'image_color_diagnostics'


class ColorDiagnosticsSkillTest(SkillsStandCase):
    COPIES = COPIES + ('images', 'basic_tools', 'typhon_light')

    async def test_reviewer_loads_diagnostics_and_measures_a_source_change(self):
        # This stand has a fake inference module and omits unrelated reviewer tools.
        self.allow_loud('roles.unknown_tool_in_role', 'roles.grouping_overflow')
        await self.wait_skill(SKILL)
        agent = self.agent()
        await self.call_module_async('roles', 'roles_set', agent, 'reviewer')

        def available():
            return set(self.call_module('recognizer', 'recognizer_list_allowed_tools', agent))

        before = available()
        self.assertNotIn(TOOL, before)
        self.assertTrue(self.allowed(agent, 'load_skill', {'skill_name': SKILL}))
        loaded = await self.tool(agent, 'load_skill', (('skill_name', SKILL),))
        self.assertIn('Diagnose color in a raster', loaded.text)
        self.assertIn('outer circle', loaded.text)
        self.assertNotIn('tool-grants', loaded.text)
        granted = available() - before
        self.assertIn(TOOL, granted)
        self.assertNotIn('image_adjust_color', granted)
        self.assertNotIn('run_shell_command', granted)
        self.assertNotIn('run_python', granted)
        lib = importlib.import_module('modules.images.lib.microimg')
        for reds, expected in (([255, 255], '255: 100% (2)'), ([237, 248], '255: 0% (0)')):
            data = bytes(code for red in [0, *reds, 255] for code in (20, 40, red))
            frame = lib.make_frame(4, 1, 'bgr8', data)
            chunk = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(lib.encode_png(frame),
                                                                                            type_hint='image/png')
            args = (('image', (chunk,)), ('rect', '2x1+1+0'), ('sampling', 'full'))
            verdict = await self.call_module_async('recognizer', 'recognizer_check_tool_call_async',
                                                   agent, TOOL, dict(args))
            self.assertTrue(verdict['allowed'], verdict)
            measured = await self.tool(agent, TOOL, args)
            red = next(line for line in measured.text.splitlines() if line.startswith('R  '))
            self.assertIn(expected, red)
