# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Check release artifacts against the paths, bytes and executable bits committed in Git."""
import hashlib
from pathlib import Path
import subprocess
import sys
import tarfile
import zipfile


def blob_id(data):
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def verify(entries, expected):
    missing = expected.copy()
    for path, executable, data in entries:
        actual = (executable, blob_id(data))
        if missing.pop(path, None) != actual:
            raise ValueError(f"Unexpected, duplicated or changed release file: {path}")
    if missing:
        raise ValueError(f"Missing release files: {sorted(missing)}")


def main(sdist, wheel):
    expected = {}
    listing = subprocess.check_output(["git", "ls-tree", "-rz", "HEAD"])
    for record in listing.split(b"\0")[:-1]:
        header, path = record.split(b"\t", 1)
        mode, _, digest = header.decode().split()
        expected[path.decode()] = (mode == "100755", digest)

    prefix = Path(sdist).name.removesuffix(".tar.gz") + "/"
    with tarfile.open(sdist) as archive:
        if any(not m.name.startswith(prefix) for m in archive.getmembers()):
            raise ValueError("Source archive contains files outside its release directory")
        verify(((m.name.removeprefix(prefix), bool(m.mode & 0o111), archive.extractfile(m).read())
                for m in archive if m.name not in (prefix + "PKG-INFO", prefix + "INTERGENTUM-SOURCES.json")), expected)
    with zipfile.ZipFile(wheel) as archive:
        info = prefix[:-1] + ".dist-info/"
        verify(((m.filename.removeprefix("intergentum/"), bool((m.external_attr >> 16) & 0o111), archive.read(m))
                for m in archive.infolist() if not m.filename.startswith(info)), expected)
        if any(not m.startswith(("intergentum/", info)) for m in archive.namelist()):
            raise ValueError("Wheel contains files outside its private directory and distribution metadata")


if __name__ == "__main__":
    main(*sys.argv[1:])
