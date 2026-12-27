# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Check in-memory writers against standard readers and the real script worker."""
import io
import random
import tarfile
import zipfile
from unittest.mock import patch

from tests.stand.archives.test_doors import _ArchiveFacadeCase
from tests.stand.typhon_heavy._snapshots import SnapshotChecks


def contents(data):
    src = io.BytesIO(data)
    if data.startswith(b'PK'):
        with zipfile.ZipFile(src) as z:
            return {n: z.read(n) for n in z.namelist() if not n.endswith('/')}
    with tarfile.open(fileobj=src) as t:
        return {m.name: t.extractfile(m).read() for m in t if m.isfile()}


class ArchiveSnapshots(SnapshotChecks, _ArchiveFacadeCase):
    async def test_thresholds_and_completed_members(self):
        from modules.archives.lib import archivelib as al
        plain = b'Z' * 100000
        noise = random.Random(120).randbytes(100000)
        name = 'folder/' + 'образец-' * 18
        for fmt, method in [('zip', 'store'), ('zip', 'deflate'), ('tar', ''), ('tar.gz', '')]:
            with self.subTest(fmt=fmt, method=method):
                w = al.create(format=fmt, method=method)
                self.assertEqual(contents(w.snapshot(20000)), {})
                w.add_dir('folder')
                w.add_file('empty', b'')
                w.add_file(name, plain, mtime=1700000000)
                w.add_stream('noise', [noise[:852], noise[852:]], size=None if method else len(noise))
                pos = w._fp.tell()
                data = w.snapshot(1 << 20)
                expected = {'empty': b'', name: plain, 'noise': noise}
                self.assertEqual(contents(data), expected)
                with al.open(data) as archive:
                    self.assertEqual(archive.read(name), plain)
                    self.assertEqual(archive.read('noise'), noise)
                for n in (0, pos - 1, len(data) - 1):
                    with self.assertRaises(al.SnapshotUnavailable):
                        w.snapshot(n)
                for n in (len(data), len(data)+1):
                    self.assertEqual(w.snapshot(n), data)
                self.assertEqual(w._fp.tell(), pos)
                self.assertEqual(w._creature.cortisol_live, 0)
                w.add_file('b', b'B')
                final = w.snapshot(1 << 20)
                w.close()
                self.assertEqual(w.getvalue(), final)
                self.assertEqual(contents(final), {**expected, 'b': b'B'})
                self.assertEqual(contents(data), expected)

    async def test_unfinished_and_failed_members(self):
        from modules.archives.lib import archivelib as al
        w = al.create()
        with w.stream('member') as write:
            write(b'one')
            with self.assertRaises(al.SnapshotUnavailable):
                w.snapshot(2000)
            write(b'two')
        with self.assertRaises(al.ArchiveError):
            write(b'after')
        self.assertEqual(contents(w.snapshot(2000)), {'member': b'onetwo'})

        def broken():
            yield b'piece'
            raise OSError('stopped')

        for fmt in ('zip', 'tar', 'tar.gz'):
            w = al.create(format=fmt)
            with self.assertRaises(OSError):
                w.add_stream('partial', broken(), size=50)
            with self.assertRaises(al.SnapshotUnavailable):
                w.snapshot(1 << 20)
            w.close()
            with self.assertRaises(al.ArchiveError):
                w.getvalue()
        w = al.create(format='tar')
        with self.assertRaises(al.ArchiveError):
            w.add_stream('wrong', [b'x'], size=2)
        with self.assertRaises(al.SnapshotUnavailable):
            w.snapshot(20000)

    async def test_caught_error_inside_stream_cannot_publish_bad_crc(self):
        from modules.archives.lib import archivelib as al
        w = al.create(method='store')
        with self.assertRaisesRegex(al.ArchiveError, 'failed write'):
            with w.stream('member') as write:
                with patch.object(w._sink, 'write', side_effect=OSError('stopped')):
                    with self.assertRaises(OSError):
                        write(b'interrupted')
                with self.assertRaises(al.ArchiveError):
                    write(b'more')
        with self.assertRaisesRegex(al.SnapshotUnavailable, 'Rebuild'):
            w.snapshot(2000)
        w.close()
        with self.assertRaises(al.ArchiveError):
            w.getvalue()
        self.assertEqual(w._creature.cortisol_live, 0)

    async def test_snapshot_failure_releases_only_its_own_memory(self):
        from modules.archives.lib import archivelib as al
        for cap in (100, 1070, 1150):
            w = al.create(limits=al.Limits(max_memory=cap))
            w._creature.charge(17)
            w.add_file('a', b'A' * 10)
            with self.assertRaises(al.CortisolCeiling):
                w.snapshot(2000)
            self.assertEqual(w._creature.cortisol_live, 17)
        w = al.create(format='tar.gz')
        w.add_file('a', b'A')
        with patch.object(w, '_finish_archive', side_effect=RuntimeError('stop')):
            with self.assertRaisesRegex(RuntimeError, 'stop'):
                w.snapshot(2000)
        self.assertEqual(w._creature.cortisol_live, 0)
        self.assertEqual(contents(w.snapshot(2000)), {'a': b'A'})

    async def test_writer_export_lifecycle(self):
        for mode, mime, ext in [('zip', 'application/zip', 'zip'), ('', 'application/x-tar', 'tar'),
                                (':gz', 'application/gzip', 'tgz'), (':bz2', 'application/x-bzip2', 'tbz2'),
                                (':xz', 'application/x-xz', 'txz')]:
            with self.subTest(ext=ext):
                if mode == 'zip':
                    init = 'import zipfile\nz = zipfile.ZipFile(None, "w", zipfile.ZIP_DEFLATED)'
                    add = 'z.writestr("a", b"A")'
                else:
                    init = f'import tarfile\nz = tarfile.open(mode="w{mode}")'
                    add = 'm = tarfile.TarInfo("a")\nm.size = 1\nz.addfile(m, b"A")'
                second = add.replace('"a"', '"b"').replace('"A"', '"B"')
                chunks = await self.snapshots('Archives', f'''{init}
{add}
print(z, end="")
publish_result("left", z, "right", sep="", end="")
{second}
publish_result(z, end="")
data = z.getvalue()
publish_result(z, data, sep="", end="")
z''', returning=True)
                self.assertEqual(len(chunks), 6)
                left, first, right, second, ready, raw = chunks
                self.assertEqual([left.text, right.text], ['left', 'right'])
                data = self.payload(raw)
                self.matches(ready, (data, mime, ext))
                self.matches(ready, self.result.value)
                self.assertEqual(contents(data), {'a': b'A', 'b': b'B'})
                if mode in (':bz2', ':xz'):
                    for c in [first, second, *self.preview]:
                        self.assertIn('getvalue()', c.text)
                else:
                    self.matches(first, (self.payload(self.preview[0]), mime, ext))
                    self.assertEqual(contents(self.payload(first)), {'a': b'A'})
                    self.matches(second, self.result.value)

    async def test_provider_settings_and_schema(self):
        from modules.archives.schema import CreateSettings
        from modules.typhon_heavy.lib import typhon_heavy as lib
        from kernel.serialization import kernel_serialize_value_non_atomic
        self.assertEqual(CreateSettings().max_snapshot_bytes, 67108864)
        for bad in (-1, True, 2.5, '2'):
            with self.assertRaises(ValueError):
                CreateSettings(max_snapshot_bytes=bad)
        await self.catalog_ready()
        original = lib.get_provider_settings()
        try:
            for n in (0, 21, 22, 23, None):
                lib.set_provider_settings(None if n is None else kernel_serialize_value_non_atomic(
                    {'archives': {'create': {'max_snapshot_bytes': n}}}))
                chunks = await self.snapshots('Archives', '''import zipfile
z = zipfile.ZipFile(None, "w")
publish_result(z, end="")
z.writestr("b", b"b")
z.getvalue()
publish_result(z, end="")
"done"''')
                if n in (0, 21):
                    self.assertIn('getvalue()', chunks[0].text)
                else:
                    self.assertEqual(contents(self.payload(chunks[0])), {})
                self.assertEqual(contents(self.payload(chunks[1])), {'b': b'b'})
        finally:
            lib.set_provider_settings(original)

    async def test_disk_writer_and_reader(self):
        chunks = await self.snapshots('Archives', f'''import zipfile
path = "{self.work}/disk.zip"
with zipfile.ZipFile(path, "w") as z:
    z.writestr("a", "A")
    publish_result(z, end="")
    z.writestr("b", "B")
with zipfile.ZipFile(path) as r:
    publish_result(r, end="")
publish_result(file=path)
"done"''')
        self.assertIn('publish_result(file=path)', chunks[0].text)
        self.assertIn('reader', chunks[1].text)
        self.assertEqual(contents(self.payload(chunks[2])), {'a': b'A', 'b': b'B'})

    async def test_open_writers_in_all_channels(self):
        await self.routes('Archives', '''import zipfile
obj = zipfile.ZipFile(None, "w")
obj.writestr("a", "ABC")''', 'zip')
        await self.routes('Archives', '''import tarfile
obj = tarfile.open(mode="w:gz")
item = tarfile.TarInfo("a")
item.size = 3
obj.addfile(item, b"ABC")''', 'tgz')
