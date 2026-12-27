# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Check the real worker's value as well as messages delivered through the tool."""
from unittest.mock import patch

from kernel.entities.chunks import BinaryChunk


class SnapshotChecks:
    async def snapshots(self, packages, script, *, returning=False):
        await self.catalog_ready()
        from modules.typhon_heavy.lib import typhon_heavy as lib
        execute = lib.run_async
        results = []

        async def watch(*args, **kwargs):
            result = await execute(*args, **kwargs)
            results.append(result)
            return result

        with patch.object(lib, 'run_async', watch):
            messages, answer = await self.call(script=script, packages=packages, paths=f'{self.work} rw')
        self.assertEqual(len(results), 1, self.text_of(answer)[:700])
        self.result = results[0]
        self.assertTrue(self.result.ok, self.text_of(answer)[:700])
        self.assertEqual(self.script_output(answer, 'value'), [] if returning else ['done'])
        self.preview = self.local_prints(messages)
        chunks = [c for m in messages if self.meta_of(m, 'forward_group') for c in m.chunks]
        files = [c for c in self.preview + chunks if isinstance(c, BinaryChunk)]
        self.assertEqual(len(files), len(set(c.id for c in files)))
        self.contents = {c.id: bytes(await c.read_all_async()) for c in files}
        return chunks

    def payload(self, chunk):
        self.assertIsInstance(chunk, BinaryChunk, getattr(chunk, 'text', ''))
        return self.contents[chunk.id]

    def matches(self, chunk, value):
        self.assertEqual((self.payload(chunk), chunk.type_hint, chunk.extension), value)

    async def routes(self, package, setup, extension):
        """Compare every channel in the same run, without assuming deterministic ZIP dates across runs."""
        for final in ('exit(obj)', 'obj', '{"items": [obj, obj]}'):
            with self.subTest(package=package, extension=extension, final=final):
                script = (setup + '\nprint(obj, end="")\n'
                          'publish_result(obj, obj, sep="", end="")\n' + final)
                chunks = await self.snapshots(package, script, returning=True)
                self.assertEqual(len(self.preview), 1)
                self.assertEqual(len(chunks), 2)
                value = self.result.value
                if isinstance(value, dict):
                    value, alias = value['items']
                    self.assertEqual(alias, value)
                self.assertEqual(value[2], extension)
                for chunk in [*chunks, *self.preview]:
                    self.matches(chunk, value)
