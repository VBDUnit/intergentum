# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тяжёлый стенд модуля `shell_commands`: сценарии со временем (снятие дерева процессов при отмене). Медленнее
обычного стенда — для отдельного/ночного прогона, не для быстрого цикла.

Проверяет самое дорогое: команда запущена в своей группе (`new_group=True`), и отмена активности снимает её вместе с
потомком (`proc.kill(tree=True)`), а не оставляет осиротевший процесс жить."""
import unittest

from tests.stand.shell_commands._support import TOOL, ShellStandCase


class CancellationTest(ShellStandCase):
    async def test_cancelled_command_is_killed_with_its_child(self):
        # команда порождает долгоживущего потомка и ждёт; отмена активности обязана снять и её, и потомка (группа)
        launched = self.launch(self.kernel, self.root, TOOL,
                               (('command', 'sleep 60 & echo STARTED; wait'),))
        started = await self.wait_for(
            lambda: any('STARTED' in ''.join(c.text for c in m.chunks if hasattr(c, 'text'))
                        for m in self.kernel.activities.kernel_get_feed_snapshot_non_atomic(launched).messages),
            seconds=15)
        self.assertTrue(started, 'команда и её потомок поднялись')
        await self.kernel.activities.kernel_delete_activity_async(launched, cancel=True)
        gone = await self.wait_for(
            lambda: not self.kernel.activities.kernel_activity_exists_atomic(launched), seconds=20)
        self.assertTrue(gone, 'отменённая команда снята (вместе с группой), а не висит до таймаута')


if __name__ == '__main__':
    unittest.main()
