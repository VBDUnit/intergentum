# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль архивов целиком на стенде (навык modules §13): загрузился — все регистрации в реестрах; выгрузился — ни
одной своей регистрации и ни одного предупреждения об автоснятии; состояния в снимке нет; тулы с `dest` — обрывом,
остальное — рестартом; распознавание по байтам, токены — плашка; анализаторы и утверждения — в пуле; просмотрщик —
дерево публичной функцией.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import types

from kernel.rules import CheckContext
from tests.stand.archives._support import MODULE, PASSWORD, ArchivesStandCase, zip_bytes

TOOLS = ('archive_list', 'archive_tree', 'archive_test', 'archive_extract', 'archive_create')
HINTS = ('application_zip', 'application_x_tar', 'application_x_7z_compressed', 'application_vnd_rar',
         'application_gzip', 'application_x_bzip2', 'application_x_xz', 'application_x_cpio', 'application_x_archive')


class ModuleStand(ArchivesStandCase):
    async def test_registrations(self):
        state = importlib.import_module(f'modules.{MODULE}.state')
        self.assertEqual(set(state.TOOLS), set(TOOLS))
        for name in state.TOOLS:
            self.assertTrue(self.kernel.tools.kernel_tool_exists_atomic(name), name)
        for hint in HINTS:
            for name in (f'get_{hint}_tokens', f'analyzer_{hint}_is_content', f'converter_{hint}_extract'):
                self.assertIn(name, state.EFFECTORS)
        for name in ('analyzer_archive_is_content', 'analyzer_archive_structure', 'analyzer_archive_member_count',
                     'analyzer_archive_total_size', 'analyzer_archive_encrypted', 'analyzer_archive_types',
                     'analyzer_archive_integrity', 'converter_pack_zip', 'converter_pack_tar_gz'):
            self.assertIn(name, state.EFFECTORS)
        for name in state.EFFECTORS:
            self.assertTrue(self.kernel.multimodal.kernel_effector_exists_atomic(name), name)
        for name in state.ASSERTIONS:
            self.assertTrue(self.kernel.rules.kernel_assertion_exists_atomic(name), name)
        functions = self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)
        self.assertEqual({f.name for f in functions}, {'render_archive_view', 'archives_write_zip_async'})
        for name in state.TOOLS:
            info = self.kernel.tools.kernel_get_tool_info_atomic(name)
            self.assertTrue(info.external, name)
        self.assert_no_warnings(self.kernel)

    async def test_unload_leaves_nothing(self):
        await self.kernel.kernel_shutdown_async(0)
        self.assertEqual(self.notifications(self.kernel, code='modules.registration_auto_removed'), ())

    async def test_snapshot_contracts(self):
        main = importlib.import_module(f'modules.{MODULE}.main')
        snapshot = importlib.import_module(f'modules.{MODULE}.snapshot')
        self.assertIsNone(main.get_i_state(None, None, ()))
        self.assertIsNone(main.get_p_state(None, None, (), None, ()))
        self.assertEqual(snapshot.WRITES_WITH_DEST, {'archive_extract', 'archive_create'})


class EffectorsStand(ArchivesStandCase):
    async def test_recognition_by_bytes_and_tokens_are_the_stub(self):
        lying = self.chunk(zip_bytes({'a.txt': b'a'}), 'image/png', 'png')
        found = await self.effector('analyzer_archive_is_content').invoke_async(lying)
        self.assertEqual(found['value'], 'application/zip')
        ok, answer = self.effector('analyzer_application_x_7z_compressed_is_content').try_invoke(lying)
        self.assertTrue(ok)
        self.assertIsNone(answer['value'])
        text = self.chunk(b'hello', None, 'txt')
        self.assertIsNone((await self.effector('analyzer_archive_is_content').invoke_async(text))['value'])
        self.assertEqual(self.kernel.multimodal.kernel_get_chunk_tokens_non_atomic(self.zip()), 40)

    async def test_analyzers_in_the_pool(self):
        chunk = self.zip()
        self.assertEqual((await self.effector('analyzer_archive_member_count').invoke_async(chunk))['value'], 2)
        self.assertEqual((await self.effector('analyzer_archive_total_size').invoke_async(chunk))['value'], 13)
        self.assertEqual((await self.effector('analyzer_archive_types').invoke_async(chunk))['value'],
                         {'txt': 1, 'csv': 1})
        self.assertFalse((await self.effector('analyzer_archive_encrypted').invoke_async(chunk))['value'])
        locked = self.fixture('sample_7z_aes.7z')
        self.assertTrue((await self.effector('analyzer_archive_encrypted').invoke_async(locked))['value'])
        found = await self.effector('analyzer_archive_structure').invoke_async(self.chunk(b'nope', None, 'bin'))
        self.assertEqual(found['error'], 'not_archive')


class AssertionsStand(ArchivesStandCase):
    def tree(self, spec):
        return self.kernel.rules.kernel_parse_assertion_tree_non_atomic(spec, format='structure', strict=True)

    def check(self, spec, argument):
        return self.tree(spec).check(argument, CheckContext(reason_depth=-1, language='en'))

    async def check_async(self, spec, argument):
        return await self.tree(spec).check_async(argument, CheckContext(reason_depth=-1, language='en'))

    async def test_recognition_is_synchronous_by_head(self):
        lying = self.chunk(zip_bytes({'a.txt': b'a'}), 'application/pdf', 'pdf')
        self.assertIs(self.check({'assert': 'archive.is_content'}, lying), True)
        self.assertIs(self.check({'assert': 'archive.type_in', 'set': ['zip', 'tar']}, lying), True)
        self.assertIsNot(self.check({'assert': 'archive.type_in', 'set': ['rar']}, lying), True)
        self.assertIsNot(self.check({'assert': 'archive.is_content'}, self.chunk(b'text', None, 'txt')), True)

    async def test_members_and_contents(self):
        chunk = self.zip()
        names = {'assert': 'archive.every_name_matches', 'kind': 'file',
                 'inner': {'assert': 'str.suffix_from_last_in', 'marker': '.', 'values': ['txt', 'csv']}}
        self.assertIs(await self.check_async(names, chunk), True)
        count = {'assert': 'archive.member_count_in_range', 'min': 2, 'max': 2}
        self.assertIs(await self.check_async(count, chunk), True)
        sizes = {'assert': 'archive.every_size_matches', 'inner': {'assert': 'num.in_range', 'min': 0, 'max': 6}}
        self.assertIsNot(await self.check_async(sizes, chunk), True)
        content = {'assert': 'archive.every_content_matches',
                   'name_inner': {'assert': 'str.ends_with', 'suffix': '.txt'},
                   'size_inner': {'assert': 'const.true'},
                   'content_inner': {'assert': 'chunk.size_in_range', 'min': 5, 'max': 5}}
        self.assertIs(await self.check_async(content, chunk), True)

    async def test_encryption(self):
        self.assertIs(await self.check_async({'assert': 'archive.is_encrypted'}, self.fixture('sample_7z_aes.7z')), True)
        self.assertIsNot(await self.check_async({'assert': 'archive.is_encrypted'}, self.zip()), True)
        hidden = self.fixture('r5_enc_data.rar')
        self.assertIsNot(await self.check_async({'assert': 'archive.listable_without_extract'}, hidden), True)
        self.assertIs(await self.check_async({'assert': 'archive.listable_without_extract'}, self.zip()), True)


class ViewerStand(ArchivesStandCase):
    async def test_tree_and_info_by_public_function(self):
        viewer = importlib.import_module(f'modules.{MODULE}.public.viewer')
        # `api` от gui — нужен только сам чанк (`api.chunk`). Модуль gui из папки репозитория здесь не импортируется:
        # его имя в процессе тестов занял бы этот пакет, и стенды, которым нужна копия gui, не загрузились бы
        # («внутреннее имя modules.gui уже занято»).
        api_of = lambda chunk: types.SimpleNamespace(chunk=chunk)
        archive = self.chunk(zip_bytes({'docs/readme.txt': b'hello', 'b.txt': b'b'}), 'application/zip', 'zip')
        kind, info = await viewer.render_archive_view('chunk', 'info', {}, api_of(archive))
        self.assertEqual((info['format'], info['file_count'], info['size_bytes']), ('zip', 2, 6))
        kind, tree = await viewer.render_archive_view('chunk', 'tree', {}, api_of(archive))
        self.assertEqual({member['name'] for member in tree['members']}, {'docs/readme.txt', 'b.txt'})
        kind, refused = await viewer.render_archive_view('chunk', 'tree', {}, api_of(self.chunk(b'nope')))
        self.assertEqual(refused, {'error': 'not_archive'})
        self.assertTrue(PASSWORD)


class PoliticsStand(ArchivesStandCase):
    async def test_archives_reach_the_model_as_a_stub_without_own_rules(self):
        """Правил инференса у модуля нет (решение владельца 28.10): ни один эффектор не маршрутизируется, стоковый
        финал инференса («маршрутизатор в съедобный тип, не вышло — плашка») кладёт плашку сам."""
        import os
        from kernel.multimodal import MultimodalError
        from tests.base import ROOT
        self.assertFalse(os.path.exists(os.path.join(ROOT, 'modules', MODULE, '.inference_politics')))
        formats = importlib.import_module(f'modules.{MODULE}.formats')
        for hint in formats.HINTS:
            for target in ('text/plain', 'image/png'):
                with self.assertRaises(MultimodalError, msg=f'{hint} → {target}'):
                    self.kernel.multimodal.kernel_find_route_non_atomic(hint, target)


class IntegrityKindsStand(ArchivesStandCase):
    """Отчёт целостности различает «пароля нет» и «пароль не подошёл» (трасса flute 13.11: на переданный, но не
    принятый либой пароль агент получал «нужен пароль» и просил у человека другой). Различие задаёт вид исключения
    либы; архив подставной — живого образца с отказом пароля на члене у стенда нет (RAR5 со сплошным сжатием и
    шифрованием ждёт версии либы)."""

    def test_missing_and_wrong_password_are_apart(self):
        engine = importlib.import_module(f'modules.{MODULE}.engine')
        al = engine.al
        errors = {'a.txt': None, 'b.txt': al.PasswordRequired('no password'), 'c.txt': al.BadPassword('wrong'),
                  'd.txt': al.CorruptArchive('crc'), 'e.txt': al.UnsupportedFeature('method')}

        class Member:
            def __init__(self, name):
                self.name = name

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def chunks(self, _size):
                if errors[self.name] is not None:
                    raise errors[self.name]
                yield b'x'

        archive = types.SimpleNamespace(
            iter_entries=lambda: [types.SimpleNamespace(name=n, is_dir=False, kind=al.MemberKind.FILE) for n in errors],
            open_member=Member)
        found = engine.integrity(archive)
        self.assertEqual(found['ok'], ['a.txt'])
        self.assertEqual([n for n, _ in found['password']], ['b.txt'])
        self.assertEqual([n for n, _ in found['bad_password']], ['c.txt'])
        self.assertEqual([n for n, _ in found['broken']], ['d.txt'])
        self.assertEqual([n for n, _ in found['unsupported']], ['e.txt'])
