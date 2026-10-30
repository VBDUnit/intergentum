# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Строки серверов в настройках модуля (`[servers.<сервер>]`, свиток «Серверы» окна настроек): по строке на каждый
сервер всех подключённых файлов конфигов. Модуль заводит строку сам, когда сервер впервые появился (`enabled = true`,
откуда он), и держит в ней состояние словами — «работает, тулов: 12», «упал: …», «нужен вход». Человек правит
`enabled` (тумблер поверх конфига: чужой файл модуль не трогает) и переопределения сервера (`lift`, `prefix`).

Сервер, которого больше нет в конфигах, строку не теряет: в ней — правки человека; состояние — «нет в конфигах».
Пишется только изменившееся и одной записью на проход; проходы сливаются (`Rerun`). Имя сервера, которое не годится
ключом раздела (точка, пробел, иное вне `A-Za-z0-9_-`), строки не получает: адресовать его в настройках нельзя.
"""
import re

from modules.mcp_tools import own_settings
from modules.mcp_tools.servers.rerun import Rerun

SECTION = 'servers'
#: Ключ раздела настроек без кавычек (TOML bare key) — шаблон из кода.
BARE_KEY = re.compile(r'[A-Za-z0-9_-]+')
#: Сколько символов причины падения показать в строке состояния.
REASON_CHARS = 160
#: Раздел импортов чужих клиентов и пределы их строки состояния: тулов на сервер, символов на строку.
IMPORTS = 'imports'
TOOLS_SHOWN = 15
IMPORT_CHARS = 600


def addressable(name):
    return bool(BARE_KEY.fullmatch(name))


def _reason(text):
    line = (text or '').strip().splitlines()[0] if (text or '').strip() else ''
    return line[:REASON_CHARS] + ('…' if len(line) > REASON_CHARS else '')


def describe(manager, record, text):
    """Состояние сервера словами (язык системы)."""
    from modules.mcp_tools.servers import manager as servers
    entry = manager.settings.servers.get(record.config.name)
    if entry is not None and not entry.enabled:
        return text('status_off')
    if record.config.disabled:
        return text('status_off_config')
    connection = record.connection
    if connection is not None and connection.alive():
        count = sum(1 for avatar in manager.avatars.values_snapshot() if avatar.plan.server == record.config.name)
        return text('status_ready', count=count)
    if record.state == servers.STARTING:
        return text('status_starting')
    from modules.mcp_tools import state
    flows = state.OAUTH_FLOWS
    if flows is not None and flows.contains(record.config.name):
        return text('status_login')
    failure = connection.failure if connection is not None else record.failure
    if failure:
        return text('status_failed', reason=_reason(failure))
    return text('status_down')


def _tools_of(manager, server, text):
    names = sorted(avatar.plan.mcp_name for avatar in manager.avatars.values_snapshot() if avatar.plan.server == server)
    if len(names) > TOOLS_SHOWN:
        names = names[:TOOLS_SHOWN] + [text('import_more', count=len(names) - TOOLS_SHOWN)]
    return names


def import_status(manager, entry, text):
    """Строка состояния импорта чужого клиента (решение владельца 30.10): включён — серверы файла с их тулами
    («подключено серверов: 2 — fs (read, write), git»), выключен — имена серверов в файле, если он читается."""
    if not entry.enabled:
        servers = manager.import_servers.get(entry.path)
        return text('import_found_servers', servers=', '.join(servers)) if servers else text('import_found')
    if entry.path in manager.import_errors:
        return text('import_error', reason=manager.import_errors[entry.path])
    parts = []
    for name in manager.order:
        record = manager.record(name)
        if record is None or record.file != entry.path:
            continue
        tools = _tools_of(manager, name, text)
        parts.append(f'{name} ({", ".join(tools)})' if tools else name)
    if not parts:
        return text('import_connected', count=0)
    line = text('import_connected_list', count=len(parts), servers=', '.join(parts))
    return line[:IMPORT_CHARS] + ('…' if len(line) > IMPORT_CHARS else '')


class StatusWriter:
    def __init__(self, manager, text):
        self.manager = manager
        self.text = text
        self._passes = Rerun()
        self._task = None
        self._stopped = False

    def schedule(self):
        """Запланировать проход; после `stop_async` (выгрузка) — не планируется: состояние писать незачем, а новых
        задач у выгружающегося модуля ядро не принимает."""
        if self._stopped:
            return None
        if self._passes.request():
            self._task = self.manager.ctx.kernel_spawn_task_non_atomic(self._run_async, awaited=True,
                                                                       name='mcp: состояния серверов')
        return None

    async def stop_async(self):
        """Выгрузка: новых проходов нет, идущий — дождаться (файловые акты ядра ещё на месте)."""
        self._stopped = True
        task = self._task
        if task is not None:
            await task.result_async(lambda: self.manager.ctx.is_alive)

    async def _run_async(self):
        finished = False
        try:
            while not self._stopped:
                mark = self._passes.begin()
                await self.write_async()
                if self._passes.finish(mark):
                    finished = True
                    return None
        finally:
            if not finished:
                self._passes.abandon()

    async def write_async(self):
        manager = self.manager
        if not manager.ctx.is_alive:
            return None
        settings = manager.settings
        changes, create = {}, {}
        listed = set()
        for name in manager.order:
            record = manager.record(name)
            if record is None or not addressable(name):
                continue
            listed.add(name)
            section = (SECTION, name)
            status = describe(manager, record, self.text)
            entry = settings.servers.get(name)
            if entry is None:
                # Строки нет в копии модуля — заводится, только если её нет и в файле (решает запись по свежей копии);
                # есть — у неё лишь состояние и источник: тумблер и прочее человека не трогаются.
                create[section] = {'enabled': True, 'source': record.file, 'status': status, 'lift': '', 'prefix': ''}
                changes.update({(*section, 'status'): status, (*section, 'source'): record.file})
                continue
            if entry.status != status:
                changes[(*section, 'status')] = status
            if entry.source != record.file:
                changes[(*section, 'source')] = record.file
        gone = self.text('status_gone')
        for name, entry in settings.servers.items():
            if name not in listed and entry.status != gone:
                changes[(SECTION, name, 'status')] = gone
        for name, entry in settings.imports.items():
            status = import_status(manager, entry, self.text)
            if status != entry.status:
                changes[(IMPORTS, name, 'status')] = status
        if changes:
            await own_settings.write_async(manager.ctx, changes, create=create)
        return None
