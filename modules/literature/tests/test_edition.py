# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock

from kernel.kernel import Kernel
from kernel.modules.model import FUNCTION_ASYNC
from modules.literature import main
from modules.literature.tools import voice
from modules.literature.voices import LIMIT


class Blob:
    def __init__(self, data):
        self.data = data
        self.size = len(data)

    async def read_all_async(self, limit):
        if self.size > limit:
            raise AssertionError('Oversized read')
        return memoryview(self.data)


class Store:
    kernel_load_yaml_non_atomic = Kernel.kernel_load_yaml_non_atomic
    kernel_dump_yaml_non_atomic = Kernel.kernel_dump_yaml_non_atomic

    def __init__(self):
        self.files = {}

        self.kernel_module_exists_atomic = Mock(return_value=True)
        self.kernel_get_module_public_functions_atomic = Mock(return_value=[
            SimpleNamespace(name=f, function_class=FUNCTION_ASYNC) for f in (voice.READ, voice.WRITE)])
        self.kernel_create_binary_chunk_from_bytes_atomic = Mock(side_effect=lambda data, **kw: Blob(data))
        self.kernel_call_module_function_async = self.file_call

    async def file_call(self, module, operation, *args):
        if operation == voice.READ:
            if args[0] not in self.files:
                raise FileNotFoundError(args[0])
            return Blob(self.files[args[0]])
        if module != 'files' or operation != voice.WRITE:
            raise AssertionError(operation)
        blob, path, overwrite = args
        if overwrite:
            raise AssertionError('Cards are immutable')
        if path in self.files:
            raise FileExistsError(path)
        self.files[path] = blob.data


class EditionTest(IsolatedAsyncioTestCase):
    def setUp(self):
        self.ctx = Store()

    async def unit(self, name='test.01', phrase='Он дома?', who='N>L', context='private'):
        source, brief, card = [name + suffix for suffix in ('.md', '.brief', '.yaml')]
        self.ctx.files[source] = ('— ' + phrase).encode('utf-8-sig')
        self.ctx.files[brief] = f'@voices {name} ru N L\nA conversation.'.encode()
        revision = (await voice.page(self.ctx, source, brief)).split()[1]
        record = dict(at='L1', choice='Asked.', exit='He leaves.', next='What now?',
                      scenes=[dict(id='E7', context=context, voices={who: [f'L{n+1}' for n in range(len(phrase.splitlines()))]})])
        params = dict(manuscript=source, brief=brief, revision=revision, card=card, record=self.ctx.kernel_dump_yaml_non_atomic(record))
        saved = await voice.submit(self.ctx, **params)
        return '\n'.join([source, brief, card]), saved['receipt'], params

    async def test_published_order_and_focus(self):
        one, a, _ = await self.unit()
        two, b, _ = await self.unit('test.02', 'Да!', 'N', 'public')
        three, c, _ = await self.unit('test.03', 'Где?', 'unknown')
        paths, order = '\n'.join([one, two, three]), ' '.join([a, b, c])
        report = await voice.check(self.ctx, paths, order, 'N')
        self.assertEqual(report['status'], 'matched')
        self.assertTrue(report['partial'])
        self.assertEqual(report['coverage']['unresolved'], 1)
        self.assertEqual(report['profiles']['N']['turns'], 2)
        self.assertEqual([x['context'] for x in report['by_context']], ['private', 'public'])
        self.assertEqual((await voice.check(self.ctx, paths, ' '.join([b, a, c])))['status'], 'unchecked')
        with self.assertRaisesRegex(ValueError, 'unique units'):
            await voice.check(self.ctx, paths, ' '.join([a, a, c]))
        with self.assertRaisesRegex(ValueError, 'per receipt'):
            await voice.check(self.ctx, one, order)
        with self.assertRaisesRegex(ValueError, 'Focus'):
            await voice.check(self.ctx, one, a, 'S')

    async def test_only_a_complete_press_list_can_receive_an_edition(self):
        one, a, _ = await self.unit()
        two, b, _ = await self.unit('test.02')
        manifest = 'fiction/book/press/manifest.md'
        names = ['fiction/book/press/01.md', 'fiction/book/press/02.md']
        for original, dest in zip([one, two], names):
            self.ctx.files[dest] = self.ctx.files[original.splitlines()[0]]
        first = one.replace('test.01.md', names[0])
        last = two.replace('test.02.md', names[1])
        both, order = first+'\n'+last, a+' '+b
        self.ctx.files[manifest] = b'# Title\n## Sources\n- 01.md\n- 02.md\n## Titles\n'
        self.assertNotIn('edition', await voice.check(self.ctx, both, order))
        for paths, pins in [(first, a), (last+'\n'+first, b+' '+a), (one+'\n'+two, order)]:
            check = await voice.check(self.ctx, paths, pins, manifest=manifest)
            self.assertEqual(check['status'], 'unchecked')
            self.assertNotIn('edition', check)
        report = await voice.check(self.ctx, both, order, manifest=manifest)
        self.assertEqual(len(report['edition']), 64)
        self.ctx.files[manifest] += b'New title'
        updated = await voice.check(self.ctx, both, order, manifest=manifest)
        self.assertNotEqual(report['edition'], updated['edition'])

    async def test_stale_content_brief_or_card(self):
        paths, pin, args = await self.unit()
        for key in ('manuscript', 'brief', 'card'):
            path = args[key]
            original = self.ctx.files[path]
            for bad in (original + b'!', b'\x00', b'', b'X'*(LIMIT+1)):
                with self.subTest(path=path, size=len(bad)):
                    self.ctx.files[path] = bad
                    report = await voice.check(self.ctx, paths, pin)
                    self.assertEqual(report['status'], 'unchecked')
                    self.assertNotIn('profiles', report)
                    self.assertNotIn('edition', report)
            self.ctx.files[path] = original
        self.ctx.files[args['brief']] += b' New witness.'
        with self.assertRaisesRegex(ValueError, 'Stale'):
            await voice.submit(self.ctx, **args)
        del self.ctx.files[args['brief']]
        self.assertEqual((await voice.check(self.ctx, paths, pin))['invalid'], 1)

    async def test_reorder_deletion_and_name_edit(self):
        pages, pin, params = await self.unit(phrase='Олег!\n— Кто?\n— Я.', who='N')
        for bad in ('— Кто?\n— Олег!\n— Я.', '— Олег!\n— Я.', '— Антон!\n— Кто?\n— Я.'):
            self.ctx.files[params['manuscript']] = bad.encode('utf-8-sig')
            self.assertEqual((await voice.check(self.ctx, pages, pin))['status'], 'unchecked')

    async def test_replay_and_corrected_attribution(self):
        files, pin, args = await self.unit()
        before = self.ctx.files.copy()
        repeat = await voice.submit(self.ctx, **args)
        self.assertEqual(repeat['receipt'], pin)
        self.assertEqual(before, self.ctx.files)
        args['record'] = args['record'].replace('N>L', 'L>N')
        with self.assertRaisesRegex(ValueError, 'exists'):
            await voice.submit(self.ctx, **args)
        args['card'] = 'other.yaml'
        replacement = (await voice.submit(self.ctx, **args))['receipt']
        self.assertNotEqual(replacement, pin)
        self.assertEqual((await voice.check(self.ctx, files, replacement))['status'], 'unchecked')
        report = await voice.check(self.ctx, files.replace('test.01.yaml', 'other.yaml'), replacement)
        self.assertIn('L', report['profiles'])
        self.assertNotIn('N', report['profiles'])

    async def test_restart_and_unload(self):
        files, pin, args = await self.unit()
        for name, params, expected in [('fiction_voice_page', dict(manuscript=args['manuscript'], brief=args['brief']), 'L1'),
                                       ('fiction_voice_submit', args, 'receipt:'),
                                       ('fiction_voice_check', dict(files=files, order=pin), 'status: matched')]:
            activity = SimpleNamespace(tool_name=name, arguments=params)
            restart = main.restore_tool_state(self.ctx, activity, None, [], None)
            self.assertIn(expected, await restart())
        ctx = Mock()
        main.init(ctx)
        main.unload(ctx)
        registered = [c.kwargs['name'] for c in ctx.kernel_register_tool_atomic.call_args_list]
        self.assertEqual(len(set(registered)), 4)
        self.assertEqual(registered[::-1], [c.args[0] for c in ctx.kernel_delete_tool_atomic.call_args_list])
