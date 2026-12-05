# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""curl semantics over the words classified by the real SafeShell flag parser."""
from pathlib import Path
import unittest

from modules.safe_shell import host as integration
from modules.safe_shell.lib.safeshell import declaration, flags, host_default
from tests.base import ROOT


class CurlPlanTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        integration._library_alias()
        cls.command = host_default.load_command_file(str(Path(ROOT) / 'modules/net/.safe_shell/curl.py'))
        cls.declaration = declaration.declaration_of(cls.command.Curl)

    def plan(self, *args):
        words = flags.parse_arguments(self.declaration, [flags.Argument(s) for s in args]).written
        return self.command.plan(words, lambda p: '/test/' + p)

    def test_scopes_and_per_url_outputs(self):
        plan = self.plan('http://a/1', 'https://b/2', '-o', 'one', '-O', '-H', 'X-Demo: yes',
                         '--next', '-I', 'http://a/3', '-sS')
        first, second = plan.groups
        self.assertEqual([j.output for j in first], ['/test/one', '/test/2'])
        self.assertEqual([j.headers for j in first], [{'x-demo': 'yes'}] * 2)
        self.assertEqual(second[0].headers, {})
        self.assertTrue(second[0].head)
        self.assertTrue(all(j.silent and j.show_error for j in first + second))
        with self.assertRaisesRegex(self.command.CurlError, 'one transfer'):
            plan.single()

    def test_invalid_before_io(self):
        for args in [('-w', '%{typo}'), ('-H', 'X-One: x', '-H', 'X-One: y'),
                     ('-m', '-1'), ('--connect-timeout', 'nan'), ('-I', '-d', 'value'),
                     ('-o', 'one', '-o', 'two'), ('-H', 'Bad: x\r\ny')]:
            with self.subTest(args=args), self.assertRaises(self.command.CurlError):
                self.plan('https://host', *args)

    def test_binary_and_text_form_sources_and_exact_limit(self):
        class Files:
            def read(self, path, offset, size):
                assert path == 'input' and offset == 0
                return b'a\r\n\0b'[:size]

        for form, expected in [('--data-binary', b'a\r\n\0b'), ('-d', b'ab'),
                               ('--data-raw', b'@input')]:
            job = self.plan('https://host', form, '@input').single()
            self.assertEqual(self.command.payload(job, b'', Files(), 6), expected)
        job = self.plan('https://host', '--data-binary', '@-').single()
        self.assertEqual(self.command.payload(job, b'123', Files(), 3), b'123')
        with self.assertRaisesRegex(self.command.CurlError, 'limit'):
            self.command.payload(job, b'1234', Files(), 3)

    def test_get_encoding_and_output_limits(self):
        job = self.plan('-G', '--data-urlencode', 'q=а &', 'http://host/?a=b#f').single()
        self.assertEqual(self.command.payload(job, b'', None, 100), b'')
        self.assertEqual(job.url, 'http://host/?a=b&q=%D0%B0%20%26#f')
        job = self.plan('-i', '-D', '-', 'http://host').single()
        observed = self.command.Observations(job.url, 200)
        with self.assertRaisesRegex(self.command.CurlError, 'buffer'):
            self.command.finish(None, job, observed, b'head', b'body', 11)
        self.assertEqual(self.command.finish(None, job, observed, b'head', b'body', 12)['stdout'], b'headheadbody')


class DriverTest(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        integration._library_alias()
        cls.curl = host_default.load_command_file(str(Path(ROOT) / 'modules/net/.safe_shell/curl.py'))

    async def drive(self, job, replies, limit=50, body=b''):
        from types import SimpleNamespace
        self.opened, self.closed = [], []

        async def run(name, *args):
            if name.endswith('.begin'):
                self.opened.append(args[:4])
                code, location, data = replies[len(self.opened) - 1]
                value = dict(status=code, headers={'location': location} if location else {},
                             talon=len(self.opened), head_bytes=b'')
            elif name.endswith('.next'):
                value = {'data': replies[args[0]-1][2], 'done': True}
            else:
                self.closed.append(args[0])
                value = None
            return SimpleNamespace(value=value)

        def lookup(name):
            return SimpleNamespace(run_async=lambda *args: run(name, *args))
        system = SimpleNamespace(module=SimpleNamespace(kernel_get_act_atomic=lookup))
        obs = self.curl.Observations(job.url)
        return await self.curl.receive(system, job, lambda: body, limit, obs)

    async def test_redirect_releases_old_exchange_and_drops_foreign_credentials(self):
        job = self.curl.Transfer(url='http://one/a', headers={'authorization': 'example', 'cookie': 'a=1'},
                                 data=[('data', 'a=1')], follow=True)
        replies = [(302, 'https://two/b', b''), (200, '', b'done')]
        _, result = await self.drive(job, replies, body=b'a=1')
        self.assertEqual(result, b'done')
        self.assertEqual([x[0] for x in self.opened], ['POST', 'GET'])
        self.assertEqual(self.opened[-1][2:], ({}, b''))
        self.assertEqual(self.closed, [1, 2])

    async def test_307_cross_origin_stops_before_upload(self):
        job = self.curl.Transfer(url='https://one/a', data=[('data', 'a=1')], follow=True)
        with self.assertRaisesRegex(self.curl.CurlError, 'different redirect origin'):
            await self.drive(job, [(307, 'https://two/b', b'')], body=b'a=1')
        self.assertEqual(len(self.opened), 1)
        self.assertEqual(self.closed, [1])

    async def test_last_chunk_respects_limit_and_releases_ticket(self):
        job = self.curl.Transfer(url='http://one/a')
        _, result = await self.drive(job, [(200, '', b'123')], limit=3)
        self.assertEqual(result, b'123')
        with self.assertRaisesRegex(self.curl.CurlError, 'buffer'):
            await self.drive(job, [(200, '', b'1234')], limit=3)
        self.assertEqual(self.closed, [1])

    async def test_driver_can_consume_input_after_a_reply_and_choose_a_destination(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import Mock

        checked = []
        output = {}
        files = SimpleNamespace(check_write=checked.append, write=output.__setitem__)
        system = SimpleNamespace(files=files)
        for cancel in (False, True):
            with self.subTest(cancel=cancel):
                job = self.curl.Transfer(url='http://one/a')
                observed = self.curl.Observations(job.url)
                request_body = Mock(side_effect=[b'one-shot'])
                released = []

                async def driver(context, transfer, read_input, limit, observation):
                    try:
                        observation.status = 202      # The first exchange selects the output.
                        transfer.output = '/chosen-by-response'
                        self.assertEqual(read_input(), b'one-shot')
                        if cancel:
                            raise asyncio.CancelledError
                        observation.status = 200     # The second exchange completes the operation.
                        return b'', b'complete'
                    finally:
                        released.append(True)

                output.clear()
                checked.clear()
                call = self.curl.execute_transfer(system, job, request_body, 50, observed, driver)
                if cancel:
                    with self.assertRaises(asyncio.CancelledError):
                        await call
                    self.assertEqual((checked, output), ([], {}))
                else:
                    self.assertEqual((await call)['code'], 0)
                    self.assertEqual(checked, ['/chosen-by-response'])
                    self.assertEqual(output, {'/chosen-by-response': b'complete'})
                self.assertEqual(released, [True])
                request_body.assert_called_once_with()
