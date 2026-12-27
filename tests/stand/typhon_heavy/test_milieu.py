# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Nested calculations in a real tool, including the two output destinations."""
from tests.stand.typhon_heavy._support import HeavyStandCase


class ModelStand(HeavyStandCase):
    def channels(self, feed):
        return self.contents(self.local_prints(feed)), self.contents(self.published(feed))

    async def test_native_model(self):
        await self.catalog_ready()
        model = 'print("inner", end="")\npublish_result(b"data", end="")\nn * 7'
        program = 'print(probe.calculate(%r), end="")\nprobe.generate("out = 13")' % model
        feed, answer = await self.call(packages='FileProbe', script=program)
        self.assertEqual(self.script_output(answer, 'value'), ['13'], self.text_of(answer))
        self.assertEqual(self.channels(feed), (['inner', '42'], [b'data']))

    async def test_output_guard_covers_both_channels(self):
        await self.catalog_ready()
        for outer in ('print', 'publish_result'):
            for inner in ('print', 'publish_result'):
                with self.subTest(outer=outer, inner=inner):
                    # An attempted write cannot steal a message from either channel.
                    probe = ("model:try:\n    %s('wrong')\nexcept RuntimeError:\n    x = 6\nx * 7" % inner)
                    script = ('stamp.as_mode(%r)\n%s("first", stamp, "last", sep="|", end="")\n'
                              'print("ok", end="")\npublish_result("sent", end="")\n"done"' % (probe, outer))
                    feed, answer = await self.call(packages='FileProbe', script=script)
                    self.assertEqual(self.script_output(answer, 'value'), ['done'], self.text_of(answer))
                    parts = ['first', '|', '42', '|', 'last']
                    expected = ((parts + ['ok'], ['sent']) if outer == 'print'
                                else (['ok'], parts + ['sent']))
                    self.assertEqual(self.channels(feed), expected)

    async def test_uncaught_inner_write_does_not_poison_next_message(self):
        await self.catalog_ready()
        mode = 'model:publish_result("wrong")'
        script = ('stamp.as_mode(%r)\ntry:\n    print(stamp)\nexcept RuntimeError:\n'
                  '    publish_result("recovered", end="")\n"done"') % mode
        feed, answer = await self.call(packages='FileProbe', script=script)
        self.assertEqual(self.script_output(answer, 'value'), ['done'], self.text_of(answer))
        self.assertEqual(self.channels(feed), ([], ['recovered']))

    async def test_ordinary_model_exit_does_not_commit_partial_output(self):
        await self.catalog_ready()
        script = 'stamp.as_mode("model:exit(73)")\npublish_result(stamp)\n0'
        feed, answer = await self.call(packages='FileProbe', script=script)
        self.assertEqual(self.script_output(answer, 'value'), ['73'], self.text_of(answer))
        self.assertEqual(self.channels(feed), ([], []))
