# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля защиты от зацикливаний, этап 4 (ТЗ `TZ_loop_guard_12_11` §3–§4, §14).

- Пересборка ленты (`rebuild`, П2 канона «Сверло» — сильнейшая ступень): хвост повтора вырезан, старая история
  сжата модулем сжатия политикой «против петель» (её loop_guard держит у себя и передаёт структурой); без модуля
  сжатия — сверло хвоста.
- Пломба-картинка (`fill_image`, П2 канона): котик из банка модуля с обёрткой; модель картинок не видит или банк пуст —
  длинная текстовая пломба.
- D8 (нечёткое сходство своих сообщений): только подозрение в журнал.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import shutil
import struct
import zlib

from kernel.entities.meta import AREA_GLOBAL
from tests._support.settings import write_settings_async
from tests.base import ROOT
from tests.stand.inference._support import TESTER, as_module
from tests.stand.loop_guard._support import MODULE, LoopGuardStandCase

LOOP = 'Let me check the configuration file once more. '
HISTORY = tuple(f'Step {n}: I opened folder {n} of the repository, listed its files, read the notes about module {n}, '
                f'compared them with the code, wrote down {n * 3} open questions and moved on to the next folder.'
                for n in range(1, 5))
REBUILD_POLICY = '''extends: balanced
meta: {name: rebuild_test}
max_drill_level: rebuild
ladder:
  - - {do: abort}
    - {do: rebuild}
    - {do: fill_text_s}
  - - {do: abort}
    - {do: stop}
'''
CAT_POLICY = '''extends: balanced
meta: {name: cat_test}
ladder:
  - - {do: abort}
    - {do: drill_keep_first}
    - {do: fill_image}
  - - {do: abort}
    - {do: stop}
'''


def tiny_png():
    """Картинка 1×1 (настоящий PNG): котик стенда."""
    def block(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    header = struct.pack('>IIBBBBB', 1, 1, 8, 2, 0, 0, 0)
    return (b'\x89PNG\r\n\x1a\n' + block(b'IHDR', header) + block(b'IDAT', zlib.compress(b'\x00\x09\x05\x92'))
            + block(b'IEND', b''))


class Stage4Case(LoopGuardStandCase):
    #: Модули сверх инференса и loop_guard (копии из репозитория).
    COMPANIONS = ()
    #: Файлы в копии loop_guard: путь от папки модуля → содержимое (bytes или str).
    FILES = {}

    def load_modules(self):
        import tests.stand.loop_guard._support as support
        original = support.load_modules
        companions, files = self.COMPANIONS, self.FILES

        def with_extras(kernel, folder, table):
            for name in companions:
                shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                                ignore=shutil.ignore_patterns('__pycache__', 'tests'))
            for relative, content in files.items():
                path = os.path.join(folder, MODULE, relative)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, 'wb' if isinstance(content, bytes) else 'w') as stream:
                    stream.write(content)
            return original(kernel, folder, {**table, **{name: {'critical': True} for name in companions}})
        support.load_modules = with_extras
        try:
            super().load_modules()
        finally:
            support.load_modules = original

    def history(self, agent):
        for text in HISTORY:
            self.add(agent, text, author=agent)

    def notes(self, detector):
        return [str(n.payload) for n in self.calibration() if f'детектор {detector} ' in str(n.payload)]


class RebuildTest(Stage4Case):
    #: Дамми считает шаг по ответам агента в запросе: четыре своих сообщения истории — шаги 0–3; петля — пятый ход.
    SCRIPT = tuple([{'content': 'Done.'}] for _ in HISTORY) + ([{'content': 'First I open it. ' + LOOP * 14}],
                                                                [{'content': 'Done.'}])
    COMPANIONS = ('compress',)
    FILES = {'policies/rebuild_test.yaml': REBUILD_POLICY}
    #: Окно модели 1992 токена: история (~200 токенов) толще 5 % окна — пересборке есть что разредить.
    SETTINGS_TAIL = '[models.dummy-model]\ncontext_window = 1992\n'

    async def asyncSetUp(self):
        await super().asyncSetUp()
        from tests.stand.compress import samples
        with as_module(TESTER):
            self.kernel.multimodal.kernel_register_effector_atomic(samples.llm())

    async def test_the_tail_is_cut_and_the_old_history_is_condensed(self):
        agent = self.agent(meta=((AREA_GLOBAL, 'loop_guard.policy', 'rebuild_test'),))
        self.history(agent)
        self.add(agent, 'go on')
        ok = await self.wait_for(lambda: len(self.fills(agent)) == 1, 10.0)
        self.assertTrue(ok, self.dump(agent))
        await self.wait_for(lambda: any(self.text_of(m) == 'Done.' for m in self.feed(agent)), 10.0)
        texts = [self.text_of(m) for m in self.feed(agent)]
        self.assertFalse(any(text in HISTORY for text in texts), f'старая история сжата: {texts}')
        self.assertTrue(any(text.startswith('summary of') for text in texts), texts)
        self.assertIn('go on', texts, 'запрос перед петлёй не сжимается')
        looped = next(text for text in texts if text.startswith('First I open it.'))
        self.assertNotIn(LOOP.strip(), looped, 'хвост повтора вырезан целиком')


DRIP_POLICY = '''extends: balanced
meta: {name: drip_test}
max_drill_level: rebuild
ladder:
  - - {do: rebuild}
  - - {do: stop}
'''


class RebuildBadgeTest(Stage4Case):
    """Такт, где пересборка — единственное заметное лечение: окно видит капельницу (`drip`)."""
    SCRIPT = RebuildTest.SCRIPT
    COMPANIONS = ('compress',)
    FILES = {'policies/drip_test.yaml': DRIP_POLICY}

    async def test_the_window_sees_the_drip(self):
        agent = self.agent(meta=((AREA_GLOBAL, 'loop_guard.policy', 'drip_test'),))
        seen = []

        def record(payload):
            carrier = payload.carrier
            if getattr(carrier, 'id', None) == agent:
                found, stage = carrier.meta.find_visible('loop_guard.stage')
                if found and stage.get('state') == 'treating':
                    seen.append(stage.get('treatment'))
            return None
        self.subscribe(self.kernel, 'after_kernel_change_activity_meta_atomic', record, module='watcher')
        self.history(agent)
        self.add(agent, 'go on')
        ok = await self.wait_for(lambda: bool(seen), 10.0)
        self.assertTrue(ok, self.dump(agent))
        self.assertEqual(seen[0], 'drip')


class RebuildWithoutCompressTest(Stage4Case):
    SCRIPT = RebuildTest.SCRIPT
    FILES = RebuildTest.FILES

    async def test_without_the_compress_module_the_tail_is_drilled(self):
        agent = self.agent(meta=((AREA_GLOBAL, 'loop_guard.policy', 'rebuild_test'),))
        self.history(agent)
        self.add(agent, 'go on')
        ok = await self.wait_for(lambda: len(self.fills(agent)) == 1, 10.0)
        self.assertTrue(ok, self.dump(agent))
        texts = [self.text_of(m) for m in self.feed(agent)]
        self.assertTrue(all(text in texts for text in HISTORY), 'история цела')
        fallbacks = self.notifications(self.kernel, 'loop_guard.treatment_fallback')
        self.assertTrue(any('rebuild' in str(n.payload) for n in fallbacks), fallbacks)


class CatTest(Stage4Case):
    SCRIPT = ([{'content': LOOP * 14}], [{'content': 'Done.'}])
    FILES = {'policies/cat_test.yaml': CAT_POLICY, 'banks/cats/cat.png': tiny_png()}
    GUARD = {('cats', 'use_workspace_seed'): False}
    SETTINGS_TAIL = '[models.dummy-model]\nmodalities = ["text", "image"]\n'

    async def test_a_seeing_model_gets_a_cat(self):
        agent = self.agent(meta=((AREA_GLOBAL, 'loop_guard.policy', 'cat_test'),))
        self.add(agent, 'check the config')
        ok = await self.wait_for(lambda: len(self.fills(agent)) == 1, 10.0)
        self.assertTrue(ok, self.dump(agent))
        chunks = self.fills(agent)[0].chunks
        images = [chunk for chunk in chunks if not hasattr(chunk, 'text')]
        self.assertEqual(len(images), 1, 'котик — картинкой')
        self.assertTrue(any(hasattr(chunk, 'text') and chunk.text.strip() for chunk in chunks), 'с обёрткой')


class BlindModelCatTest(CatTest):
    SETTINGS_TAIL = ''

    async def test_a_seeing_model_gets_a_cat(self):
        agent = self.agent(meta=((AREA_GLOBAL, 'loop_guard.policy', 'cat_test'),))
        self.add(agent, 'check the config')
        ok = await self.wait_for(lambda: len(self.fills(agent)) == 1, 10.0)
        self.assertTrue(ok, self.dump(agent))
        chunks = self.fills(agent)[0].chunks
        self.assertTrue(all(hasattr(chunk, 'text') for chunk in chunks), 'модель не видит картинок — текст')
        self.assertGreater(sum(len(chunk.text) for chunk in chunks), 3000, 'длинная пломба')
        fallbacks = self.notifications(self.kernel, 'loop_guard.treatment_fallback')
        self.assertTrue(any('fill_image' in str(n.payload) for n in fallbacks), fallbacks)


class WorkspaceSeedCatTest(Stage4Case):
    FILES = {'.workspace_seed/cats/cat.png': tiny_png()}
    SETTINGS_TAIL = CatTest.SETTINGS_TAIL

    async def second_balanced_fill(self):
        agent = self.agent()
        for count in (1, 2):
            self.assertTrue(await self.report(agent))
            ready = await self.wait_for(lambda: len(self.fills(agent)) == count and self.guard_state.CURING.get() == 0,
                                        10.0)
            self.assertTrue(ready, self.dump(agent))
        return self.fills(agent)[1].chunks

    async def test_live_setting_controls_the_packaged_cats(self):
        self.assertTrue(self.guard_state.SETTINGS.cats.use_workspace_seed)
        chunks = await self.second_balanced_fill()
        images = [chunk for chunk in chunks if not hasattr(chunk, 'text')]
        self.assertEqual([image.type_hint for image in images], ['image/png'])

        await write_settings_async(self.kernel, MODULE, {('cats', 'use_workspace_seed'): False})
        self.assertFalse(self.guard_state.SETTINGS.cats.use_workspace_seed)
        chunks = await self.second_balanced_fill()
        self.assertTrue(all(hasattr(chunk, 'text') for chunk in chunks))
        self.assertTrue(any('fill_image' in str(note.payload)
                            for note in self.notifications(self.kernel, 'loop_guard.treatment_fallback')))


class CatBankPriorityTest(Stage4Case):
    FILES = {'banks/cats/cat.png': tiny_png(), '.workspace_seed/cats/CAT.PNG': tiny_png()}

    async def test_same_name_in_workspace_seed_keeps_the_primary_cat(self):
        primary = self.guard_state.CATS
        self.assertEqual(len(primary), 1)
        self.assertEqual([cat for cat in self.guard_state.CATS_WITH_WORKSPACE_SEED
                          if os.path.basename(cat[0]).casefold() == 'cat.png'], list(primary))


class FuzzyTest(Stage4Case):
    async def test_similar_own_messages_are_a_suspicion_only(self):
        agent = self.agent()
        base = ('I am going to open the configuration file in the project root, read every section of it carefully, '
                'compare the values with the documentation and then report what differs, attempt number {n}.')
        for n in range(1, 4):
            self.add(agent, base.format(n=n), author=agent)
        await self.quiet(0.5)
        notes = self.notes('fuzzy')
        self.assertTrue(notes, 'похожие сообщения замечены')
        self.assertTrue(all('решение note' in note for note in notes))
        self.assertEqual(self.treated(), [])
        self.assertEqual(self.fills(agent), [])

    async def test_different_own_messages_are_silent(self):
        agent = self.agent()
        for text in HISTORY:
            self.add(agent, text, author=agent)
        await self.quiet(0.5)
        self.assertEqual(self.notes('fuzzy'), [])
