# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.13 §4 п.5 и п.11: `ModuleContext` — без ссылки на ядро наружу, идентичность подставляется, непередаваем,
после выгрузки мёртв, префикс меты из идентичности, код оповещения с именем модуля, полнота делегатов (§1 п.16),
`Protocol`; мета модуля (§1 п.12)."""
import inspect

from kernel.entities.meta import AREA_SEMILOCAL, Meta
from kernel.modules import (CONTEXT_SHAPED_DOORS, KERNEL_ONLY_DOORS, ModuleContext, ModuleContextDeadError, ModuleContextProtocol,
                            ModuleContextTransferError)
from kernel.notifications import SEVERITY_INFO
from tests.contract.kernel.modules_manager._support import ModulesContractCase, as_module, module_state


class ContextTest(ModulesContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_modules_kernel()
        self.load(self.kernel, 'leaky')
        self.ctx = module_state('leaky').CTX

    def test_no_public_kernel_reference(self):
        public = [name for name in dir(self.ctx) if not name.startswith('_')]
        for name in public:
            self.assertIsNot(getattr(self.ctx, name), self.kernel, f'ctx.{name} отдаёт ядро')
        self.assertIsInstance(self.ctx, ModuleContext)
        self.assertFalse(hasattr(self.ctx, 'kernel'))

    def test_identity_is_substituted_from_the_context(self):
        sub = self.ctx.kernel_subscribe_atomic('all_modules_loaded_atomic', lambda payload: None, 'sync')
        owner = [s for s in self.kernel.events.kernel_get_subscriptions_atomic('all_modules_loaded_atomic')
                 if s.id == sub][0].owner
        self.assertEqual(owner, 'leaky')
        with as_module('intruder'):
            # Даже из-под чужого кадра вызов через ctx действует от имени владельца контекста.
            tool = self.ctx.kernel_get_tool_info_atomic('leaky_noop')
        self.assertEqual(tool.owner, 'leaky')

    def test_context_is_not_transferable(self):
        with as_module('caller'):
            with self.assertRaises(ModuleContextTransferError):
                self.kernel.modules.kernel_call_module_function_atomic('leaky', 'ping', self.ctx)
            with self.assertRaises(ModuleContextTransferError):
                self.kernel.modules.kernel_call_module_function_atomic('leaky', 'ping', [1, {'k': self.ctx}])
            self.assertEqual(self.kernel.modules.kernel_call_module_function_atomic('leaky', 'ping', 1), ('pong', 1))

    def test_dead_context_refuses_everything(self):
        self.kernel.shutdown()
        with self.assertRaises(ModuleContextDeadError) as caught:
            self.ctx.kernel_module_exists_atomic('leaky')
        self.assertIn('leaky', str(caught.exception))
        with self.assertRaises(ModuleContextDeadError):
            self.ctx.kernel_notify_atomic(SEVERITY_INFO, 'leaky.zombie', 'x')

    def test_meta_prefix_is_glued_from_identity(self):
        room_id, root_id = self.room(self.kernel)
        meta = self.ctx.kernel_get_activity_meta_atomic(root_id)
        with as_module('leaky'):
            meta.set(AREA_SEMILOCAL, 'leaky.mark', 1)
        with as_module('other'):
            self.assertEqual(meta.get(AREA_SEMILOCAL, 'leaky.mark'), 1, 'полулокальный читают все')
            with self.assertRaises(Exception):
                meta.set(AREA_SEMILOCAL, 'leaky.mark', 2)             # пишет только владелец — префикс клеит ядро
        self.assertIn('*leaky/leaky.mark', [key.full for key in meta.keys()])

    def test_notification_code_must_start_with_the_module_name(self):
        self.ctx.kernel_notify_atomic(SEVERITY_INFO, 'leaky.hello', 'x')
        self.assertEqual(self.notifications(self.kernel, 'leaky.hello')[0].source, 'leaky')
        with self.assertRaises(ValueError):
            self.ctx.kernel_notify_atomic(SEVERITY_INFO, 'other.hello', 'x')

    def test_protocol_is_structural(self):
        self.assertIsInstance(self.ctx, ModuleContextProtocol)
        self.assertNotIsInstance(object(), ModuleContextProtocol)

    def test_every_kernel_door_is_delegated_or_declared_kernel_only(self):
        """Полнота делегатов: все `kernel_*` подсистем и `Kernel` — на контексте с той же сигнатурой, либо в
        `KERNEL_ONLY_DOORS`."""
        missing, mismatched = [], []
        sources = [self.kernel] + [self.kernel.subsystem(name) for name in self.kernel.subsystem_names()]
        for source in sources:
            for name, member in inspect.getmembers(type(source), callable):
                if not name.startswith('kernel_'):
                    continue
                if name in KERNEL_ONLY_DOORS:
                    continue
                delegate = getattr(type(self.ctx), name, None)
                if delegate is None:
                    missing.append(f'{type(source).__name__}.{name}')
                    continue
                want = list(inspect.signature(member).parameters)[1:]
                have = list(inspect.signature(delegate).parameters)[1:]
                if name in CONTEXT_SHAPED_DOORS:
                    continue                     # своя форма: имя модуля подставляет контекст
                if want != have:
                    mismatched.append(f'{name}: {want} ≠ {have}')
        self.assertEqual(missing, [], 'двери без делегата на ModuleContext')
        self.assertEqual(mismatched, [], 'сигнатуры делегатов разошлись')
        for name in KERNEL_ONLY_DOORS:
            self.assertFalse(hasattr(type(self.ctx), name), f'{name} объявлена только для ядра, но есть на контексте')


class ModuleMetaTest(ModulesContractCase):
    def test_module_meta_is_live_and_owned(self):
        kernel = self.make_modules_kernel()
        self.load(kernel, 'meta')
        ctx = module_state('meta_owner').CTX
        meta = ctx.kernel_get_module_meta_atomic('meta_owner')
        self.assertIsInstance(meta, Meta)
        with as_module('meta_owner'):
            meta.set(AREA_SEMILOCAL, 'meta_owner.installed_from', 'store')
        with as_module('store'):
            self.assertEqual(meta.get(AREA_SEMILOCAL, 'meta_owner.installed_from'), 'store')
        self.assertIs(kernel.modules.kernel_get_module_meta_atomic('meta_owner'), meta)
        self.assertFalse(hasattr(kernel.modules.kernel_get_module_info_atomic('meta_owner'), 'meta'))
