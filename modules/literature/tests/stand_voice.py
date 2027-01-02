# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Opt in from the repository root with python -m unittest discover -s modules/literature/tests -p stand_voice.py -k test_real_calls."""
import re

from tests.stand.rights.scenario_stock_rights import StockRightsTest, TextChunk, as_module


class Workshop(StockRightsTest):
    async def install(self, agent, name):
        with as_module('tester'):
            await self.kernel.modules.kernel_call_module_function_async('roles', 'roles_set', agent, name)

    async def allowed(self, agent, tool, want=True, **args):
        with as_module('tester'):
            verdict = await self.kernel.modules.kernel_call_module_function_async(
                'recognizer', 'recognizer_check_tool_call_async', agent, tool, args)
        self.assertTrue(verdict['checked'], verdict)
        self.assertEqual(verdict['allowed'], want, (tool, args, verdict))

    async def invoke(self, agent, call, marker):
        def texts():
            return [c.text for msg in self.kernel.activities.kernel_get_feed_messages_non_atomic(agent)
                    for c in msg.chunks_non_atomic() if isinstance(c, TextChunk)]
        before = len(texts())
        self._post_call(agent, call)
        ok = await self.wait_for(lambda: any(marker in t for t in texts()[before:]))
        self.assertTrue(ok, [t[-380:] for t in texts()[-4:]])
        return next(t for t in texts()[before:] if marker in t)

    async def write(self, path, text):
        with as_module('tester'):
            chunk = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(text.encode('utf-8'))
            await self.kernel.modules.kernel_call_module_function_async(
                'files', 'write_binary_file_pf_async', chunk, path, True)

    async def test_real_calls(self):
        lead, writer, reader = self.caller, self.descendant, self.grand
        for agent, name in ((lead, 'author'), (writer, 'chapter_author'), (reader, 'reader')):
            await self.install(agent, 'literature.' + name)
        await self.invoke(lead, 'tool: load_skill\nskill_name: fiction-project', 'Keep the book resumable')
        for agent in (lead, writer):
            await self.invoke(agent, 'tool: load_skill\nskill_name: fiction-speech', 'Verify a saved page')
        await self.allowed(reader, 'load_skill', False, skill_name='fiction-speech')
        drafts = 'fiction/_drafts/my book/'
        manuscript, brief, card = (drafts + name for name in ('01.md', 'b1.md', 'v1.yaml'))
        source = 'fiction/my book/press/01.md'
        await self.write(brief, '@voices book.01 ru N L\nA conversation')
        for path in (manuscript, source):
            await self.write(path, '— Он дома?\n— Кто?')
        for agent in (writer, lead):
            await self.allowed(agent, 'fiction_voice_page', manuscript=manuscript, brief=brief)
            await self.allowed(agent, 'fiction_voice_page', False, manuscript=manuscript, brief=source)
            await self.allowed(agent, 'fiction_voice_page', False, manuscript=drafts+'../../secret.md', brief=brief)
        await self.allowed(reader, 'fiction_voice_page', False, manuscript=manuscript, brief=brief)
        await self.allowed(reader, 'read_file', False, path=card)
        args = f'manuscript: {manuscript}\nbrief: {brief}'
        window = await self.invoke(writer, 'tool: fiction_voice_page\n'+args, '⟦Он дома?⟧')
        revision = re.search(r'r[0-9a-f]{16}', window)[0]
        record = ('at: L1\nchoice: Asked directly.\nexit: No answer.\nnext: Will he tell her?\n'
                  'scenes:\n  - id: E01\n    voices: {N>L: [L1], L: [L2]}')
        params = dict(manuscript=manuscript, brief=brief, revision=revision, record=record)
        for agent in (writer, lead):
            await self.allowed(agent, 'fiction_voice_submit', **params, card=card)
        await self.allowed(reader, 'fiction_voice_submit', False, **params, card=card)
        for bad in (source, 'fiction/_reader/01.yaml', 'fiction/my book/notes/card.yaml', drafts+'v1.md'):
            await self.allowed(writer, 'fiction_voice_submit', False, **params, card=bad)
        receipt = await self.invoke(writer, f'tool: fiction_voice_submit\n{args}\nrevision: {revision}\n'
                                    f'card: {card}\nrecord: |\n  '+record.replace('\n', '\n  '), 'receipt: book.01@')
        pin = re.search(r'book\.01@[0-9a-f]{16}', receipt)[0]
        paths = '\n'.join([source, brief, card])
        for agent in (writer, reader):
            await self.allowed(agent, 'fiction_voice_check', False, files=paths, order=pin)
        await self.allowed(lead, 'fiction_voice_check', files=paths, order=pin)
        for bad in (source, brief, card):
            await self.allowed(lead, 'fiction_voice_check', False, files=paths.replace(bad, 'elsewhere/data'), order=pin)
        manifest = 'fiction/my book/press/manifest.md'
        await self.write(manifest, '# Test\n## Sources\n- 01.md\n')
        await self.allowed(lead, 'fiction_voice_check', files=paths, order=pin, manifest=manifest)
        await self.allowed(lead, 'fiction_voice_check', False, files=paths, order=pin, manifest='elsewhere/manifest.md')
        call = 'tool: fiction_voice_check\norder: '+pin+'\nfiles: |-\n  '+paths.replace('\n', '\n  ')
        call += '\nmanifest: '+manifest
        text = await self.invoke(lead, call, 'status: matched')
        self.assertIn('edition:', text)
        await self.allowed(lead, 'fiction_voice_check', files=paths, order=pin, focus='N', manifest=manifest)
        self.assertIn('personal: 2', text)
        self.assertNotIn('Will he tell her', text)
        await self.write(source, '— Он дома!\n— Кто?')
        await self.invoke(lead, call, 'status: unchecked')
