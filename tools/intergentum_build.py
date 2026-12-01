# SPDX-License-Identifier: Apache-2.0
"""PEP 517 backend for Intergentum. Build releases from a clean source tree."""
import ast
import base64
import csv
import hashlib
import io
from pathlib import Path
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


def runtime_files():
    for directory in ("kernel", "launch", "sync", "modules"):
        for path in sorted((ROOT / directory).rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts and path.suffix not in (".pyc", ".pyo"):
                yield path.relative_to(ROOT).as_posix()
    yield "kernel_table.toml"
    yield "modules_table.toml"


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
        def add(name, data):
            wheel.writestr(name, data)
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
            writer.writerow((name, "sha256=" + digest, len(data)))

        for name in runtime_files():
            add(name, (ROOT / name).read_bytes())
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
        for name in dict.fromkeys((*runtime_files(), PROJECT["readme"], *PROJECT["license-files"],
                     "tools/intergentum_build.py", "pyproject.toml")):
            archive.add(ROOT / name, arcname=f"{STEM}/{name}", recursive=False)
        data = metadata()
        entry = tarfile.TarInfo(f"{STEM}/PKG-INFO")
        entry.size = len(data)
        archive.addfile(entry, io.BytesIO(data))
    return filename