# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Регистрации, умолчания и выгрузка MCP-сервера на настоящем ядре."""

from pathlib import Path
import shutil

from kernel.launch_config import LaunchConfiguration
from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC, STATE_LOADED
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase


class ModuleStand(ToolsAsyncContractCase):
    async def test_registrations_and_unload(self):
        name = 'mcp_server'
        folder = Path(self.tmp_dir('mcp-server-modules-'))
        shutil.copytree(Path(ROOT) / 'modules' / name, folder / name, ignore=shutil.ignore_patterns('__pycache__'))
        kernel = self.make_tools_kernel(launch=LaunchConfiguration(settings_dir=self.tmp_dir('mcp-server-settings-')))
        load_modules(kernel, str(folder), {name: {'critical': False}})
        info = kernel.modules.kernel_get_module_info_atomic(name)
        self.assertEqual((info.state, info.critical), (STATE_LOADED, False))
        public = kernel.modules.kernel_get_module_public_functions_atomic(name)
        self.assertEqual({function.name: function.function_class for function in public},
                         {'send': FUNCTION_ATOMIC, 'deliver': FUNCTION_ASYNC})
        tool = kernel.tools.kernel_get_tool_info_atomic('launch_mcp_server')
        self.assertTrue(tool.external)
        self.assertEqual(tool.default_timeout, 0)
        self.assertIs(dict(tool.meta)['only_direct_resolution'], True)
        self.assert_no_warnings(kernel)
        await kernel.kernel_shutdown_async(0)
        self.assertEqual(self.notifications(kernel, code='modules.registration_auto_removed'), ())
        self.assertEqual(self.notifications(kernel, code='modules.journal_gap'), ())
