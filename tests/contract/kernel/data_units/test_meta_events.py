# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15и, пакет В (вердикт архитектора: «для любого словаря есть соответствующее событие ядра»).

Метасловарь рождается только с дверью своего носителя — активность, сообщение (в ленте и вне её), чанк, модуль — и
любое его изменение идёт через неё в атомарную операцию ядра: замок ядра → событие «перед» (вето) → правка под замком
словаря со сбором «было → стало» → замок словаря отпущен → событие «после» с этим описанием (`changes`), всё ещё под
замком ядра. Отпущенный до события замок словаря — условие отсутствия дедлока: обработчик вправе звать операции,
которые берут замки лент, пока соседний поток читает мету под замком ленты.

Наполнение свежего словаря при рождении сущности (распаковка, копия чанка) — инициализация, не изменение: без замка
ядра и без события (иначе читатель канала мира стоял бы на замке ядра, пока мир заморожен мировым локом)."""
from kernel.entities.chunks import TextChunk
from kernel.entities.meta import (AREA_GLOBAL, AREA_LOCAL, DOOR_ACTIVITY, DOOR_CHUNK, DOOR_DETACHED, DOOR_MESSAGE,
                                  DOOR_MODULE, Meta, MetaChange, MetaError)
from kernel.events import EventVetoedError, HandlerResult
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from tests._support.frames import as_module
from tests._support.messages import text as text_message
from tests._support.waiting import deadline_sanity
from tests.contract.kernel.data_units._support import UnitsContractCase


class MetaDoorIsMandatoryTest(UnitsContractCase):
    def test_a_dictionary_without_a_door_does_not_exist(self):
        with self.assertRaises(TypeError):
            Meta()
        with self.assertRaises(TypeError):
            Meta('имя без двери')
        for door in (DOOR_ACTIVITY, DOOR_MESSAGE, DOOR_CHUNK, DOOR_MODULE, DOOR_DETACHED):
            self.assertIs(Meta(door).door, door)


class MetaEventsPerCarrierTest(UnitsContractCase):
    def _watch(self, kernel, operation):
        seen = []
        self.subscribe(kernel, f'after_{operation}', lambda payload: seen.append(payload))
        return seen

    def test_activity_meta_change_is_an_event_pair_with_old_and_new(self):
        kernel = self.make_units_kernel()
        _, root = self.room(kernel)
        seen = self._watch(kernel, 'kernel_change_activity_meta_atomic')
        activity = kernel.activities.kernel_get_activity_atomic(root)
        with as_module('a'):
            activity.meta.set(AREA_GLOBAL, 'stage', 1)
            activity.meta.set(AREA_GLOBAL, 'stage', 2)
        self.assertEqual(len(seen), 2)
        self.assertIs(seen[1].carrier, activity)
        self.assertEqual(seen[1].changes, (MetaChange(AREA_GLOBAL, 'stage', None, True, 1, True, 2),))

    def test_chunk_meta_change_inside_and_outside_a_feed_is_the_chunk_event(self):
        kernel = self.make_units_kernel()
        _, root = self.room(kernel)
        seen = self._watch(kernel, 'kernel_change_chunk_meta_atomic')
        loose = TextChunk('свободный')
        with as_module('a'):
            loose.meta.set(AREA_LOCAL, 'mark', 1992)
            mid = kernel.activities.kernel_add_message_atomic(root, text_message('в ленте'))
            placed = kernel.activities.kernel_get_message_atomic(root, mid).chunks_non_atomic()[0]
            placed.meta.set(AREA_GLOBAL, 'mark', 905)
        self.assertEqual([payload.carrier for payload in seen], [loose, placed])
        self.assertEqual(seen[0].changes, (MetaChange(AREA_LOCAL, 'mark', 'a', False, None, True, 1992),))

    def test_module_meta_change_is_the_module_event(self):
        kernel = self.make_units_kernel()
        seen = self._watch(kernel, 'kernel_change_module_meta_atomic')
        meta = Meta(DOOR_MODULE, carrier=('module', 'tester'))
        with as_module('tester'):
            meta.set(AREA_GLOBAL, 'ready', True)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0].carrier, ('module', 'tester'))

    def test_a_message_outside_a_feed_has_its_own_event_and_not_the_feed_one(self):
        kernel = self.make_units_kernel()
        loose = self._watch(kernel, 'kernel_change_free_message_meta_atomic')
        placed = self._watch(kernel, 'kernel_change_message_meta_atomic')
        message = text_message('ещё не в ленте')
        with as_module('a'):
            message.meta.set(AREA_GLOBAL, 'k', 1)
        self.assertEqual([payload.carrier for payload in loose], [message])
        self.assertEqual(placed, [])

    def test_veto_before_refuses_the_change_for_every_carrier(self):
        kernel = self.make_units_kernel()
        _, root = self.room(kernel)
        for operation in ('kernel_change_activity_meta_atomic', 'kernel_change_chunk_meta_atomic'):
            self.subscribe(kernel, f'before_{operation}', lambda payload: HandlerResult.veto('нельзя'))
        activity = kernel.activities.kernel_get_activity_atomic(root)
        chunk = TextChunk('x')
        with as_module('a'):
            for meta in (activity.meta, chunk.meta):
                with self.assertRaises(EventVetoedError):
                    meta.set(AREA_GLOBAL, 'k', 1)
                self.assertFalse(meta.has(AREA_GLOBAL, 'k'))

    def test_the_dictionary_lock_is_released_before_the_after_event(self):
        """Обработчик «после» ждёт поток, читающий тот же словарь: будь замок словаря взят, чтение встало бы."""
        kernel = self.make_units_kernel()
        _, root = self.room(kernel)
        activity = kernel.activities.kernel_get_activity_atomic(root)
        read = []

        def handler(payload):
            reader = spawn_thread(lambda: read.append(payload.carrier.meta.keys()), sanity=deadline_sanity(),
                                  name='meta-reader')
            reader.join(deadline_sanity())
            return None
        self.subscribe(kernel, 'after_kernel_change_activity_meta_atomic', handler)
        with as_module('a'):
            activity.meta.set(AREA_GLOBAL, 'k', 1)
        self.assertEqual(len(read), 1)

    def test_detached_dictionary_changes_without_events(self):
        kernel = self.make_units_kernel()
        seen = [self._watch(kernel, f'kernel_change_{kind}_meta_atomic')
                for kind in ('activity', 'free_message', 'chunk', 'module')]
        meta = Meta(DOOR_DETACHED)
        with as_module('a'):
            meta.set(AREA_GLOBAL, 'k', 1)
        self.assertEqual(meta.get(AREA_GLOBAL, 'k'), 1)
        self.assertEqual(seen, [[], [], [], []], 'словарь-значение объявил себя «без события» при рождении')


class FreshDictionaryInitializationTest(UnitsContractCase):
    def test_initialization_of_a_fresh_dictionary_takes_no_kernel_lock_and_emits_nothing(self):
        kernel = self.make_units_kernel()
        seen = []
        self.subscribe(kernel, 'after_kernel_change_chunk_meta_atomic', lambda payload: seen.append(payload))
        source = TextChunk('источник')
        with as_module('a'):
            source.meta.set(AREA_GLOBAL, 'k', 1)
        seen.clear()
        copy = TextChunk('копия')
        pairs = tuple((key.area, key.name, key.owner, value) for key, value in source.meta.all_pairs_raw())
        taken, release = ManualResetEvent('test.lock_taken'), ManualResetEvent('test.release')

        def hold():
            with kernel.lock.held('test.hold', deadline_sanity()):
                taken.set()
                release.wait(deadline_sanity())
        holder = spawn_thread(hold, sanity=deadline_sanity(), name='kernel-lock-holder')
        taken.wait(deadline_sanity())
        try:
            copy.meta.initialize_raw(pairs)       # замок ядра у другого потока — инициализация его не ждёт
        finally:
            release.set()
        holder.join(deadline_sanity())
        self.assertEqual(copy.meta.all_pairs_raw(), source.meta.all_pairs_raw())
        self.assertEqual(seen, [])
        with self.assertRaises(MetaError):
            copy.meta.initialize_raw(pairs)       # уже не свежий: дальше — только изменения через дверь
