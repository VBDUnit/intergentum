# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §3 1.15а п.8–9 (записка §1.8; 006 «поточная тропа»): инвариант реестра таймаутов при старте; поточная тропа
живёт в `kernel/world_lock/ack_thread.py`, и этот файл обходится без голых примитивов потоков — исключение линтера ему
не понадобилось; подсистема стоит в порядке сборки после комнат."""
import os

from kernel.kernel import Kernel
from kernel.settings import KernelSettings
from tests._support import world
from tests.base import ROOT, FmaosTestCase
from tools.lint import core, rules_imports


class TimeoutRegistryTest(FmaosTestCase):
    def test_self_release_must_outlive_deadline_plus_waits(self):
        with self.assertRaises(ValueError) as caught:
            KernelSettings(world_lock_grant_deadline=1.0, world_lock_ack_deadline=0.5, world_lock_expiry_margin=0.5,
                           world_lock_self_release=1.5)
        text = str(caught.exception)
        for name in ('world_lock_self_release', 'world_lock_grant_deadline', 'world_lock_ack_deadline',
                     'world_lock_expiry_margin'):
            self.assertIn(name, text, 'отказ называет все четыре настройки и формулу')

    def test_defaults_satisfy_the_invariant_and_each_is_positive_seconds(self):
        settings = KernelSettings()
        self.assertGreater(settings.world_lock_self_release,
                           settings.world_lock_grant_deadline + settings.world_lock_ack_deadline
                           + settings.world_lock_expiry_margin)
        for name in ('world_lock_grant_deadline', 'world_lock_expiry_margin', 'world_lock_ack_deadline',
                     'world_lock_self_release'):
            with self.assertRaises(ValueError):
                KernelSettings(**{name: 0})


class LayoutTest(FmaosTestCase):
    def test_ack_thread_file_exists_and_needs_no_bare_thread_primitives(self):
        path = os.path.join(ROOT, rules_imports.WORLD_LOCK_ACK_THREAD)
        self.assertTrue(world.exists(path), 'поточная тропа — в узаконенном файле')
        as_elsewhere = core.parse(path, 'kernel/lock.py', 'kernel')
        self.assertEqual([v.format() for v in rules_imports.RULE_THREADS.check(as_elsewhere)], [],
                         'тропа написана примитивами слоя sync: исключение линтера ей не нужно')

    def test_lock_has_one_mailbox_mechanism_not_two(self):
        """ТЗ 1.15е §5 п.5: ящик инициатора и ожидание гранта — ящик запросов менеджера каналов; своих копий у лока нет."""
        import kernel.world_lock.ack_thread as ack_thread
        import kernel.world_lock.manager as manager
        for module in (ack_thread, manager):
            self.assertFalse(hasattr(module, 'AckCollector'), 'AckCollector удалён, не продублирован')
        source = world.open_file(manager.__file__, encoding='utf-8').read()
        for name in ('_pending', '_collector', 'AckCollector', 'send_wave'):
            self.assertNotIn(name, source, f'{name}: у лока нет своей копии механизма ящика или волн')

    def test_world_lock_subsystem_starts_after_rooms_and_before_rules(self):
        names = [name for name, _ in Kernel.SUBSYSTEMS]
        self.assertIn('world_lock', names)
        self.assertLess(names.index('rooms'), names.index('world_lock'))
        self.assertLess(names.index('world_lock'), names.index('rules'))
