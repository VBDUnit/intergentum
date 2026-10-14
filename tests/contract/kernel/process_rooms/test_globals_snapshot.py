# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 1.17 (CH-02): начальный слепок глобальных контейнерному ребёнку — служебная единица присоединения,
которая встаёт в очередь канала одной атомарной операцией: пары, кодирование и постановка под замком ядра. Запись,
сделанная между присоединением и слепком, сток журнала зеркалирует волной под тем же замком — у получателя слепок
стоит раньше волны, и итог переигрывания единиц по порядку равен живому значению. Раньше пары читались до `await`
кодирования, и волна о более новой записи вставала в очередь перед слепком со старым значением — ребёнок оставался
со старым навсегда."""
from kernel.channels.kinds import GlobalsSnapshot
from kernel.globals import MIRROR_WAVE
from kernel.transport import KIND_OBJECT
from tests.contract.kernel.process_rooms._support import ChannelsAsyncContractCase, Peer, as_module

NAME = 'snapshot_race_1992'


def _is_snapshot(unit):
    return unit.kind == KIND_OBJECT and isinstance(unit.value, GlobalsSnapshot)


class GlobalsSnapshotOrderTest(ChannelsAsyncContractCase):
    def _replay(self, units):
        """Состояние получателя по единицам в порядке прихода: слепок — все пары, волна — одно имя."""
        state = {}
        for unit in units:
            if _is_snapshot(unit):
                state.update({entry[0]: entry[1] for entry in unit.value.pairs})
            elif Peer.is_wave(unit, MIRROR_WAVE):
                payload = unit.value.payload
                if payload['deleted']:
                    state.pop(payload['name'], None)
                else:
                    state[payload['name']] = payload['value']
        return state

    async def test_the_snapshot_queued_right_after_a_write_precedes_the_wave_of_that_write(self):
        kernel, _ = self.make_channels_kernel()
        channel, peer = self.world(kernel)
        with as_module('writer'):
            kernel.globals.kernel_global_set_atomic(NAME, 'first')
        self.assertIsNotNone(await peer.next_unit_async(lambda unit: Peer.is_wave(unit, MIRROR_WAVE)))
        with as_module('writer'):
            kernel.globals.kernel_global_set_atomic(NAME, 'second')   # сток журнала ещё не бежал: волна впереди
        size = kernel.channels.kernel_send_globals_snapshot_atomic(channel)
        self.assertGreater(size, 0)
        units = [unit for unit in await peer.units_async(0.5) if _is_snapshot(unit) or Peer.is_wave(unit, MIRROR_WAVE)]
        self.assertEqual([_is_snapshot(unit) for unit in units], [True, False],
                         'слепок встал в очередь раньше волны о записи, сделанной до него')
        self.assertEqual({entry[0]: entry[1] for entry in units[0].value.pairs}[NAME], 'second', 'слепок несёт значение на момент постановки')
        self.assertEqual(self._replay(units)[NAME], kernel.globals.kernel_global_get_atomic(NAME))
        self.assert_no_warnings(kernel)

    async def test_store_local_names_are_filtered_by_the_receiver_not_the_sender(self):
        kernel, _ = self.make_channels_kernel()
        channel, peer = self.world(kernel)
        with as_module('writer'):
            kernel.globals.kernel_global_set_atomic(NAME, 'value')
        kernel.channels.kernel_send_globals_snapshot_atomic(channel)
        snapshot = await peer.next_unit_async(_is_snapshot)
        pairs = {entry[0]: entry[1] for entry in snapshot.value.pairs}
        self.assertEqual(pairs[NAME], 'value')
        self.assertEqual(pairs, dict(kernel.globals.kernel_global_get_pairs_atomic()), 'все пары, как у менеджера')
        self.assert_no_warnings(kernel)
