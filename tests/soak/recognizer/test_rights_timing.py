# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Замер восхождения за правами (ТЗ 2.3 §5 «Производительность»): лента 9050 сообщений у каждого из пяти поколений
родословной; вызов из самого глубокого — синхронный обработчик ищет запрет по всей родословной и сильное право в
своей ленте под замком ядра. Только под `--slow`.

Замер 21.10 на машине разработки: 1,1 с под замком на 5 × 9050 (линейно, около 24 мкс на сообщение родословной;
отладочный режим примитивов на цифру не влияет). Время — почти целиком дверь ядра восходящего поиска
(`kernel_collect_messages_ascending_atomic`: чтение меты каждого сообщения под замком меты); распознаватель зовёт её один
раз на вызов. Порог — с запасом над замером; что такое время под замком допустимо — вопрос архитектору в отчёте захода."""
from tests._support import world
from tests.stand.recognizer._support import RecognizerStandCase

FEED = 9050
DEPTH = 5
CALL = '<tool_call>{"name": "read_file", "arguments": {"path": "a.txt"}}</tool_call>'
#: Потолок одной синхронной операции «вызов — ответ» на такой родословной, с (замер — 1,1 с).
CEILING = 3.0


class RightsTimingTest(RecognizerStandCase):
    async def test_call_in_a_deep_lineage_of_long_feeds(self):
        self.register_tool('read_file')
        self.register_tool('sub_agent', arguments=())
        chain = [self.agent()]
        for _ in range(DEPTH - 1):
            chain.append(self.child(chain[-1]))
        for activity_id in chain:
            for index in range(FEED):
                self.say(activity_id, f'реплика {index}', author=self.root)
        self.right(chain[-1], 'read_file')
        started = world.perf_counter()
        self.say(chain[-1], CALL)
        elapsed = world.perf_counter() - started
        self.assertLess(elapsed, CEILING)
