# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import asyncio, os, shutil, tempfile, tomllib
from kernel.entities.activity import ToolLaunchParams
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from tests.contract.kernel.modules_manager._support import (ModulesAsyncContractCase, as_module, module_state, set_dir)
from tests.contract.sync._support import DEADLINE


class ProbeM01(ModulesAsyncContractCase):
    async def test_effector_phase_skipped_on_tool_timeout(self):
        kernel = self.make_modules_kernel(modules_unload_timeout=0.1)
        self.load(kernel, 'tooled')
        calls = []
        original = kernel.multimodal.kernel_retire_effectors_of_async
        async def spy(name):
            calls.append(name)
            return await original(name)
        kernel.multimodal.kernel_retire_effectors_of_async = spy
        room_id, root_id = self.room(kernel)
        with as_module('tooled'):
            kernel.activities.kernel_create_tool_activity_atomic(root_id, ToolLaunchParams('stubborn', ()))
        await asyncio.sleep(0.02)
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)
        print('\nM-01: retire_effectors calls =', calls)


class ProbeM03(ModulesAsyncContractCase):
    async def test_get_or_register_foreign_act(self):
        kernel = self.make_modules_kernel()
        self.load(kernel, 'tooled')
        ctx = module_state('tooled').CTX if hasattr(module_state('tooled'), 'CTX') else kernel.modules._registry.get('tooled').context
        act = ctx.kernel_get_or_register_act_atomic('fs.file.read', None, (), (), True, 'x')
        print('\nM-03: returned owner =', getattr(act, 'owner', None))
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)
        errs = [str(n.payload) for n in self.notifications(kernel, 'modules.auto_remove_failed', SEVERITY_ERROR)]
        print('M-03: auto_remove_failed =', errs)


class ProbeM02(ModulesAsyncContractCase):
    folder = None
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.folder = tempfile.mkdtemp(prefix='probe-settings-')
        cls.addClassCleanup(lambda: shutil.rmtree(cls.folder, ignore_errors=True))
        shutil.copytree(set_dir('settings_write'), cls.folder, dirs_exist_ok=True)

    async def test_lost_update(self):
        kernel = self.make_modules_kernel()
        kernel.modules.kernel_load_modules_non_atomic(self.folder, {})
        ctx = module_state('settings_writable').CTX
        await asyncio.gather(ctx.kernel_update_module_settings_async({('limits', 'max_items'): 111}),
                             ctx.kernel_update_module_settings_async({('limits', 'label'): 'bbb'}))
        with open(os.path.join(self.folder, 'settings_writable', 'settings.toml'), encoding='utf-8') as f:
            parsed = tomllib.loads(f.read())
        print('\nM-02: file limits =', parsed['limits'])
        print('M-02: cache limits =', ctx.kernel_get_module_settings_atomic()['limits'])


class ProbeS01(ModulesAsyncContractCase):
    async def test_winner_failure(self):
        kernel = self.make_modules_kernel()
        self.load(kernel, 'tooled')
        async def boom():
            raise RuntimeError('boom')
        kernel.modules.unload_all_async = boom
        try:
            await kernel.kernel_shutdown_async(0)
        except RuntimeError as e:
            print('\nS-01: winner got', e)
        code = await asyncio.wait_for(kernel.kernel_shutdown_async(5), DEADLINE)
        print('S-01: second call returned', code, '; alive =', kernel.is_alive(), '; exit_code =', kernel.exit_code)
        kernel.shutdown()
