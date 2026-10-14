# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Записка `design_bootstrap_and_run.md` §2.1–§2.2: байты внешней среды — параметр запуска ядра (пара функций хозяина:
прочитать до N байт со сроком, записать байты); канал вверх ходит по ним только приватными актами `environment.*`;
функций нет — канала вверх нет. Режимов «программа / библиотека» у ядра нет: разница — что хозяин дал параметром."""
from kernel.acts import ACT_RUN_BEFORE, ActNotRegisteredError
from kernel.acts import names as act_names
from kernel.channels import EnvironmentIO, UplinkSpec
from kernel.events import FORM_SYNC
from sync.atomic import Atomic
from tests.contract.kernel.process_rooms._support import (ChannelsContractCase, Peer, as_module, environment_of,
                                                          memory_endpoint_pair, wait_until)

ENVIRONMENT_ACTS = (act_names.ENVIRONMENT_READ_ACT_NAME, act_names.ENVIRONMENT_WRITE_ACT_NAME,
                    act_names.ENVIRONMENT_CLOSE_WRITE_ACT_NAME)


def _shadow(path, data):
    raise AssertionError('затенить акт среды модулю нельзя')


class EnvironmentIOTest(ChannelsContractCase):
    def test_the_uplink_rides_the_host_functions_through_private_environment_acts(self):
        kernel, peer = self.make_channels_kernel(uplink='native')
        writes = Atomic(0)

        def count(payload):
            if payload.act == act_names.ENVIRONMENT_WRITE_ACT_NAME:
                writes.increment()
        kernel.events.kernel_subscribe_atomic(ACT_RUN_BEFORE, count, FORM_SYNC)
        kernel.channels.kernel_broadcast_atomic('test.env_wave', 1992)
        self.assertIsNotNone(peer.next_unit(lambda unit: Peer.is_wave(unit, 'test.env_wave')), 'волна дошла до собеседника')
        self.assertTrue(wait_until(lambda: writes.get() >= 1), 'байты ушли актом environment.write')

    def test_environment_acts_are_invisible_to_modules(self):
        kernel, _peer = self.make_channels_kernel(uplink='native')
        with as_module('alpha'):
            self.assertEqual(kernel.acts.kernel_find_acts_atomic('environment.*', 10), ())
            for name in ENVIRONMENT_ACTS:
                with self.subTest(act=name), self.assertRaises(ActNotRegisteredError):
                    kernel.acts.kernel_shadow_act_atomic(name, _shadow)

    def test_without_host_functions_there_is_no_uplink(self):
        kernel, peer = self.make_channels_kernel()
        self.assertIsNone(peer)
        self.assertIsNone(kernel.channels.uplink)

    def test_the_launch_parameter_is_checked(self):
        with self.assertRaises(TypeError):
            UplinkSpec('native', environment=object())
        with self.assertRaises(TypeError):
            EnvironmentIO(read='не функция', write=print)
        kernel_side, _peer_side = memory_endpoint_pair('check')
        spec = UplinkSpec('native', environment=environment_of(kernel_side))
        self.assertEqual(spec.protocol, 'native')
