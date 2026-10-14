# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 2.10 (CH-11): талоны конечной точки гасит тот, кто ими пользуется. `close()` — только флаг: запись
посреди многошагового `write_all` не рвётся закрытием из цикла; талон чтения, взятый между проверкой флага и началом
чтения, отпускается сразу, а не живёт в карантине навсегда."""

from kernel.acts import TalonError
from kernel.acts import names as act_names
from kernel.channels.endpoint import ActEndpoint
from tests._support import world
from tests.contract.kernel.process_rooms._support import ChannelsContractCase

#: Ребёнок, который читает stdin до конца и молчит: поток записи к нему открыт весь тест.
SILENT = (world.PYTHON, '-c', 'import sys; sys.stdin.buffer.read()')


class _Tripped:
    """Акт начала чтения с подножкой: после выдачи талона цикл закрывает точку — окно «проверил флаг, начал читать»."""

    def __init__(self, act, endpoint, seen):
        self._act, self._endpoint, self._seen = act, endpoint, seen

    def run(self, *args):
        result = self._act.run(*args)
        self._seen.append(result.value)
        self._endpoint.close()
        return result


class EndpointReleaseTest(ChannelsContractCase):
    def _endpoint(self, kernel):
        get = kernel.acts.kernel_get_act_atomic
        handles = get(act_names.PROC_SPAWN_ACT_NAME).run(SILENT, None, None).value
        self.addCleanup(lambda: get(act_names.PROC_KILL_ACT_NAME).run(handles.process, False))
        endpoint = ActEndpoint(kernel, read_talon=handles.stdout, write_talon=handles.stdin, chunk_size=4096,
                               owns_talons=True, name='release')
        return get, handles, endpoint

    def test_reader_talon_taken_after_close_is_released_at_once(self):
        kernel, _ = self.make_channels_kernel()
        get, handles, endpoint = self._endpoint(kernel)
        seen = []
        endpoint._begin = _Tripped(endpoint._begin, endpoint, seen)
        self.assertIsNone(endpoint.read_step(0.01))
        self.assertEqual(len(seen), 1)
        with self.assertRaises(TalonError):
            get(act_names.STDIO_READ_NEXT_SYNC_ACT_NAME).run(seen[0], 0.01)     # талон чтения погашен, не висит

    def test_close_is_a_flag_and_each_side_is_released_by_its_user(self):
        kernel, _ = self.make_channels_kernel()
        get, handles, endpoint = self._endpoint(kernel)
        endpoint.close()
        endpoint.write_all(b'0905')                       # поток записи не погашен закрытием из чужого потока
        endpoint.release_writer()
        with self.assertRaises(TalonError):
            get(act_names.STDIO_WRITE_SYNC_ACT_NAME).run(handles.stdin, b'x')
        endpoint.release_reader()
        with self.assertRaises(TalonError):
            get(act_names.STDIO_READ_BEGIN_SYNC_ACT_NAME).run(handles.stdout, 4096)
