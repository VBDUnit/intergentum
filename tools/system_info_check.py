# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ручная приёмка библиотеки system_info и штатной сессии сборщика.

В репозитории: python tools/system_info_check.py
Сборка одного переносимого файла: python tools/system_info_check.py --bundle PATH.pyz
Интерактивная проверка режимов вывода: python tools/system_info_check.py --display-check
"""
import argparse
import asyncio
import hashlib
import platform
import pprint
import re
import struct
import sys
import tempfile
import traceback
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
OWNER = 'plain_mod'
FIXTURE = 'tests/_dummies/modules_manager/integrity/plain_mod/main.py'
HUNG_PEER = 'tests/stand/system_info/collector_peer.py'
OPERATIONS = ('get_os_info', 'get_cpu_info', 'get_memory_info', 'get_gpu_info', 'get_system_volume',
              'get_storage_devices', 'get_environment')
_FIELDS = {
    'get_os_info': ('family', 'version', 'architecture', 'distribution', 'distribution_version'),
    'get_cpu_info': ('model', 'logical_count', 'physical_count'),
    'get_memory_info': ('total_bytes', 'available_bytes'),
    'get_gpu_info': ('name', 'vendor_id', 'device_id', 'dedicated_bytes', 'unified_memory'),
    'get_system_volume': ('total_bytes', 'available_bytes'),
    'get_storage_devices': ('model', 'capacity_bytes', 'kind'),
}
_BASELINE = {
    'get_os_info': ('family', 'version', 'architecture'),
    'get_cpu_info': ('logical_count',),
    'get_memory_info': ('total_bytes',),
    'get_system_volume': ('total_bytes', 'available_bytes'),
}
_DISPLAY_STEPS = (
    ('surround_off', 'Turn Surround off.'),
    ('surround_on', 'Turn Surround on and select the mode without bezel correction.'),
    ('surround_bezel', 'Select a bezel-corrected Surround mode if available.'),
    ('hdr_off', 'Use one physical output if possible. Turn desktop HDR off on the display under test.'),
    ('hdr_on', 'Turn desktop HDR on on the same display.'),
    ('8_bpc', 'Select an 8 bpc output mode.'),
    ('10_bpc', 'Select a 10 bpc output mode.'),
    ('rgb_full', 'Select RGB Full on the output under test.'),
    ('rgb_limited', 'Select RGB Limited on the same output.'),
    ('ycbcr', 'Select an available YCbCr mode on the same output.'),
)
_LAUNCHER = '''\
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile

if sys.version_info < (3, 11):
    sys.exit("This check needs Python 3.11 or newer.")

archive = Path(sys.argv[0]).resolve()
sys.dont_write_bytecode = True
with tempfile.TemporaryDirectory(prefix="intergentum-check-") as directory:
    with ZipFile(archive) as bundle:
        bundle.extractall(directory)
    sys.path.insert(0, directory)
    from tools.system_info_check import main
    code = main(report_directory=archive.parent)
sys.exit(code)
'''


def _payload():
    files = [Path(FIXTURE), Path(HUNG_PEER), Path('tools/system_info_check.py'),
             Path('tests/__init__.py'), Path('tests/stand/__init__.py'), Path('tests/stand/system_info/__init__.py')]
    for folder in ('kernel', 'sync', 'launch', 'modules/hardware'):
        files.extend(path.relative_to(ROOT) for path in (ROOT / folder).rglob('*.py')
                     if path.is_file())
    for relative in ('LICENSE', 'NOTICE'):
        if (ROOT / relative).is_file():
            files.append(Path(relative))
    return sorted(files)


def _bundle(target):
    entries = _payload()
    digest = hashlib.sha256()
    with zipfile.ZipFile(target, 'x', compression=zipfile.ZIP_DEFLATED) as archive:
        for relative in entries:
            content = (ROOT / relative).read_bytes()
            name = relative.as_posix()
            archive.writestr(name, content)
            digest.update(name.encode() + b'\0' + content + b'\0')
        for package in ('tools', 'modules'):
            archive.writestr(f'{package}/__init__.py', '')
        archive.writestr('__main__.py', _LAUNCHER)
        archive.writestr('system_info_check_build.txt', digest.hexdigest() + '\n')
    print(target)


def _safe(value):
    if isinstance(value, str):
        return ''.join(char for char in value if char.isprintable())[:240]
    if type(value) in (int, bool, float) or value is None:
        return value
    return None


def _record(source, names):
    return {field: _safe(source.get(field)) for field in names}


def _public_result(name, reply):
    data = reply['data']
    if isinstance(data, dict) and name == 'get_environment':
        data = {key: _record(data[key], ('status', 'kind')) | {
                    'evidence': tuple(_safe(item) for item in data[key].get('evidence', ()))
                } for key in ('vm', 'container', 'wsl') if isinstance(data.get(key), dict)}
    elif isinstance(data, dict):
        data = _record(data, _FIELDS[name])
    elif isinstance(data, (tuple, list)):
        data = [_record(item, _FIELDS[name]) for item in data if isinstance(item, dict)]
    else:
        data = None
    return {'status': _safe(reply['status']), 'data': data, 'scope': _safe(reply['scope']),
            'issues': [_record(item, ('field', 'reason', 'item')) for item in reply['issues']
                       if isinstance(item, dict)]}


def _diagnostic(error, worker_text=''):
    chain = []
    while error is not None and len(chain) < 3:
        item = {'type': type(error).__name__}
        for field in ('errno', 'winerror'):
            code = getattr(error, field, None)
            if type(code) is int:
                item[field] = code
        locations = traceback.extract_tb(error.__traceback__)[-4:]
        item['location'] = [f'{Path(frame.filename).name}:{frame.lineno} in {frame.name}' for frame in locations]
        chain.append(item)
        error = error.__cause__
    remote = []
    for line in worker_text.splitlines():
        location = re.fullmatch(r'\s*File ".*[/\\]([^/\\"]+\.py)", line (\d+), in ([\w<>]+)', line)
        if location:
            filename, number, function = location.groups()
            remote.append(f'{filename}:{number} in {function}')
        elif re.match(r'^\w+(?:Error|Exception):', line):
            remote.append(line.partition(':')[0])
    return {'errors': chain, 'collector': remote[-8:]}


def _verdict(name, reply, native_arm_mac, guest):
    status = reply['status']
    data = reply['data']
    if name in _BASELINE:
        if not isinstance(data, dict) or any(data.get(field) is None for field in _BASELINE[name]):
            return 'FAIL'
    if name in ('get_memory_info', 'get_system_volume') and isinstance(data, dict):
        total = data['total_bytes']
        available = data.get('available_bytes')
        if type(total) is not int or total <= 0 or (available is not None and not 0 <= available <= total):
            return 'FAIL'
    if name == 'get_cpu_info' and (type(data['logical_count']) is not int or data['logical_count'] <= 0):
        return 'FAIL'
    if name == 'get_gpu_info' and native_arm_mac and not guest:
        if not isinstance(data, list) or not any(item.get('unified_memory') is True for item in data):
            return 'CHECK'
    if status == 'ok' or (status == 'partial' and name in _BASELINE):
        return 'PASS'
    return 'CHECK'


async def _run_checks(report, display_mode=None):
    from kernel.action_context import ActionFrame, frame_scope
    from kernel.kernel import Kernel
    from kernel.modules.context import ModuleContext
    from kernel.settings import KernelSettings
    from modules.hardware import session

    with tempfile.TemporaryDirectory(prefix='intergentum-test-state-') as directory:
        state = Path(directory)
        module = state / 'modules' / OWNER
        module.mkdir(parents=True)
        (module / 'main.py').write_bytes((ROOT / FIXTURE).read_bytes())
        swap = state / 'swap'
        swap.mkdir()
        settings = KernelSettings(kernel_clock_period_ms=20, block_swap_dir=str(swap), kernel_language='en')
        kernel = Kernel(settings=settings)
        try:
            kernel.kernel_attach_event_loop_non_atomic()
            kernel.modules.kernel_load_modules_non_atomic(str(module.parent), {})
            if not kernel.modules.kernel_module_exists_atomic(OWNER):
                raise RuntimeError('test owner module did not load')
            ctx = ModuleContext(kernel, kernel.modules, OWNER)
            with frame_scope(ActionFrame(kind='module_function', module=OWNER)):
                if display_mode is not None:
                    await _check_display(report, session, ctx, interactive=display_mode == 'guided')
                else:
                    await _check_inventory(report, session, ctx, kernel.acts.quarantine_for_kernel())
                    await _check_timeout(report, session, ctx)
        finally:
            await kernel.kernel_shutdown_async()


async def _check_inventory(report, session, ctx, quarantine):
    collector = session.CollectorSession(ctx, str(ROOT))
    try:
        await collector.open_async()
        pid = collector.pid
        talons = quarantine.talon_count()
        retired = quarantine._revoked.size()
        raw = {}
        for name in OPERATIONS:
            try:
                reply = await collector.request_async(name)
                raw[name] = _public_result(name, reply)
            except Exception as error:
                report[name] = {'verdict': 'FAIL', **_diagnostic(error)}
        guest = raw.get('get_environment', {}).get('data') or {}
        guest_vm = guest.get('vm', {}).get('status') == 'detected'
        native_arm_mac = sys.platform == 'darwin' and platform.machine().lower() == 'arm64'
        for name, reply in raw.items():
            report[name] = {'verdict': _verdict(name, reply, native_arm_mac, guest_vm), **reply}

        await _check_selected(report, collector)
        stable = collector.pid == pid and quarantine.talon_count() == talons
        for _ in range(5):
            await asyncio.sleep(1)
            poll = await collector.request_async('get_memory_info')
            stable &= (collector.pid == pid and quarantine.talon_count() == talons
                       and quarantine._revoked.size() == retired and poll['status'] in ('ok', 'partial'))
        report['session_reuse'] = {'verdict': 'PASS' if stable else 'FAIL', 'polls': 5, 'interval_seconds': 1}
    except Exception as error:
        report['session_reuse'] = {'verdict': 'FAIL', **_diagnostic(error)}
    finally:
        try:
            await collector.close_async()
            await collector.close_async()
            report['session_close'] = {'verdict': 'PASS' if collector.pid is None else 'FAIL'}
        except Exception as error:
            report['session_close'] = {'verdict': 'FAIL', **_diagnostic(error)}


async def _check_selected(report, collector):
    from modules.hardware.lib.system_info.fields import FIELDS

    try:
        selected = ('os_name', 'ram_total_bytes')
        focused = await collector.collect_async(lambda: selected, timeout=10)
        full = await collector.collect_async(lambda: tuple(FIELDS), timeout=30)
        matching = all(focused['fields'][name] == full['fields'][name] for name in selected)
        verdict = 'PASS' if matching else 'FAIL'
        report['selected_fields'] = {'verdict': verdict, 'focused': focused, 'full': full}
    except Exception as error:
        report['selected_fields'] = {'verdict': 'FAIL', **_diagnostic(error)}


async def _check_display(report, session, ctx, *, interactive):
    from modules.hardware.lib.system_info.fields import FIELDS

    names = tuple(name for name, (group, _, _) in FIELDS.items() if group == 'display_info')
    collector = session.CollectorSession(ctx, str(ROOT))
    snapshots = {}
    first_pid = None
    reused = True
    steps = _DISPLAY_STEPS if interactive else (('current', 'Reading current display settings.'),)
    if interactive:
        print('Check each captured mode against Windows Advanced Display and the NVIDIA Control Panel.')
    try:
        for step, instruction in steps:
            print(f'\n{instruction}')
            action = _display_action() if interactive else ''
            if action == 'q':
                break
            if action == 's':
                continue
            sample = await collector.collect_async(lambda: names, timeout=15)
            snapshots[step] = sample
            first_pid = collector.pid if first_pid is None else first_pid
            reused &= collector.pid is not None and collector.pid == first_pid
            print(pprint.pformat(sample, width=110, sort_dicts=False))
        verdict = 'FAIL' if not reused else 'PASS' if len(snapshots) >= 2 else 'CHECK'
        report['display_session_reuse'] = {'verdict': verdict, 'samples': len(snapshots)}
    except Exception as error:
        report['display_session_reuse'] = {'verdict': 'FAIL', **_diagnostic(error)}
    finally:
        report['display_samples'] = {step: snapshots.get(step, 'not checked') for step, _ in steps}
        await collector.close_async()


def _display_action():
    while True:
        try:
            action = input('Enter to capture, S to skip, Q to finish: ').strip().casefold()
        except EOFError:
            return 'q'
        if action in ('', 's', 'q'):
            return action


async def _check_timeout(report, session, ctx):
    collector = session.CollectorSession(ctx, str(ROOT))
    try:
        with patch.object(session, '_WORKER', 'tests.stand.system_info.collector_peer'):
            await collector.open_async()
            pid = collector.pid
            try:
                await collector.request_async('get_os_info', timeout=0.5)
            except TimeoutError:
                timed_out = collector.pid is None and not ctx.kernel_get_act_atomic(
                    'sys.process.alive').run(pid).value
            else:
                timed_out = False
        reply = await collector.request_async('get_os_info')
        restarted = collector.pid != pid and reply['status'] in ('ok', 'partial')
        report['timeout_and_restart'] = {'verdict': 'PASS' if timed_out and restarted else 'FAIL',
                                         'timed_out_and_reaped': timed_out, 'restarted': restarted}
    except Exception as error:
        report['timeout_and_restart'] = {'verdict': 'FAIL', **_diagnostic(error)}
    finally:
        try:
            await collector.close_async()
        except Exception as error:
            report['timeout_close'] = {'verdict': 'FAIL', **_diagnostic(error)}


def _write_report(report, directory):
    body = 'Intergentum system information acceptance\n\n' + pprint.pformat(report, width=110, sort_dicts=False) + '\n'
    for repeat in range(1000):
        suffix = f'-{repeat}' if repeat else ''
        path = directory / f'intergentum-system-info-report{suffix}.txt'
        try:
            with path.open('x', encoding='utf-8') as stream:
                stream.write(body)
        except FileExistsError:
            continue
        print(body)
        print(f'Report saved: {path}')
        return
    raise OSError('could not choose a report filename')


def main(argv=None, *, report_directory=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--bundle', type=Path, help='build a self-contained Python archive')
    mode.add_argument('--display-check', dest='display_mode', action='store_const', const='guided',
                      help='capture display modes in one interactive session')
    mode.add_argument('--display-snapshot', dest='display_mode', action='store_const', const='current',
                      help='capture current display settings once')
    args = parser.parse_args(argv)
    if args.bundle:
        _bundle(args.bundle)
        return 0
    if sys.version_info < (3, 11):
        parser.error('Python 3.11 or newer is required')
    sys.path.insert(0, str(ROOT))
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(errors='backslashreplace')
    build = ROOT / 'system_info_check_build.txt'
    report = {'build': build.read_text(encoding='ascii').strip() if build.is_file() else 'checkout',
              'platform': sys.platform, 'python': platform.python_version(), 'python_architecture': platform.machine(),
              'python_bits': struct.calcsize('P') * 8}
    try:
        asyncio.run(_run_checks(report, display_mode=args.display_mode))
    except Exception as error:
        report['harness'] = {'verdict': 'FAIL', **_diagnostic(error)}
    _write_report(report, report_directory or Path.cwd())
    return int(any(item.get('verdict') == 'FAIL' for item in report.values() if isinstance(item, dict)))


if __name__ == '__main__':
    sys.exit(main())
