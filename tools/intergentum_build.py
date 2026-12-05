# SPDX-License-Identifier: Apache-2.0
"""PEP 517 backend for Intergentum. Build releases from a clean source tree."""
import ast
import base64
import csv
import hashlib
import io
import json
from pathlib import Path, PureWindowsPath
import subprocess
import tarfile
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
NAME = PROJECT["name"]
TREE = ast.parse((ROOT / "kernel/__init__.py").read_bytes())
VERSION, = (ast.literal_eval(node.value) for node in TREE.body
            if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name)
            and target.id == "__version__" for target in node.targets))
STEM = f"{NAME}-{VERSION}"


SOURCE_LIST = "INTERGENTUM-SOURCES.json"


def source_files():
    """Return repository paths and Git modes, including when rebuilding an sdist without Git."""
    if (ROOT / ".git").exists():
        subprocess.run(["git", "diff", "--quiet", "HEAD", "--"], cwd=ROOT, check=True)
        listing = subprocess.check_output(["git", "ls-tree", "-rz", "HEAD"], cwd=ROOT)
        entries = {}
        for record in listing.split(b"\0")[:-1]:
            header, name = record.split(b"\t", 1)
            entries[name.decode("utf-8")] = int(header.split()[0], 8)
    else:
        entries = json.loads((ROOT / SOURCE_LIST).read_text("utf-8"))

    for name, mode in entries.items():
        path = ROOT / name
        if (mode not in (0o100644, 0o100755) or name in (SOURCE_LIST, "PKG-INFO")
                or PureWindowsPath(name).anchor or "\\" in name
                or any(part in ("", ".", "..", ".git") for part in name.split("/"))
                or path.resolve() != path or not path.is_file()):
            raise ValueError(f"Unsupported source entry: {name!r}")
    return entries


def pypi_readme():
    text = (ROOT / PROJECT["readme"]).read_text("utf-8")
    repo = PROJECT["urls"]["Repository"].rstrip("/")
    raw = repo.replace("https://github.com/", "https://raw.githubusercontent.com/", 1)
    return (text.replace("](assets/", f"]({raw}/main/assets/")
                .replace('href="README.', f'href="{repo}/blob/main/README.'))


def metadata():
    headers = [
        "Metadata-Version: 2.4", f"Name: {NAME}", f"Version: {VERSION}",
        f"Summary: {PROJECT['description']}", f"Requires-Python: {PROJECT['requires-python']}",
        f"License-Expression: {PROJECT['license']}", "Description-Content-Type: text/markdown",
    ]
    headers.append("Author: " + ", ".join(author["name"] for author in PROJECT["authors"]))
    headers.append("Keywords: " + ",".join(PROJECT["keywords"]))
    headers.extend(f"Classifier: {value}" for value in PROJECT["classifiers"])
    headers.extend(f"License-File: {path}" for path in PROJECT["license-files"])
    headers.extend(f"Project-URL: {key}, {url}" for key, url in PROJECT["urls"].items())
    headers.extend(f"Requires-Dist: {dep}" for dep in PROJECT["dependencies"])
    return ("\n".join(headers) + "\n\n" + pypi_readme()).encode()


def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
    filename = STEM + "-py3-none-any.whl"
    info = STEM + ".dist-info/"
    records = io.StringIO(newline="")
    writer = csv.writer(records, lineterminator="\n")
    with zipfile.ZipFile(Path(wheel_directory) / filename, "w", zipfile.ZIP_DEFLATED) as wheel:
        def add(name, data, mode=0o100644):
            member = zipfile.ZipInfo(name)
            member.create_system = 3
            member.external_attr = mode << 16
            wheel.writestr(member, data, compress_type=zipfile.ZIP_DEFLATED)
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
            writer.writerow((name, "sha256=" + digest, len(data)))

        for name, mode in source_files().items():
            add(f"{NAME}/{name}", (ROOT / name).read_bytes(), mode)
        for name in PROJECT["license-files"]:
            add(info + "licenses/" + name, (ROOT / name).read_bytes())
        add(info + "METADATA", metadata())
        add(info + "WHEEL", b"Wheel-Version: 1.0\nGenerator: intergentum_build\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        scripts = "".join(f"{key} = {value}\n" for key, value in PROJECT["scripts"].items())
        add(info + "entry_points.txt", ("[console_scripts]\n" + scripts).encode())
        writer.writerow((info + "RECORD", "", ""))
        wheel.writestr(info + "RECORD", records.getvalue().encode())
    return filename


def build_sdist(sdist_directory, config_settings=None):
    filename = STEM + ".tar.gz"
    with tarfile.open(Path(sdist_directory) / filename, "w:gz", format=tarfile.PAX_FORMAT) as archive:
        entries = source_files()
        for name, mode in entries.items():
            entry = archive.gettarinfo(ROOT / name, arcname=f"{STEM}/{name}")
            entry.mode = mode & 0o777
            with (ROOT / name).open("rb") as source:
                archive.addfile(entry, source)
        for name, data in ((SOURCE_LIST, json.dumps(entries, ensure_ascii=False).encode()), ("PKG-INFO", metadata())):
            entry = tarfile.TarInfo(f"{STEM}/{name}")
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))
    return filename
