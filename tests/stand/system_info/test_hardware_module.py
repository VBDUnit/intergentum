# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сбор через стоковые роли, распознаватель и канал сборщика."""
import json
from unittest.mock import patch
from pathlib import Path

from kernel.entities.activity import ToolLaunchParams
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.launch_config import LaunchConfiguration
from tests._support.frames import as_module
from tests._support.processes import process_alive
from tests._support.settings import current_settings_path, write_settings_async
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase
from tools.modules_table import read

_SKILL = 'system-info-hardware-basics'


class HardwareModuleTests(ToolsAsyncContractCase):
    async def test_delegation_and_filtered_result(self):
        directory = Path(self.tmp_dir())
        current = Path(current_settings_path(str(directory), 'files'))
        current.parent.mkdir(parents=True)
        current.write_text(f'[working_dir]\noverride = "{directory.as_posix()}"\n', encoding='utf-8')
        kernel = self.make_tools_kernel(launch=LaunchConfiguration(settings_dir=str(directory)))
        self.addAsyncCleanup(kernel.kernel_shutdown_async)
        modules = kernel.modules.kernel_load_modules_non_atomic(str(Path(ROOT) / 'modules'), read())
        self.assertIn('hardware', modules.loaded)

        from modules.hardware import main, state
        from modules.inference.pipeline import gate
        self.enterContext(patch.object(gate, 'consider'))
        _room, parent = self.room(kernel)
        ctx = state.CTX
        with as_module('hardware'):
            await ctx.kernel_call_module_function_async('roles', 'roles_set', parent, 'worker')
            self.assertFalse(self.allowed(ctx, parent, 'get_hardware_info', {}))
            self.assertTrue(self.allowed(ctx, parent, 'create_agent', {'role': 'hardware_inspector'}))
        outcome = await self.run_tool(kernel, parent, 'create_agent', (('role', 'hardware_inspector'),))
        self.assertNotEqual(outcome.outcome, 'error')
        inspector, = kernel.activities.kernel_get_descendants_atomic(parent)
        with as_module('hardware'):
            tools = ctx.kernel_call_module_function_atomic('recognizer', 'recognizer_list_allowed_tools', inspector)
            self.assertEqual(set(tools), {'get_hardware_info', 'load_skill', 'finish_task', 'describe_tool'})
            self.assertTrue(self.allowed(ctx, inspector, 'describe_tool', {'name': 'get_hardware_info'}))
            self.assertIsNone(state.SESSION.pid)
            self.assertTrue(self.allowed(ctx, inspector, 'get_hardware_info', {}))
            self.assertFalse(self.allowed(ctx, inspector, 'get_hardware_info', {'fields': 'os_name,os_name'}))
            self.assertFalse(self.allowed(ctx, inspector, 'load_skill', {'skill_name': 'files'}))
            self.assertTrue(self.allowed(ctx, inspector, 'load_skill', {'skill_name': _SKILL}))
        await self.run_tool(kernel, parent, 'load_skill_for', (('activity_id', inspector.value), ('skill', 'files')))
        with as_module('hardware'):
            tools = ctx.kernel_call_module_function_atomic('recognizer', 'recognizer_list_allowed_tools', inspector)
            self.assertNotIn('read_file', tools)
        await self.run_tool(kernel, inspector, 'load_skill', (('skill_name', _SKILL),))
        from modules.recognizer import state as recognizer
        from modules.recognizer.launch import check
        from modules.recognizer.rights import machine
        read_tool = kernel.tools.kernel_find_tool_atomic('read_file', False)[0]
        with as_module('recognizer'):
            rights = machine.snapshot(recognizer.CTX, inspector)
            verdict = machine.decide(recognizer.CTX, read_tool, rights, False)
            self.assertTrue(verdict.allowed)
        skill_file = Path(ROOT) / 'modules' / 'hardware' / '.skills' / _SKILL / 'SKILL.md'
        for args, outcome in (((('path', str(skill_file)),), 'result'),
                              ((('path', str(skill_file)), ('context', 'device details')), 'error'),
                              ((('path', str(Path(ROOT) / 'README.md')),), 'error')):
            links = check.links_of(recognizer.CTX, ToolLaunchParams('read_file', args), lambda _: check.refs_of(verdict.rights))
            finished = await self.run_tool(kernel, inspector, 'read_file', args, launch_check=check.make(recognizer.CTX, links))
            if outcome == 'result':
                self.assertEqual(finished.outcome, 'result')
            else:
                self.assertNotEqual(finished.outcome, 'result')

        self.assertTrue(state.SETTINGS.collect.cpu_vendor)
        self.assertTrue(state.SETTINGS.collect.gpu_vendor)
        self.assertTrue(state.SETTINGS.collect.gpu_board_vendor)
        self.assertTrue(state.SETTINGS.collect.display_surround)
        for name in ('os_architecture', 'cpu_logical_count', 'cpu_frequency', 'ram_type'):
            self.assertTrue(getattr(state.SETTINGS.collect, name))
        for name in ('display_hdr_active', 'display_bits_per_channel', 'display_color_encoding',
                     'display_quantization_range'):
            self.assertFalse(getattr(state.SETTINGS.collect, name))
        outcome = await self.run_tool(kernel, inspector, 'get_hardware_info',
                                      (('fields', 'ram_available_bytes,display_hdr_active'),))
        self.assertEqual(outcome.outcome, 'result')
        self.assertIsNone(state.SESSION.pid)
        self.assertTrue(await self.wait_for(lambda: any('display_hdr_active: disabled' in text
                                                       for text in self.texts(kernel, inspector))))
        arguments = (('fields', 'os_name,ram_total_bytes'),)
        outcome = await self.run_tool(kernel, inspector, 'get_hardware_info', arguments)
        self.assertEqual(outcome.outcome, 'result')
        self.assertTrue(await self.wait_for(lambda: any('ram_total_bytes:' in text for text in self.texts(kernel, inspector))))
        self.assertTrue(any('scope: visible_os' in text and 'os_version:' not in text
                            for text in self.texts(kernel, inspector)))
        pid = state.SESSION.pid
        self.assertIsNotNone(pid)
        outcome = await self.run_tool(kernel, inspector, 'get_hardware_info', (('fields', 'display_surround'),))
        self.assertEqual(outcome.outcome, 'result')
        self.assertTrue(await self.wait_for(lambda: any('\ndisplay_surround' in text
                                                       for text in self.texts(kernel, inspector))))
        self.assertEqual(state.SESSION.pid, pid)
        outcome = await self.run_tool(kernel, inspector, 'get_hardware_info', ())
        self.assertEqual(outcome.outcome, 'result')
        expected_defaults = ('cpu_vendor', 'gpu_vendor', 'gpu_board_vendor', 'display_surround', 'os_architecture',
                             'cpu_logical_count', 'cpu_frequency', 'ram_type')
        self.assertTrue(await self.wait_for(lambda: any(
            all('\n' + name in text for name in expected_defaults) and '\ndisplay_hdr_active' not in text
            for text in self.texts(kernel, inspector)
        )))
        self.assertEqual(state.SESSION.pid, pid)

        exchange = state.SESSION._exchange

        async def disable_ram_after_collection(operation, deadline):
            report = await exchange(operation, deadline)
            self.assertIn('ram_total_bytes', report['fields'])
            await write_settings_async(kernel, 'hardware', {('collect', 'ram_total_bytes'): False})
            self.assertFalse(state.SETTINGS.collect.ram_total_bytes)
            return report

        with patch.object(state.SESSION, '_exchange', disable_ram_after_collection):
            outcome = await self.run_tool(kernel, inspector, 'get_hardware_info', arguments)
        self.assertEqual(outcome.outcome, 'result')
        self.assertTrue(await self.wait_for(lambda: any('ram_total_bytes: disabled' in text
                                                       for text in self.texts(kernel, inspector))))

        answer = 'The inspector returned the requested OS and RAM.'
        call = json.dumps({'name': 'finish_task', 'arguments': {'answer': answer}})
        with as_module('inference'):
            kernel.activities.kernel_add_message_atomic(inspector, Message((TextChunk(f'<tool_call>{call}</tool_call>'),),
                                                                            author=inspector))
        await self.wait_gone(kernel, inspector)
        self.assertTrue(await self.wait_for(lambda: any(answer in text for text in self.texts(kernel, parent))))
        self.assertEqual(state.SESSION.pid, pid)

        restore = main.restore_tool_state(ctx, None, None, (), None)
        self.assertIn('during restoration', await restore())
        self.assertEqual(state.SESSION.pid, pid)

        collector = state.SESSION
        with as_module('tester'):
            kernel.globals.kernel_pause_world_atomic()
        await kernel.kernel_shutdown_async()
        self.assertIsNone(collector.pid)
        self.assertFalse(process_alive(pid))

    @staticmethod
    def allowed(ctx, agent, tool, arguments):
        result = ctx.kernel_call_module_function_non_atomic('recognizer', 'recognizer_check_tool_call',
                                                            agent, tool, arguments)
        return result['checked'] and result['allowed']
