# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""First-run acceptance against the production GUI. Run as python -m tests.stand.gui.run_first_provider_browser."""
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time

from tests.stand.inference._http_stub import HttpStub, Reply
from tests.stand.inference import lmstudio_server

ROOT = Path(__file__).resolve().parents[3]
MODEL = 'deepseek-flash'
ANSWER = 'FIRST-CONNECTION-OK'


def exercise(root, endpoint, credential=None, *, dialect=None, model='', answer=ANSWER):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    profile = root / 'settings'
    for name in ('gui', 'files'):
        (profile / 'modules' / name).mkdir(parents=True)
    (profile / 'modules/gui/settings.toml').write_text(f'[server]\nport = {port}\nopen_browser = true\n')
    (profile / 'modules/files/settings.toml').write_text(f'[working_dir]\noverride = "{root}/agent-files"\n')
    if dialect:
        settings = profile / 'modules/inference/settings.toml'
        settings.parent.mkdir()
        settings.write_text(f'default_provider = "LMStudio"\n[providers.LMStudio]\nfamily = "OPENAI_CHAT"\n'
                            f'dialect = "{dialect}"\nplacement = "local"\nbase_url = "{endpoint}"\n'
                            f'default_model = "{model}"\n')
    (root / 'agent-files').mkdir()
    link = root / 'gui-link'
    capture = root / 'capture-browser'
    capture.write_text('#!/bin/sh\nprintf "%s" "$1" > "' + str(link) + '"\n')
    capture.chmod(0o700)
    env = dict(os.environ, BROWSER=f'{capture} %s')
    diagnostic = root / 'launch.log'
    with diagnostic.open('wb') as log:
        gui = subprocess.Popen([sys.executable, '-m', 'launch.main', '--settings_dir=' + str(profile),
                                '--kernel_table=' + str(ROOT / 'kernel_table.toml'),
                                '--modules_table=' + str(ROOT / 'modules_table.toml')], cwd=ROOT, env=env,
                               stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log,
                               start_new_session=True)
    try:
        until = time.monotonic() + 80
        while not link.exists() or not link.stat().st_size:
            if gui.poll() is not None or time.monotonic() > until:
                raise RuntimeError('GUI launch did not open a browser')
            time.sleep(.1)
        options = dict(url=link.read_text(), endpoint=endpoint, key=credential, answer=answer,
                       savedLocal=dialect, ambiguous=dialect == 'generic' and not model,
                       chromium=shutil.which('chromium') or shutil.which('google-chrome'),
                       profile=str(root / 'browser'))
        subprocess.run(['node', str(ROOT / 'tests/frontend/first-provider-browser.mjs')],
                       input=json.dumps(options), text=True, timeout=160, check=True)
        if options['ambiguous']:
            until = time.monotonic() + 30
            while 'выберите модель явно' not in diagnostic.read_text(errors='replace'):
                if time.monotonic() > until:
                    errors = [line for line in diagnostic.read_text(errors='replace').splitlines()
                              if 'inference.provider_unavailable' in line]
                    raise AssertionError(f'Expected an ambiguous model diagnostic, got {errors}')
                time.sleep(.1)
        for file in profile.rglob('*.toml'):
            if credential and credential.encode() in file.read_bytes():
                raise RuntimeError('Secret appeared in plain settings')
    finally:
        if gui.poll() is None:
            os.killpg(gui.pid, signal.SIGTERM)
        try:
            gui.communicate(timeout=20)
        except subprocess.TimeoutExpired:
            os.killpg(gui.pid, signal.SIGKILL)
            gui.communicate()


def main():
    key = 'loopback-test-only'
    stub = HttpStub()
    try:
        stub.on('/v1/models', Reply(200, [json.dumps({'data': [{'id': MODEL}, {'id': 'another-model'}]})],
                                    content_type='application/json'))
        message = {'id': 'test', 'model': MODEL, 'choices': [{'index': 0, 'delta': {'content': ANSWER},
                                                               'finish_reason': 'stop'}]}
        stub.on('/v1/chat/completions', Reply(200, ['data: ' + json.dumps(message) + '\n\ndata: [DONE]\n\n']))
        with tempfile.TemporaryDirectory() as folder:
            exercise(Path(folder), stub.base_url, key)
        calls = [(headers, json.loads(body)) for method, path, headers, body in stub.requests
                 if method == 'POST' and path == '/v1/chat/completions']
        assert calls and all(b['model'] == MODEL for _, b in calls)
        assert all({k.lower(): v for k, v in h.items()}.get('authorization') == 'Bearer ' + key for h, _ in calls)
    finally:
        stub.close()
    for dialect, model in [('generic', ''), ('generic', lmstudio_server.LOADED), ('lmstudio', '')]:
        with lmstudio_server.running() as server, tempfile.TemporaryDirectory() as folder:
            exercise(Path(folder), server.base_url, dialect=dialect, model=model, answer=server.answer)
            print(dialect, server.calls, flush=True)
            posts = [name for method, path, name in server.calls if method == 'POST']
            if dialect == 'generic' and not model:
                assert ('GET', '/v1/models', None) in server.calls and not posts
            else:
                assert posts and all(name == lmstudio_server.LOADED for name in posts)
            if dialect == 'lmstudio':
                assert ('GET', '/api/v1/models', None) in server.calls


if __name__ == '__main__':
    main()
