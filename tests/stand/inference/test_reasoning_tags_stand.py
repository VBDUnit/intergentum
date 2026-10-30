# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Размышления тегами в тексте ответа (ТЗ 2.2д §4): разбор — у модуля, один на все семейства. Ответ начинается с
`<think>` — до `</think>` поле `thinking`; пришёл только закрывающий (открывающий стоит в шаблоне запроса, qwen) —
уже записанное становится размышлением; тег рвётся между порциями; провайдер прислал размышление полем — теги не
трогаются. Класс — на копии модуля, загруженной стендом; путь до ленты — на дамми."""
import importlib

from tests.stand.inference._support import InferenceStandCase


def content(text):
    return {'kind': 'text', 'field': 'content', 'text': text}


def thinking(text):
    return {'kind': 'text', 'field': 'thinking', 'text': text}


class ReasoningTagsTest(InferenceStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.tags = importlib.import_module('modules.inference.pipeline.reasoning_tags')

    def run_portions(self, *portions, names=('think',)):
        splitter = self.tags.ReasoningTags(names)
        out = []
        for portion in portions:
            out += splitter.feed(list(portion))
        return self.glued(out + splitter.flush())

    @staticmethod
    def glued(events):
        """Соседние тексты одного поля — склеены (как их склеивает писатель ответа); прочие события — как есть."""
        out = []
        for event in events:
            if event.get('kind') == 'text' and out and out[-1].get('kind') == 'text' \
                    and out[-1]['field'] == event['field']:
                out[-1] = dict(out[-1], text=out[-1]['text'] + event['text'])
            elif event.get('kind') != 'text' or event['text']:
                out.append(dict(event))
        return out

    async def test_an_opening_tag_makes_reasoning(self):
        self.assertEqual(self.run_portions([content('<think>hmm, cat</think>\n\nIt is a cat.')]),
                         [thinking('hmm, cat'), content('It is a cat.')])

    async def test_leading_whitespace_before_the_tag(self):
        self.assertEqual(self.run_portions([content('\n <think>a</think>b')]), [thinking('a'), content('b')])

    async def test_tags_torn_between_portions(self):
        self.assertEqual(self.run_portions([content('<thi')], [content('nk>ab')], [content('c</th')],
                                           [content('ink>')], [content('done')]),
                         [thinking('abc'), content('done')])

    async def test_a_lonely_closing_tag_retags_what_was_written(self):
        out = self.run_portions([content('hmm, ')], [content('a cat')], [content('</think>It is a cat.')])
        self.assertEqual(out, [content('hmm, a cat'), {'kind': 'retag', 'field': 'thinking'}, content('It is a cat.')],
                         'записанное — в размышление')

    async def test_a_lonely_closing_tag_in_the_first_portion_needs_no_retag(self):
        self.assertEqual(self.run_portions([content('hmm</think>ok')]), [thinking('hmm'), content('ok')])

    async def test_provider_reasoning_field_turns_tags_off(self):
        events = [thinking('real'), content('<think>not mine</think>')]
        self.assertEqual(self.run_portions(events), [thinking('real'), content('<think>not mine</think>')])

    async def test_text_without_tags_is_untouched(self):
        self.assertEqual(self.run_portions([content('plain <b>')], [content(' answer')]),
                         [content('plain <b> answer')])

    async def test_an_unclosed_tag_is_reasoning_to_the_end(self):
        self.assertEqual(self.run_portions([content('<think>still thin')], [content('king')]),
                         [thinking('still thinking')])

    async def test_a_tool_call_ends_the_watch(self):
        call = {'kind': 'tool_call', 'id': 'c1', 'name': 'read_file', 'arguments': {}}
        self.assertEqual(self.run_portions([content('look'), call], [content('</think>')]),
                         [content('look'), call, content('</think>')])

    async def test_no_names_no_parsing(self):
        self.assertEqual(self.run_portions([content('<think>a</think>b')], names=()),
                         [content('<think>a</think>b')])


class TaggedAnswerTest(InferenceStandCase):
    """Путь до ленты: размышление тегами — отдельный чанк `thinking`, как у провайдера с полем."""
    SCRIPT = ([{'content': '<think>it is a cat</think>\n\nA cat.'}],)

    async def test_the_answer_has_a_thinking_chunk(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        chunks = self.answers(agent)[0].chunks
        self.assertEqual([(self.field_of(c), c.text) for c in chunks], [('thinking', 'it is a cat'),
                                                                       ('content', 'A cat.')])
        self.assertEqual(self.chunk_meta(chunks[0], 'inference.provider_stamp'), 'dummy/dummy-model')


class LonelyClosingTagTest(InferenceStandCase):
    """Открывающий тег в шаблоне запроса: в ответ приходит только закрывающий — записанное становится размышлением."""
    OVERRIDES = {('generation', 'chunk_tokens'): 2}
    SCRIPT = ([{'content': 'it is surely a cat </think> A cat.'}],)

    async def test_written_content_becomes_thinking(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        chunks = self.answers(agent)[0].chunks
        self.assertEqual([self.field_of(c) for c in chunks], ['thinking', 'content'])
        self.assertEqual(chunks[0].text.strip(), 'it is surely a cat')
        self.assertEqual(chunks[1].text.strip(), 'A cat.')
