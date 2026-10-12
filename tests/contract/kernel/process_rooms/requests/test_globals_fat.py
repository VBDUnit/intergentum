# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15е §3 п.11 (§2.11; вердикт §8 п.1): заявка корню на толстый кусок — запрос `globals.fat` адресно корню
хранилища; поточный обработчик корня кладёт заявку во входящие с отложенным ответчиком, фон корня отвечает статусом,
обслужив её (кусок — на доске в сегменте); повтор той же заявки — «в работе»; чужое хранилище — ошибка в ответе;
настройки `globals_request_resend` больше нет. Ребёнок без маршрута к корню — честный отказ (`test_processes`
менеджера глобальных); настоящий ребёнок процессной комнаты — стенд `tests/stand/process_rooms/`."""
from kernel import system_acts
from kernel.globals.model import (FAT_ANSWER_PENDING, FAT_ANSWER_READY, FAT_REQUEST, KEY_NEED, KEY_PID, KEY_STORE,
                                  KEY_TOKEN, store_root_identity)
from tests.contract.kernel.kernel_lock_and_context._support import settings
from tests.contract.kernel.process_rooms.requests._support import (PROTOCOL_NATIVE, RequestsAsyncContractCase,
                                                                   SCOPE_WORLD, identity, is_reply, request,
                                                                   wait_until_async)

NEED = 200 * 1024
A = identity(201)


class FatRequestTest(RequestsAsyncContractCase):
    def _kernel(self):
        return self.make_requests_kernel(uplink=PROTOCOL_NATIVE, globals_maintenance_period=0.05)

    def _request(self, kernel, need=NEED, store=None):
        store = tuple(store) if store is not None else tuple(kernel.globals.store_identity)
        me = system_acts.pid()
        payload = {KEY_STORE: store, KEY_PID: me, KEY_TOKEN: system_acts.process_start_token(me), KEY_NEED: need}
        return request(FAT_REQUEST, scope=SCOPE_WORLD, target=store_root_identity(store), payload=payload,
                       initiator=A, deadline=3.0)

    async def test_root_serves_the_request_and_answers_ready_after_the_board_is_filled(self):
        kernel, up = self._kernel()
        self.assertEqual(store_root_identity(kernel.globals.store_identity), kernel.channels.world_identity,
                         'корень хранилища — этот мир: pid корня есть в идентичности хранилища')
        req = self._request(kernel)
        up.send_object(req)
        answer = (await up.next_unit_async(lambda u: is_reply(u, req.request_id), 10.0)).value
        self.assertIsNone(answer.error, answer.error)
        self.assertEqual(answer.result, FAT_ANSWER_READY)
        again = self._request(kernel)
        up.send_object(again)
        answer = (await up.next_unit_async(lambda u: is_reply(u, again.request_id), 10.0)).value
        self.assertEqual(answer.result, FAT_ANSWER_PENDING, 'повтор той же заявки — слот уже есть, кусок на доске')
        self.assert_no_warnings(kernel)

    async def test_foreign_store_is_refused_in_the_reply(self):
        kernel, up = self._kernel()
        foreign = ('segment-foreign', 1992, 905)
        req = self._request(kernel, store=foreign)
        req = request(FAT_REQUEST, scope=SCOPE_WORLD, target=kernel.channels.world_identity, payload=req.payload,
                      initiator=A, deadline=3.0)
        up.send_object(req)
        answer = (await up.next_unit_async(lambda u: is_reply(u, req.request_id), 10.0)).value
        self.assertIn('GlobalStoreStateError', answer.error)

    def test_resend_setting_is_gone(self):
        with self.assertRaises(TypeError):
            settings(globals_request_resend=1.0)
