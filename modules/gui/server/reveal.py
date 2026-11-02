# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""«Показать в проводнике» для записи дерева файлов (решение владельца 30.10).

Это рабочий стол машины бекенда, не браузера: проводник открывает бекенд, запуском программы ОС актами ядра
`proc.*` (свой процесс не порождаем). Пункт имеет смысл, только когда окно на той же машине — иначе проводник
откроется на чужом экране. Решает адрес клиента: у потока окна (поле `files_reveal` в `hello`) и у самого запроса
`fs_reveal` — адрес петли (127.0.0.0/8, ::1). Окно из сети — пункта нет, даже если сервер слушает сеть.

По ОС (`sys.platform`):
- Windows — `explorer /select, <путь>` с обратными слешами (папка с выделенной записью; код выхода у explorer
  ничего не значит);
- macOS — `open -R <путь>`;
- Linux — DBus `org.freedesktop.FileManager1.ShowItems` через `gdbus` (Nautilus, Dolphin, Nemo — с выделением);
  не вышло — `xdg-open <папка>` (без выделения). Нет графики (`DISPLAY` / `WAYLAND_DISPLAY`) — пункта нет.
Прочие ОС — пункта нет.

Только настоящие файлы ОС: рабочая папка и её содержимое. Тома модуля файлов в проводнике не открыть."""
import os

from kernel.acts import names as act_names

from modules.gui.server import files_tree

PLATFORM_ACT = act_names.PLATFORM_ACT_NAME
ENV_ACT = act_names.ENV_GET_ACT_NAME
SPAWN_ACT = act_names.PROC_SPAWN_ACT_NAME
WAIT_ACT = act_names.PROC_WAIT_ACT_NAME
KILL_ACT = act_names.PROC_KILL_ACT_NAME
CLOSE_ACT = act_names.async_twin(act_names.STDIO_CLOSE_ACT_NAME)
#: Сколько ждать, пока программа ОС отработает (проводник отдаёт управление сразу; запас — на медленный DBus).
WAIT_S = 15
REAP_S = 2
SYSTEMS = ('Windows', 'Darwin', 'Linux')


def system(ctx):
    return ctx.kernel_get_act_atomic(PLATFORM_ACT).run().value.system


def local(address):
    """Клиент на этой же машине: адрес петли (IPv4 127.0.0.0/8, IPv6 ::1, IPv4 в IPv6). Адреса нет — не локальный."""
    text = (address or '').strip().lower()
    if text.startswith('[') and text.endswith(']'):
        text = text[1:-1]
    if text.startswith('::ffff:'):
        text = text[len('::ffff:'):]
    return text == '::1' or text.startswith('127.')


def available(ctx, address):
    """Может ли бекенд показать окну запись в проводнике: окно на этой машине (адрес его запроса — петля) и рабочий
    стол есть."""
    if not local(address):
        return False
    kind = system(ctx)
    if kind not in SYSTEMS:
        return False
    if kind == 'Linux':
        env = ctx.kernel_get_act_atomic(ENV_ACT)
        return bool(env.run('DISPLAY').value or env.run('WAYLAND_DISPLAY').value)
    return True


def commands_for(kind, path, is_dir):
    """Кандидаты запуска по порядку → [(argv, успех по коду: True — только код 0)]."""
    if kind == 'Windows':
        # Проводник понимает в /select только обратные слеши: путь модуля файлов бывает смешанным (корень рабочей папки
        # с «/», части — через os.sep) — с «/» проводник открывает папку по умолчанию (Б-36). Путь — отдельным
        # аргументом после «/select,»: строка с пробелами уйдёт в кавычках как путь, а не вместе с ключом.
        return [(['explorer', '/select,', path.replace('/', '\\')], False)]
    if kind == 'Darwin':
        return [(['open', '-R', path], True)]
    uri = 'file://' + _percent(path)
    folder = path if is_dir else os.path.dirname(path) or path
    return [(['gdbus', 'call', '--session', '--dest', 'org.freedesktop.FileManager1',
              '--object-path', '/org/freedesktop/FileManager1', '--method',
              'org.freedesktop.FileManager1.ShowItems', f"['{uri}']", ''], True),
            (['xdg-open', folder], True)]


async def _run(ctx, argv):
    """Запустить программу ОС, дождаться и прибрать → код выхода или None (не запустилась / не вышла в срок)."""
    act = ctx.kernel_get_act_atomic
    try:
        # Синхронный акт: между рождением процесса и талонами нет точки ожидания — талоны не теряются при отмене.
        talons = act(SPAWN_ACT).run(argv, None, None, True).value
    except OSError:
        return None
    code = None
    try:
        code = (await act(WAIT_ACT).run_async(talons.process, WAIT_S)).value
        if code is None:
            try:
                act(KILL_ACT).run(talons.process, True)
            except OSError:
                pass                                       # группы уже нет — все вышли
            await act(WAIT_ACT).run_async(talons.process, REAP_S)
    finally:
        for stream in (talons.stdin, talons.stdout, talons.stderr):
            await act(CLOSE_ACT).run_async(stream)
    return code


async def reveal(ctx, address, entry_id):
    """Показать запись дерева в проводнике → None (сделано) или код отказа: `unavailable`, `not_found`,
    `not_local_file` (том, не файл ОС), `failed` (программа ОС не справилась)."""
    if not available(ctx, address):
        return 'unavailable'
    found = files_tree.entry_path(ctx, entry_id)
    if found is None:
        return 'not_found'
    if found.get('kind') not in ('f', 'd', 'w', 'l') or not os.path.isabs(found['path']):
        return 'not_local_file'
    kind = system(ctx)
    for argv, strict in commands_for(kind, found['path'], found.get('kind') in ('d', 'w')):
        code = await _run(ctx, argv)
        if code is not None and (code == 0 or not strict):
            return None
    return 'failed'


#: Символы пути, которые в адресе file:// остаются как есть (RFC 3986: незарезервированные и разделитель «/»).
_KEEP = frozenset(b'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~/')


def _percent(path):
    """Путь → часть адреса file:// (UTF-8, остальное — %XX). Своё: `urllib` — дверь наружу, ему в модуле не место."""
    return ''.join(chr(byte) if byte in _KEEP else f'%{byte:02X}' for byte in path.encode('utf-8'))
