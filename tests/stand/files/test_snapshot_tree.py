# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд дерева файлов в кадрах снимков (письмо сессии gui 27.10, решение архитектора 27.10): иерархия рабочей папки и
публичных дисков едет в состоянии модуля `files` под ключом `tree` — I целиком под бюджетом, P операциями журнала на
контекст захвата; содержимое файлов не едет.

Модель проверяется отдельно (бюджет, обход вперемешку, «ещё N», устойчивость состава, отставший контекст), живой
модуль — настоящими кадрами контекстов захвата поверх наблюдателя ФС ядра.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import uuid

from tests._support.frames import as_module
from tests._support.waiting import wait_until_async
from tests.stand.files._support import MODULE, FilesStandCase

CONTENT = 'zq-file-content-must-not-travel-zq'


class TreeModelStand(FilesStandCase):
    """Модель без ФС: код — из копии, которую грузит стенд."""

    def model(self, budget=10 ** 6, max_entries=10 ** 6, journal_limit=10 ** 6, idle=600, fold_case=False):
        tree_model = importlib.import_module(f'modules.{MODULE}.tree_model')
        return tree_model, tree_model.TreeModel(budget, max_entries, journal_limit, idle, fold_case=fold_case)

    @staticmethod
    def listing(names, kind='f'):
        return {name: (kind, 10, 0, 1, 0) for name in names}

    def test_i_takes_roots_first_and_parents_before_children(self):
        tm, model = self.model()
        work = model.add_root(tm.WORKDIR, '/work', 0)
        folders = model.sync_children(work, {'src': ('d', 0, 0, 1, 0), 'a.txt': ('f', 3, 0, 1, 0)})
        model.sync_children(folders['src'], self.listing(['b.txt']))
        body, cut = model.i_state('ctx', 0.0)
        ids = [entry[0] for entry in body['entries']]
        parents = {entry[0]: entry[1] for entry in body['entries']}
        self.assertEqual(body['entries'][0][2:4], ('w', '/work'), 'корень рабочей папки — абсолютный путь')
        for entry in body['entries'][1:]:
            self.assertLess(ids.index(parents[entry[0]]), ids.index(entry[0]), 'родитель раньше детей')
        self.assertEqual((body['cut'], body['more'], cut), (False, [], None))

    def test_budget_interleaves_roots_and_counts_more(self):
        tm, model = self.model(budget=2 * (72 + 1) + 3 * (72 + 4))
        work = model.add_root(tm.WORKDIR, 'w', 0)
        disk = model.add_root(tm.VOLUME, 'v', 1024)
        model.sync_children(work, self.listing([f'w{i:03}' for i in range(10)]))
        model.sync_children(disk, self.listing([f'v{i:03}' for i in range(10)]))
        body, cut = model.i_state('ctx', 0.0)
        names = [entry[3] for entry in body['entries'][2:]]
        self.assertEqual(names, ['w000', 'v000', 'w001'], 'по одной записи от корня по кругу')
        self.assertEqual(sorted(body['more']), sorted([(work, 8), (disk, 9)]))
        self.assertTrue(body['cut'] and cut is True)
        self.assertLessEqual(body['used'], body['budget'])

    def test_roots_always_even_over_budget(self):
        tm, model = self.model(budget=1)
        model.add_root(tm.WORKDIR, '/work', 0)
        model.add_root(tm.VOLUME, 'Ъ:', 1024)
        body, _cut = model.i_state('ctx', 0.0)
        self.assertEqual([entry[2] for entry in body['entries']], ['w', 'v'])

    def test_p_ops_follow_the_journal_per_context(self):
        tm, model = self.model()
        work = model.add_root(tm.WORKDIR, '/work', 0)
        folders = model.sync_children(work, {'src': ('d', 0, 0, 1, 0), 'a.txt': ('f', 3, 0, 1, 0)})
        one, _ = model.i_state('one', 0.0)
        two, _ = model.i_state('two', 0.0)
        a = model.child(work, 'a.txt')
        self.assertEqual(model.p_state('one', one['seq'], 0.0), (None, None))
        new = model.put(work, 'b.txt', 'f', 5, 0, 2, 0)
        model.put(work, 'a.txt', 'f', 4, 0, 3, 0)
        model.move(a, folders['src'], 'c.txt')
        model.remove(work, 'b.txt')
        body, _ = model.p_state('one', one['seq'], 0.0)
        kinds = [op[0] for op in body['ops']]
        self.assertEqual(kinds, ['~', '>'], 'появилось и исчезло в одном окне — ничего; изменилось; переехало')
        self.assertEqual(body['ops'][1][1:4], (a, folders['src'], 'c.txt'))
        self.assertNotIn(new, [op[1] for op in body['ops']])
        self.assertEqual(model.p_state('one', body['seq'], 0.0), (None, None), 'не менялось — None')
        two, _ = model.p_state('two', two['seq'], 0.0)
        self.assertEqual([op[0] for op in two['ops']], ['~', '>'], 'у второго контекста — своя цепочка')

    def test_new_entry_over_budget_is_only_a_counter_and_freed_room_waits_for_i(self):
        tm, model = self.model(budget=72 + 5 + 72 + 4)
        work = model.add_root(tm.WORKDIR, '/work', 0)
        model.sync_children(work, self.listing(['a.tx']))
        body, _ = model.i_state('ctx', 0.0)
        model.put(work, 'b.tx', 'f', 1, 0, 1, 0)
        p1, cut = model.p_state('ctx', body['seq'], 0.0)
        self.assertEqual(p1['ops'], [('n', work, 1)])
        self.assertTrue(p1['cut'] and cut is True)
        model.remove(work, 'a.tx')
        p2, _ = model.p_state('ctx', p1['seq'], 0.0)
        a = [entry[0] for entry in body['entries'] if entry[3] == 'a.tx'][0]
        self.assertEqual(p2['ops'], [('-', a)], 'место освободилось, но до I ничего не подтягивается')
        fresh, cut = model.i_state('ctx', 0.0)
        self.assertEqual([entry[3] for entry in fresh['entries']], ['/work', 'b.tx'])
        self.assertEqual((fresh['cut'], cut), (False, False), 'снова целиком — объявлено один раз')

    def test_move_out_of_and_into_included(self):
        tm, model = self.model(budget=72 + 5 + 3 * (72 + 3))
        work = model.add_root(tm.WORKDIR, '/work', 0)
        folders = model.sync_children(work, {'in': ('d', 0, 0, 1, 0), 'out': ('d', 0, 0, 1, 0)})
        model.sync_children(folders['in'], self.listing(['x']))
        deep = model.sync_children(folders['out'], {'deep': ('d', 0, 0, 1, 0)})
        model.sync_children(deep['deep'], self.listing(['y']))
        body, _ = model.i_state('ctx', 0.0)
        included = {entry[3]: entry[0] for entry in body['entries']}
        self.assertNotIn('y', included)
        y = model.resolve(work, ('out', 'deep', 'y'))
        model.move(included['x'], deep['deep'], 'x')
        model.move(y, folders['in'], 'y')
        p, _ = model.p_state('ctx', body['seq'], 0.0)
        self.assertIn(('-', included['x']), p['ops'], 'переехало за пределы включённого — удалено')
        added = [op[1] for op in p['ops'] if op[0] == '+']
        self.assertEqual([entry[3] for entry in added], ['y'], 'изнутри наружу — появилось, место есть')

    def test_lagging_context_gets_reset_and_idle_context_is_forgotten(self):
        tm, model = self.model(journal_limit=1000, idle=5)
        work = model.add_root(tm.WORKDIR, '/work', 0)
        body, _ = model.i_state('slow', 0.0)
        fast, _ = model.i_state('fast', 0.0)
        for index in range(1500):
            model.put(work, f'f{index}', 'f', 1, 0, 1, 0)
            if index % 100 == 0:
                fast = model.p_state('fast', fast['seq'], 0.0)[0] or fast
        p, _ = model.p_state('slow', body['seq'], 0.0)
        self.assertEqual(p['ops'][0][0], 'reset', 'нужные операции срезаны — забудь и возьми заново')
        self.assertEqual(len(p['ops'][0][1]['entries']), 1501)
        p, _ = model.p_state('slow', 12345, 0.0)
        self.assertEqual(p['ops'][0][0], 'reset', 'цепочка разошлась с учётом — reset')
        model.p_state('fast', None, 100.0)
        self.assertEqual(model.debug_snapshot()['contexts'], 1, 'давно не снимали — забыт')

    def test_full_model_counts_unstored(self):
        tm, model = self.model(max_entries=3)
        work = model.add_root(tm.WORKDIR, '/work', 0)
        model.sync_children(work, self.listing(['a', 'b', 'c', 'd']))
        body, _ = model.i_state('ctx', 0.0)
        self.assertEqual(len(body['entries']), 3)
        self.assertEqual(body['more'], [(work, 2)])

    def test_case_insensitive_names_keep_one_entry_with_the_disk_name(self):
        tm, model = self.model(fold_case=True)
        work = model.add_root(tm.WORKDIR, 'C:/work', 0)
        first = model.put(work, 'Abc.txt', 'f', 1, 0, 1, 0)
        self.assertEqual(model.put(work, 'abc.txt', 'f', 2, 0, 2, 0), first, 'другой регистр — та же запись')
        self.assertEqual(model.lineage(first)[1], ('abc.txt',))
        model.put(work, 'ABC.txt', 'f', 2, 0, 2, 0)
        self.assertEqual(model.lineage(first)[1], ('ABC.txt',), 'переименование только регистра отражено')
        self.assertEqual(model.resolve(work, ('abc.TXT',)), first)
        model.sync_children(work, self.listing(['Abc.txt']))
        body, _ = model.i_state('ctx', 0.0)
        self.assertEqual([entry[3] for entry in body['entries'][1:]], ['Abc.txt'], 'одна строка, без призрака')
        self.assertTrue(model.remove(work, 'ABC.TXT'))
        self.assertIsNone(model.resolve(work, ('Abc.txt',)))

    def test_case_sensitive_names_stay_apart(self):
        tm, model = self.model()
        work = model.add_root(tm.WORKDIR, '/work', 0)
        self.assertNotEqual(model.put(work, 'Abc.txt', 'f', 1, 0, 1, 0), model.put(work, 'abc.txt', 'f', 1, 0, 1, 0))
        self.assertIsNone(model.resolve(work, ('ABC.txt',)))

    def test_long_name_is_cut_with_flag(self):
        tm, model = self.model()
        work = model.add_root(tm.WORKDIR, '/' + 'p' * 600, 0)
        model.put(work, 'я' * 600, 'f', 1, 0, 1, tm.FLAG_HIDDEN)
        body, _ = model.i_state('ctx', 0.0)
        root, entry = body['entries']
        self.assertEqual(len(root[3]), 601, 'путь корня — целиком')
        self.assertEqual((len(entry[3]), entry[3][-1], entry[7]), (512, '…', tm.FLAG_HIDDEN | tm.FLAG_CUT))


class TreeFramesStand(FilesStandCase):
    KERNEL_OVERRIDES = {'fs_watch_tick_ms': 50, 'fs_watch_poll_ms': 100}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.scan = importlib.import_module(f'modules.{MODULE}.tree_scan')
        self.folder = os.path.join(self.workspace, f'tree_{uuid.uuid4().hex[:8]}')
        os.makedirs(os.path.join(self.folder, 'src'))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.write(os.path.join(self.folder, 'src', 'a.txt'), CONTENT)
        ok = await wait_until_async(lambda: self.node('src', 'a.txt') is not None, seconds=10)
        self.assertTrue(ok, 'обход и наблюдатель поставили файл в модель')

    def node(self, *parts):
        tree = self.module_state.TREE
        found, root = self.module_state.TREE_ROOTS.try_get(self.scan.WORKDIR_KEY)
        if tree is None or not found:
            return None
        return tree.resolve(root.node, (os.path.basename(self.folder),) + parts)

    def context(self):
        from kernel.snapshots.settings import CaptureSettings
        with as_module('tester'):
            context = self.kernel.snapshots.kernel_create_capture_context_atomic(CaptureSettings())
        self.addCleanup(self.release, context)
        return context

    def release(self, context):
        with as_module('tester'):
            self.kernel.snapshots.kernel_release_capture_context_atomic(context)

    def frame(self, context):
        frame = context.capture_frame()
        self.addCleanup(frame.release)
        from kernel.snapshots import records
        found = [record.fields[3] for record in frame.records
                 if record.label == records.LABEL_MODULE_STATE and record.fields[1] == MODULE]
        return frame, (found[0] if found else None)

    async def settled(self):
        """Работы дерева разобраны: очередь свободна и модель не менялась полсекунды."""
        last = [None]

        def quiet():
            seq = self.module_state.TREE.debug_snapshot()['seq']
            calm = seq == last[0] and not self.module_state.TREE_JOBS.is_held()
            last[0] = seq
            return calm
        self.assertTrue(await wait_until_async(quiet, seconds=20))

    async def test_i_and_p_carry_the_hierarchy(self):
        await self.settled()
        context = self.context()
        _frame, i_state = self.frame(context)
        tree = i_state['tree']
        root = tree['entries'][0]
        self.assertEqual((root[1], root[2], root[3]), (0, 'w', self.workspace))
        by_id = {entry[0]: entry for entry in tree['entries']}
        a = self.node('src', 'a.txt')
        self.assertEqual(by_id[a][3:5], ('a.txt', len(CONTENT)))
        self.assertEqual(by_id[by_id[a][1]][3], 'src')
        self.assertNotIn(CONTENT, repr(i_state), 'содержимое файлов не едет')
        _frame, quiet = self.frame(context)
        self.assertTrue(quiet is None or 'tree' not in quiet, 'не менялось — дерева в P нет')
        self.write(os.path.join(self.folder, 'src', 'b.txt'), 'two')
        os.rename(os.path.join(self.folder, 'src', 'a.txt'), os.path.join(self.folder, 'c.txt'))
        self.assertTrue(await wait_until_async(lambda: self.node('c.txt') == a and self.node('src', 'b.txt'),
                                               seconds=10))
        await self.settled()
        _frame, p_state = self.frame(context)
        ops = p_state['tree']['ops']
        self.assertIn('+', [op[0] for op in ops])
        self.assertTrue(any(op[0] == '>' and op[1] == a and op[3] == 'c.txt' for op in ops), ops)
        shutil.rmtree(os.path.join(self.folder, 'src'))
        self.assertTrue(await wait_until_async(lambda: self.node('src') is None, seconds=10))
        await self.settled()
        _frame, p_state = self.frame(context)
        self.assertTrue(any(op[0] == '-' for op in p_state['tree']['ops']))

    async def test_entry_path_and_listing_ids_for_the_gui(self):
        """Письмо сессии gui 30.10: номер записи из кадра → путь, который примут тулы; листинг данными несёт те же
        номера; записи нет — `None`."""
        await self.settled()
        a = self.node('src', 'a.txt')
        modules = self.kernel.modules
        with as_module('tester'):
            found = modules.kernel_call_module_function_atomic(MODULE, 'get_tree_entry_path', a)
            missing = modules.kernel_call_module_function_atomic(MODULE, 'get_tree_entry_path', 10 ** 12)
        self.assertEqual(found, {'path': os.path.join(self.folder, 'src', 'a.txt'), 'kind': 'f'})
        self.assertIsNone(missing)
        self.assertEqual(self.scan.entry_id_of(os.path.join(self.folder, 'src')), self.node('src'))
        self.assertEqual(self.scan.entry_id_of(os.path.join(self.folder, 'src', 'a.txt')), a)
        self.assertIsNone(self.scan.entry_id_of('/nowhere/at/all'))

    SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"><rect width="8" height="8"/></svg>'

    def describe(self, folder, text):
        self.write(os.path.join(self.folder, folder, '.folder.toml'), text)

    async def test_sealed_folder_with_an_icon_is_a_leaf(self):
        """Описание папки (письмо сессии gui 30.10): запечатанная — флаг 8, детей нет и внутрь не сканируется; значок —
        `looks` в I и операция `look` в P; описание и файл значка в дереве не показываются; события изнутри — мимо."""
        self.write(os.path.join(self.folder, 'rec', 'chunk-1.bin'), 'x')
        self.write(os.path.join(self.folder, 'rec', 'mark.svg'), self.SVG)
        self.describe('rec', '[folder]\nicon = "mark.svg"\nsealed = true\n')
        await self.scan_now()
        rec = self.node('rec')
        self.assertIsNotNone(rec)
        self.assertIsNone(self.node('rec', 'chunk-1.bin'), 'внутрь не заходит')
        await self.settled()
        context = self.context()
        _frame, i_state = self.frame(context)
        tree = i_state['tree']
        entry = [item for item in tree['entries'] if item[0] == rec][0]
        self.assertEqual(entry[2], 'd')
        self.assertTrue(entry[7] & 8, 'флаг «запечатана»')
        self.assertEqual(tree['looks'], [[rec, self.SVG, 'image/svg+xml']])
        names = [item[3] for item in tree['entries']]
        self.assertNotIn('.folder.toml', names)
        self.assertNotIn('mark.svg', names)
        self.write(os.path.join(self.folder, 'rec', 'chunk-2.bin'), 'y')
        await self.settled()
        self.assertIsNone(self.node('rec', 'chunk-2.bin'), 'событие изнутри запечатанной — мимо')
        self.describe('rec', '[folder]\nsealed = true\n')
        self.assertTrue(await wait_until_async(lambda: self.module_state.TREE.icon_of(rec) is None, seconds=10))
        await self.settled()
        _frame, p_state = self.frame(context)
        self.assertIn(('look', rec, None, None), [tuple(op) for op in p_state['tree']['ops']], 'значок снят')
        self.describe('rec', '[folder]\n')
        self.assertTrue(await wait_until_async(lambda: self.node('rec', 'chunk-1.bin') is not None, seconds=10),
                        'распечатали — содержимое появилось')

    async def test_broken_descriptor_warns_and_the_folder_is_ordinary(self):
        self.write(os.path.join(self.folder, 'bad', 'a.txt'), 'a')
        self.describe('bad', 'this is = = not toml')
        await self.scan_now()
        self.assertIsNotNone(self.node('bad', 'a.txt'))
        # рабочая папка стенда общая: оповещения о папках других тестов (их описания тоже битые) — не наши
        bad = os.path.join(self.folder, 'bad')
        warned = [n for n in self.notifications(self.kernel, 'files.folder_descriptor_invalid')
                  if str(n.payload.get('path', '')).rstrip('/') == bad.rstrip('/')]
        self.assertTrue(warned)
        self.assertIn('TOML', str(warned[0].payload))

    async def scan_now(self):
        """Описание пишется раньше, чем дерево его прочтёт по событию; надёжнее — пересканировать корень явно."""
        found, root = self.module_state.TREE_ROOTS.try_get(self.scan.WORKDIR_KEY)
        async with self.module_state.TREE_JOBS.held(self.module_state.alive):
            await self.scan._scan(root, root.node, ())

    async def test_moved_out_of_the_root_leaves_the_model(self):
        import tempfile
        outside = tempfile.mkdtemp(prefix='fmaos-tree-outside-')
        self.addCleanup(shutil.rmtree, outside, True)
        shutil.move(os.path.join(self.folder, 'src'), os.path.join(outside, 'src'))
        self.assertTrue(await wait_until_async(lambda: self.node('src') is None, seconds=10),
                        'переехало за пределы корня — из модели ушло')
        shutil.move(os.path.join(outside, 'src'), os.path.join(self.folder, 'back'))
        self.assertTrue(await wait_until_async(lambda: self.node('back', 'a.txt') is not None, seconds=10),
                        'папку перенесли внутрь целиком — содержимое обойдено')

    async def test_working_dir_change_swaps_the_root(self):
        await self.settled()
        context = self.context()
        _frame, i_state = self.frame(context)
        old_root = i_state['tree']['entries'][0][0]
        api = importlib.import_module(f'modules.{MODULE}.public.api')
        with as_module(MODULE):
            previous = api.set_working_directory_pf(self.folder)
        self.addCleanup(self.restore_working_dir, previous)
        found = lambda: self.module_state.TREE_ROOTS.try_get(self.scan.WORKDIR_KEY)
        self.assertTrue(await wait_until_async(lambda: found()[0] and found()[1].path == self.folder, seconds=10))
        await self.settled()
        _frame, p_state = self.frame(context)
        ops = p_state['tree']['ops']
        self.assertIn(('-', old_root), ops)
        roots = [op[1] for op in ops if op[0] == '+' and op[1][2] == 'w']
        self.assertEqual([entry[3] for entry in roots], [self.folder])

    def restore_working_dir(self, previous):
        with as_module(MODULE):
            importlib.import_module(f'modules.{MODULE}.public.api').set_working_directory_pf(previous)

    async def test_public_disk_is_a_root_and_private_is_not(self):
        shared = importlib.import_module(f'modules.{MODULE}.vdisk_shared')
        with as_module(MODULE):
            await shared.create(name='/pubtree', size=2 * 1024 * 1024)
        self.assertTrue(await wait_until_async(lambda: self.module_state.TREE_ROOTS.contains('/pubtree'), seconds=10))
        await self.settled()
        context = self.context()
        _frame, i_state = self.frame(context)
        volumes = [entry for entry in i_state['tree']['entries'] if entry[2] == 'v']
        self.assertEqual([entry[3] for entry in volumes], ['/pubtree'])
        self.assertEqual(volumes[0][4], 2 * 1024 * 1024)
        from kernel.acts import names as act_names
        with as_module('tester'):
            self.kernel.acts.kernel_get_act_atomic(act_names.FS_FILE_WRITE_ACT_NAME).run('/pubtree/x.txt', b'12345')
        found, root = self.module_state.TREE_ROOTS.try_get('/pubtree')
        self.assertTrue(await wait_until_async(lambda: self.module_state.TREE.resolve(root.node, ('x.txt',)),
                                               seconds=10), 'запись на томе — наблюдение тома')
        await self.settled()
        _frame, p_state = self.frame(context)
        added = [op[1] for op in p_state['tree']['ops'] if op[0] == '+']
        self.assertEqual([(entry[1], entry[3], entry[4]) for entry in added], [(volumes[0][0], 'x.txt', 5)])

    async def test_change_in_flight_across_unload_ends_quietly(self):
        """Работа дерева, начатая до выгрузки модуля, доходит до конца ожидания акта уже после неё: состояние модуля
        сброшено (`state.TREE is None`). Работа обязана закончиться тихо, а не упасть `AttributeError` на модели.
        Ворота держат ответ `fs.file.info` по пути события, пока ядро выгружает модуль, — ровно окно гонки."""
        import asyncio
        from kernel.acts import names as act_names
        from kernel.file_watch.watcher import FileChange
        from sync.async_floor import AsyncManualResetEvent
        await self.settled()
        target = os.path.join(self.folder, 'src', 'a.txt')
        inside, gate = AsyncManualResetEvent('test.tree.inside'), AsyncManualResetEvent('test.tree.gate')
        original = self.scan._act
        info_name = act_names.async_twin(act_names.FS_FILE_INFO_ACT_NAME)

        class Gated:
            def __init__(self, act):
                self.act = act

            async def run_async(self, *args, **kwargs):
                outcome = await self.act.run_async(*args, **kwargs)
                if args and args[0] == target:
                    inside.set()
                    await gate.wait(lambda: not job.cancelled())
                return outcome

        def gated_act(name):
            act = original(name)
            return Gated(act) if name == info_name else act

        self.scan._act = gated_act
        self.addCleanup(setattr, self.scan, '_act', original)
        job = asyncio.ensure_future(self.scan.on_change(self.scan.WORKDIR_KEY, FileChange(target, 'modified', False)))
        await inside.wait(lambda: not job.done())
        await self.kernel.kernel_shutdown_async()
        self.assertIsNone(self.module_state.TREE, 'модуль выгружен — модели нет')
        gate.set()
        await job                                          # до правки: AttributeError: 'NoneType' … 'child'

    async def test_snapshot_load_rescans_and_next_frame_is_i(self):
        await self.settled()
        context = self.context()
        i_frame, _ = self.frame(context)
        self.write(os.path.join(self.folder, 'after.txt'), 'x')
        self.assertTrue(await wait_until_async(lambda: self.node('after.txt') is not None, seconds=10))
        from kernel.snapshots.settings import LoadParams
        with as_module('tester'):
            materialized = await self.kernel.snapshots.kernel_materialize_snapshot_async(i_frame, (), None,
                                                                                       LoadParams())
            self.kernel.snapshots.kernel_set_snapshot_long_atomic(materialized, LoadParams())
        await self.settled()
        frame, state = self.frame(context)
        from kernel.snapshots.model import FRAME_I
        self.assertEqual(frame.kind, FRAME_I)
        names = [entry[3] for entry in state['tree']['entries']]
        self.assertIn('after.txt', names, 'реальная ФС главнее записанного дерева')
