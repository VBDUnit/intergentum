# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пауза, пришедшая зеркалом (ТЗ 1.15з §2.1–2.2; канон 040 §5: контейнеры видят паузу зеркалированием, с лагом
канала): у мира со своим хранилищем флаг `kernel_pause` — значение, применённое из волны. Процесс сам замечает его
переходы: рабочие часы стоят с того момента, как пауза доехала, ждущие снятия отпускаются, когда доехало снятие.
Контейнер на настоящем докере здесь изображает волна от чужого хранилища — тот же путь применения."""
import asyncio

from kernel.globals import MIRROR_WAVE, mirror_wave_payload
from tests._support.messages import token_bytes
from tests.contract.kernel.process_rooms._support import ChannelsAsyncContractCase, Wave, wait_until_async

#: Чужое хранилище-источник (корень дерева за каналом).
FOREIGN = ('fm_foreign_1992', 1992, 905)
POLL = 0.05


def _wave(name, value, generation):
    return Wave(token_bytes(), MIRROR_WAVE, mirror_wave_payload(FOREIGN, name, value, False, generation=generation))


def work(kernel):
    return kernel.acts.kernel_get_act_atomic('sys.time.work').run().value


class PauseByMirrorTest(ChannelsAsyncContractCase):
    async def test_a_mirrored_pause_stops_the_work_clock_and_a_mirrored_resume_releases_the_waiters(self):
        kernel, _ = self.make_channels_kernel(globals_pause_poll_period=POLL)
        _child, peer = self.world(kernel)
        peer.send_object(_wave('kernel_pause', True, 1))
        self.assertTrue(await wait_until_async(kernel.globals.kernel_is_world_paused_atomic), 'пауза доехала волной')
        waiter = asyncio.ensure_future(kernel.globals.kernel_wait_world_resumed_async())
        await asyncio.sleep(POLL * 3)                     # наблюдатель заметил переход
        stood_from = work(kernel)
        await asyncio.sleep(0.5)
        self.assertLess(work(kernel) - stood_from, POLL, 'рабочие часы стоят с того момента, как пауза доехала')
        self.assertFalse(waiter.done())
        peer.send_object(_wave('kernel_pause', False, 2))
        await asyncio.wait_for(waiter, 2.0)
        resumed_at = work(kernel)
        await asyncio.sleep(POLL * 4)
        self.assertGreater(work(kernel) - resumed_at, POLL * 3, 'после снятия часы идут')
